"""Vision-LLM blueprint detection (provider-agnostic, OpenAI-compatible).

Classical CV (Hough lines + tesseract) tops out well below human accuracy
on real drawings: it can't tell a wall from a dimension line, misreads
stylized CAD fonts, and has no concept of "the building footprint". A
vision LLM reads the drawing like a human — walls, obstacle types, room
labels, dimension annotations, the actual floor polygon — but its pixel
coordinates are approximate. The hybrid pipeline in `cv/fuse.py` snaps
the LLM's semantic detections to the CV pipeline's pixel-precise
geometry, getting both right.

Localization accuracy is the hard part. Three measures, learned the hard
way on real CAD sheets:

  1. **Crop first** — callers should crop to the plan region (see
     `autocrop.detect_plan_region`) so the title block / legend don't
     pollute results and the plan fills the frame.
  2. **Reference grid** — a labeled red coordinate ruler is drawn onto
     the image before sending. The model reads coordinates off the
     ruler instead of estimating them, which dramatically tightens
     localization.
  3. **Tiling** — providers downscale images internally (≈0.7–2 Mpx
     effective), so on a large sheet each room is a few dozen pixels to
     the model. `detail="thorough"`/"auto" splits the image into
     overlapping tiles, detects per-tile at high effective resolution
     (calls run concurrently), and stitches the results.

Provider support: any OpenAI-compatible /chat/completions endpoint with
image input. Presets ship for OpenAI (ChatGPT keys) and xAI (Grok keys);
a custom base URL covers everything else. Config resolution: explicit
args → ANCHORPLAN_VISION_* env vars → OPENAI_API_KEY / XAI_API_KEY.

No detection happens without a key — `detect_with_vision` raises
VisionUnavailable, and the app falls back to the CV-only path.
"""
from __future__ import annotations

import base64
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import cv2
import numpy as np

from anchorplan.schema.site import Point2D

# ---------------------------------------------------------------- config


PROVIDER_PRESETS: dict[str, dict[str, str]] = {
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o",
        "key_env": "OPENAI_API_KEY",
        "label": "OpenAI (ChatGPT key)",
    },
    "xai": {
        "base_url": "https://api.x.ai/v1",
        "model": "grok-4",
        "key_env": "XAI_API_KEY",
        "label": "xAI (Grok key)",
    },
}


class VisionUnavailable(RuntimeError):
    """No API key configured, or the provider rejected the request."""


@dataclass
class VisionConfig:
    provider: str = "openai"  # "openai" | "xai" | "custom"
    api_key: str = ""
    base_url: str = ""
    model: str = ""
    timeout_s: float = 180.0

    def resolved(self) -> "VisionConfig":
        """Fill blanks from the provider preset and environment."""
        preset = PROVIDER_PRESETS.get(self.provider, {})
        base_url = self.base_url or os.environ.get(
            "ANCHORPLAN_VISION_BASE_URL", preset.get("base_url", "")
        )
        model = self.model or os.environ.get(
            "ANCHORPLAN_VISION_MODEL", preset.get("model", "")
        )
        api_key = self.api_key or os.environ.get("ANCHORPLAN_VISION_API_KEY", "")
        if not api_key and preset.get("key_env"):
            api_key = os.environ.get(preset["key_env"], "")
        return VisionConfig(
            provider=self.provider,
            api_key=api_key,
            base_url=base_url.rstrip("/"),
            model=model,
            timeout_s=self.timeout_s,
        )

    @property
    def is_ready(self) -> bool:
        c = self.resolved()
        return bool(c.api_key and c.base_url and c.model)


def config_from_env() -> VisionConfig:
    """Best-guess config from environment variables alone."""
    provider = os.environ.get("ANCHORPLAN_VISION_PROVIDER", "")
    if not provider:
        if os.environ.get("OPENAI_API_KEY"):
            provider = "openai"
        elif os.environ.get("XAI_API_KEY"):
            provider = "xai"
        else:
            provider = "openai"
    return VisionConfig(provider=provider).resolved()


# ---------------------------------------------------------------- results


@dataclass
class VisionWall:
    p1: Point2D
    p2: Point2D
    confidence: float


@dataclass
class VisionObstacle:
    polygon: list[Point2D]  # corner ring, source-image pixels
    object_type: str  # machine / rack / column / room / obstacle
    label: str  # text read off the drawing ("" if unlabeled)
    confidence: float
    origin: str = ""  # which pass/model produced it (consensus tracking)


@dataclass
class VisionDimension:
    """A dimension annotation: the printed text plus the two points the
    measurement spans (arrow tips / extension lines), in source pixels."""

    text: str
    p1: Point2D
    p2: Point2D


@dataclass
class VisionDetection:
    walls: list[VisionWall] = field(default_factory=list)
    obstacles: list[VisionObstacle] = field(default_factory=list)
    tracking_zone: list[Point2D] | None = None
    dimensions: list[VisionDimension] = field(default_factory=list)
    notes: str = ""
    raw_response: str = ""
    n_calls: int = 1  # API calls spent producing this detection


# ---------------------------------------------------------------- image prep


_MAX_SEND_DIM = 1600  # px per call — provider downscales beyond this anyway
_GRID_COLOR = (0, 0, 255)  # pure red, BGR — absent from real CAD line work


def _decode(image_bytes: bytes) -> np.ndarray:
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Could not decode image bytes — PNG/JPEG expected")
    return img


def _draw_ruler(img: np.ndarray) -> tuple[np.ndarray, int]:
    """Overlay a labeled red coordinate grid. The model reads coordinates
    off the ruler instead of estimating, which is the difference between
    ±1% slop and near-exact placement. Returns (image, grid_spacing_px)."""
    h, w = img.shape[:2]
    grid = max(100, int(round(max(h, w) / 10.0 / 50.0)) * 50)
    out = img.copy()
    for x in range(grid, w, grid):
        cv2.line(out, (x, 0), (x, h), _GRID_COLOR, 1)
        cv2.putText(
            out, str(x), (x + 3, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.45,
            _GRID_COLOR, 1, cv2.LINE_AA,
        )
        cv2.putText(
            out, str(x), (x + 3, h - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.45,
            _GRID_COLOR, 1, cv2.LINE_AA,
        )
    for y in range(grid, h, grid):
        cv2.line(out, (0, y), (w, y), _GRID_COLOR, 1)
        cv2.putText(
            out, str(y), (3, y - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.45,
            _GRID_COLOR, 1, cv2.LINE_AA,
        )
        cv2.putText(
            out, str(y), (w - 60, y - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.45,
            _GRID_COLOR, 1, cv2.LINE_AA,
        )
    return out, grid


def _prepare_image(
    img: np.ndarray, max_dim: int = _MAX_SEND_DIM
) -> tuple[str, int, int, float, int]:
    """Downscale to `max_dim`, overlay the ruler, encode PNG.

    Returns (b64, sent_w, sent_h, upscale, grid_px) where `upscale` maps
    sent-image pixels back to input pixels (input = sent × upscale) and
    `grid_px` is the ruler spacing in sent pixels.
    """
    h, w = img.shape[:2]
    upscale = 1.0
    if max(h, w) > max_dim:
        upscale = max(h, w) / max_dim
        img = cv2.resize(
            img,
            (int(round(w / upscale)), int(round(h / upscale))),
            interpolation=cv2.INTER_AREA,
        )
    img, grid = _draw_ruler(img)
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise RuntimeError("PNG re-encode failed")
    sh, sw = img.shape[:2]
    return base64.b64encode(buf.tobytes()).decode("ascii"), sw, sh, upscale, grid


# ---------------------------------------------------------------- tiling


def tiles_for(max_dim_px: int, detail: str) -> int:
    """Tile-grid order k (k×k tiles). 1 = single whole-image call."""
    if detail == "fast":
        return 1
    if detail == "thorough":
        return 3 if max_dim_px > 4200 else 2
    # auto: tile only when the sheet is big enough that provider-side
    # downscaling would blur out the rooms.
    if max_dim_px > 4200:
        return 3
    if max_dim_px > 2200:
        return 2
    return 1


def _tile_boxes(
    w: int, h: int, k: int, overlap: float = 0.12
) -> list[tuple[int, int, int, int]]:
    """k×k tile rectangles (x, y, w, h) with `overlap` fractional overlap
    so geometry cut at a seam appears whole in a neighbor."""
    boxes = []
    tw, th = w / k, h / k
    ox, oy = tw * overlap, th * overlap
    for j in range(k):
        for i in range(k):
            x0 = max(0, int(i * tw - ox))
            y0 = max(0, int(j * th - oy))
            x1 = min(w, int((i + 1) * tw + ox))
            y1 = min(h, int((j + 1) * th + oy))
            boxes.append((x0, y0, x1 - x0, y1 - y0))
    return boxes


def _offset_detection(det: VisionDetection, dx: float, dy: float) -> VisionDetection:
    """Translate every coordinate (tile frame → full frame)."""
    if not dx and not dy:
        return det

    def mv(p: Point2D) -> Point2D:
        return Point2D(x=p.x + dx, y=p.y + dy)

    for w in det.walls:
        w.p1, w.p2 = mv(w.p1), mv(w.p2)
    for o in det.obstacles:
        o.polygon = [mv(p) for p in o.polygon]
    if det.tracking_zone:
        det.tracking_zone = [mv(p) for p in det.tracking_zone]
    for d in det.dimensions:
        d.p1, d.p2 = mv(d.p1), mv(d.p2)
    return det


def _poly_bbox(poly: list[Point2D]) -> tuple[float, float, float, float]:
    xs = [p.x for p in poly]
    ys = [p.y for p in poly]
    return min(xs), min(ys), max(xs), max(ys)


def _bbox_intersection_over_self(
    a: tuple[float, float, float, float], b: tuple[float, float, float, float]
) -> float:
    """Area of a∩b divided by area of a."""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    area_a = max(1e-9, (a[2] - a[0]) * (a[3] - a[1]))
    return ix * iy / area_a


def _normalize_label(label: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", label.upper())


def _obstacles_duplicate(a: VisionObstacle, b: VisionObstacle) -> bool:
    """Are these two detections the same physical object?

    Rules (learned from real sheets):
      - Same printed label + nearby → duplicate, even with little box
        overlap. The whole-image pass localizes sloppily, so its copy of
        a room lands shifted from the tile pass's copy — label is the
        reliable join key. "Nearby" guards two genuinely distinct rooms
        that share a label (two RESTROOMS on one floor).
      - Same object_type + ≥35% mutual bbox overlap → duplicate.
      - DIFFERENT types never merge: a column standing inside a room's
        bbox is two real objects, not a duplicate.
    """
    ab, bb = _poly_bbox(a.polygon), _poly_bbox(b.polygon)
    la, lb = _normalize_label(a.label), _normalize_label(b.label)
    if la and la == lb:
        ca = ((ab[0] + ab[2]) / 2.0, (ab[1] + ab[3]) / 2.0)
        cb = ((bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0)
        diag = max(
            ((ab[2] - ab[0]) ** 2 + (ab[3] - ab[1]) ** 2) ** 0.5,
            ((bb[2] - bb[0]) ** 2 + (bb[3] - bb[1]) ** 2) ** 0.5,
        )
        if ((ca[0] - cb[0]) ** 2 + (ca[1] - cb[1]) ** 2) ** 0.5 <= 0.9 * diag:
            return True
    if a.object_type == b.object_type:
        ios = max(
            _bbox_intersection_over_self(ab, bb),
            _bbox_intersection_over_self(bb, ab),
        )
        if ios >= 0.35:
            return True
    return False


def merge_obstacle_pool(pool: list[VisionObstacle]) -> list[VisionObstacle]:
    """Dedup obstacles detected by multiple passes / tiles / models.
    Largest first (a whole room beats a tile-clipped fragment of it).
    When duplicates came from different origins (independent models),
    that's cross-confirmation — boost the kept one's confidence."""
    def area(o: VisionObstacle) -> float:
        x0, y0, x1, y1 = _poly_bbox(o.polygon)
        return (x1 - x0) * (y1 - y0)

    kept: list[VisionObstacle] = []
    for cand in sorted(pool, key=area, reverse=True):
        dup_of = next(
            (k for k in kept if _obstacles_duplicate(cand, k)), None
        )
        if dup_of is not None:
            if cand.origin and dup_of.origin and cand.origin != dup_of.origin:
                dup_of.confidence = min(
                    1.0, max(dup_of.confidence, cand.confidence) + 0.15
                )
            if cand.label and not dup_of.label:
                dup_of.label = cand.label  # keep the better-read label
            continue
        kept.append(cand)
    return kept


def _merge_dimension_pool(pool: list[VisionDimension]) -> list[VisionDimension]:
    """Dedup dimensions seen by multiple tiles (same text, ~same span)."""
    kept: list[VisionDimension] = []
    for cand in pool:
        cmx = (cand.p1.x + cand.p2.x) / 2.0
        cmy = (cand.p1.y + cand.p2.y) / 2.0
        dup = False
        for k in kept:
            if k.text != cand.text:
                continue
            kmx = (k.p1.x + k.p2.x) / 2.0
            kmy = (k.p1.y + k.p2.y) / 2.0
            if abs(kmx - cmx) < 40 and abs(kmy - cmy) < 40:
                dup = True
                break
        if not dup:
            kept.append(cand)
    return kept


# ---------------------------------------------------------------- prompt


_SYSTEM_PROMPT = """You are an expert architectural drawing analyst for an \
indoor-positioning (UWB) planning tool. You read factory / warehouse / office \
floor plans and return precise structured JSON. Coordinates are pixel \
positions in the image you are shown: x grows right, y grows down. A thin RED \
reference grid with pixel-coordinate labels is overlaid on the image — read \
coordinates off that ruler to report exact positions; the red grid is NOT \
part of the drawing. Be exhaustive — missing a wall is worse than a \
low-confidence guess. Never include dimension lines, leader lines, hatching, \
text, structural grid lines/bubbles, or title block borders as walls."""


def _user_prompt(sent_w: int, sent_h: int, grid_px: int, is_tile: bool) -> str:
    tile_note = (
        "\nThis image is ONE SECTION of a larger floor plan. Report every "
        "element visible in this section, including ones cut off at the "
        "border (report the visible part). Do NOT include a tracking_zone."
        if is_tile
        else ""
    )
    return f"""Analyze this floor plan image ({sent_w}x{sent_h} px; red ruler grid every {grid_px} px).{tile_note} Return ONLY a JSON object (no markdown fences, no commentary) with exactly these keys:

{{
  "walls": [{{"x1":0,"y1":0,"x2":0,"y2":0,"confidence":0.9}}, ...],
  "obstacles": [{{"polygon":[[x,y],...], "type":"machine|rack|column|room|obstacle", "label":"text read from the drawing or empty", "confidence":0.9}}, ...],
  "tracking_zone": [[x,y],[x,y],...],
  "dimensions": [{{"text":"48'-0\\"", "x1":0,"y1":0,"x2":0,"y2":0}}, ...],
  "notes": "anything ambiguous"
}}

Rules:
- walls: every load-bearing / partition wall segment as straight line segments between its endpoints. Split at corners. Include interior walls. EXCLUDE: dimension/extension/leader lines, centerlines, structural grid lines and their reference bubbles, door swing arcs, hatching, furniture outlines, text, the red ruler grid, title block and sheet border.
- obstacles: closed shapes that block radio signal inside the floor — machines, storage racks, structural columns, enclosed rooms (offices, storage). polygon = its corner ring in order, placed EXACTLY on the shape's drawn outline (verify against the red ruler). label = the text printed on/next to it on the drawing, verbatim. type 'room' for enclosed walled rooms, 'machine'/'rack'/'column' when identifiable, else 'obstacle'.
- tracking_zone: the polygon of the usable interior floor area, hugging the INSIDE of the building's exterior walls. Follow the building outline — never the sheet border, title block, or legend panels. If the footprint is L-shaped or irregular, trace it.
- dimensions: every dimension annotation you can read. text = the printed measurement verbatim (e.g. "48'-0\\"", "12 500", "36.5 m"). (x1,y1)-(x2,y2) = the two points the measurement spans (the arrow tips / extension-line ends), NOT the text position. Only include ones where you can locate both endpoints.
- confidence: 0..1, your certainty the element is real and correctly placed.
- Coordinates must be within the image bounds."""


# ---------------------------------------------------------------- exemplar


def _exemplar_messages(ex_image: bytes, ex_ann: dict) -> list[dict]:
    """Few-shot worked example: a prior user-corrected sheet plus its
    exact expected output, as a (user, assistant) message pair placed
    before the real task. The model imitates the correction style —
    what counts as a wall, how obstacles are typed, how tightly the
    zone hugs the footprint.

    The exemplar image goes through the same ruler overlay as the task
    image, and its stored source-pixel annotations are scaled into the
    image's SENT coordinates — the model must see coordinates that are
    true in the picture it's looking at. Sent smaller than the task
    image (1024 px) to limit token cost.
    """
    img = _decode(ex_image)
    b64, sent_w, sent_h, up, grid = _prepare_image(img, max_dim=1024)

    def pt(x, y) -> list[int]:
        return [int(round(float(x) / up)), int(round(float(y) / up))]

    walls = []
    for w in ex_ann.get("walls") or []:
        p1 = pt(w["x1"], w["y1"])
        p2 = pt(w["x2"], w["y2"])
        walls.append(
            {"x1": p1[0], "y1": p1[1], "x2": p2[0], "y2": p2[1], "confidence": 1.0}
        )
    obstacles = []
    for o in ex_ann.get("obstacles") or []:
        obstacles.append(
            {
                "polygon": [pt(p[0], p[1]) for p in o.get("polygon") or []],
                "type": o.get("type", "obstacle"),
                "label": o.get("label", ""),
                "confidence": 1.0,
            }
        )
    zone = [pt(p[0], p[1]) for p in ex_ann.get("tracking_zone") or []]
    answer = {
        "walls": walls,
        "obstacles": obstacles,
        "tracking_zone": zone,
        "dimensions": [],
        "notes": "",
    }
    return [
        {
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": (
                        "WORKED EXAMPLE — this floor plan "
                        f"({sent_w}x{sent_h} px; red ruler grid every "
                        f"{grid} px) was annotated and verified by a human. "
                        "Reply with its exact verified output so you "
                        "calibrate what counts as a wall / obstacle / "
                        "tracking zone on these drawings."
                    ),
                },
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{b64}"},
                },
            ],
        },
        {"role": "assistant", "content": json.dumps(answer)},
    ]


# ---------------------------------------------------------------- transport


def _post_chat(cfg: VisionConfig, messages: list[dict], max_tokens: int = 8192) -> str:
    """POST /chat/completions; return the assistant message content.

    Retries once on 429/5xx. Raises VisionUnavailable with a readable
    message on auth/network failure.
    """
    import requests

    url = f"{cfg.base_url}/chat/completions"
    payload = {
        "model": cfg.model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": 0,
    }
    headers = {
        "Authorization": f"Bearer {cfg.api_key}",
        "Content-Type": "application/json",
    }
    last_err = ""
    for attempt in range(2):
        try:
            resp = requests.post(
                url, json=payload, headers=headers, timeout=cfg.timeout_s
            )
        except requests.RequestException as e:
            last_err = f"network error: {e}"
            continue
        if resp.status_code == 200:
            try:
                return resp.json()["choices"][0]["message"]["content"]
            except (KeyError, IndexError, ValueError) as e:
                raise VisionUnavailable(
                    f"Unexpected response shape from {cfg.provider}: {e}"
                )
        if resp.status_code in (429, 500, 502, 503) and attempt == 0:
            last_err = f"HTTP {resp.status_code}"
            continue
        # Auth / model errors: surface the provider's message verbatim.
        try:
            detail = resp.json().get("error", {}).get("message", resp.text[:300])
        except ValueError:
            detail = resp.text[:300]
        raise VisionUnavailable(f"{cfg.provider} HTTP {resp.status_code}: {detail}")
    raise VisionUnavailable(f"{cfg.provider} request failed after retry ({last_err})")


def test_connection(cfg: VisionConfig) -> tuple[bool, str]:
    """Cheap text-only round trip to validate key + model. Returns
    (ok, human-readable message)."""
    c = cfg.resolved()
    if not c.api_key:
        return False, "No API key set."
    try:
        content = _post_chat(
            c,
            [{"role": "user", "content": "Reply with exactly: ok"}],
            max_tokens=16,
        )
        return True, f"Connected — {c.model} replied: {content.strip()[:40]}"
    except VisionUnavailable as e:
        return False, str(e)


# ---------------------------------------------------------------- parsing


def _extract_json(content: str) -> dict:
    """Pull the JSON object out of the model's reply, tolerating markdown
    fences and leading prose."""
    text = content.strip()
    # strip ```json ... ``` fences
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    # fall back to the outermost {...}
    if not text.startswith("{"):
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("No JSON object in model response")
        text = text[start : end + 1]
    return json.loads(text)


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(f):
        return None
    return f


def _clamp_point(x, y, w: float, h: float, up: float) -> Point2D | None:
    """Scale a sent-image coordinate back to source pixels, clamped to
    bounds. None if non-numeric."""
    xf, yf = _num(x), _num(y)
    if xf is None or yf is None:
        return None
    return Point2D(
        x=min(max(xf * up, 0.0), w - 1.0),
        y=min(max(yf * up, 0.0), h - 1.0),
    )


def parse_vision_response(
    content: str, source_w: int, source_h: int, upscale: float
) -> VisionDetection:
    """Convert the model's JSON reply into a VisionDetection in
    source-image pixel coordinates. Malformed entries are dropped, not
    fatal — one bad wall shouldn't sink the other ninety."""
    data = _extract_json(content)
    det = VisionDetection(raw_response=content)
    w, h, up = float(source_w), float(source_h), upscale

    for item in data.get("walls") or []:
        if not isinstance(item, dict):
            continue
        p1 = _clamp_point(item.get("x1"), item.get("y1"), w, h, up)
        p2 = _clamp_point(item.get("x2"), item.get("y2"), w, h, up)
        if p1 is None or p2 is None:
            continue
        if abs(p1.x - p2.x) < 2 and abs(p1.y - p2.y) < 2:
            continue  # degenerate
        conf = _num(item.get("confidence"))
        det.walls.append(
            VisionWall(p1=p1, p2=p2, confidence=min(max(conf or 0.5, 0.0), 1.0))
        )

    for item in data.get("obstacles") or []:
        if not isinstance(item, dict):
            continue
        ring_raw = item.get("polygon") or []
        ring: list[Point2D] = []
        for entry in ring_raw:
            if isinstance(entry, (list, tuple)) and len(entry) >= 2:
                p = _clamp_point(entry[0], entry[1], w, h, up)
            elif isinstance(entry, dict):
                p = _clamp_point(entry.get("x"), entry.get("y"), w, h, up)
            else:
                p = None
            if p is not None:
                ring.append(p)
        if len(ring) < 3:
            continue
        obj_type = str(item.get("type") or "obstacle").strip().lower()
        if obj_type not in {"machine", "rack", "column", "room", "obstacle"}:
            obj_type = "obstacle"
        conf = _num(item.get("confidence"))
        det.obstacles.append(
            VisionObstacle(
                polygon=ring,
                object_type=obj_type,
                label=str(item.get("label") or "").strip(),
                confidence=min(max(conf or 0.5, 0.0), 1.0),
            )
        )

    zone_raw = data.get("tracking_zone") or []
    zone: list[Point2D] = []
    for entry in zone_raw:
        if isinstance(entry, (list, tuple)) and len(entry) >= 2:
            p = _clamp_point(entry[0], entry[1], w, h, up)
        elif isinstance(entry, dict):
            p = _clamp_point(entry.get("x"), entry.get("y"), w, h, up)
        else:
            p = None
        if p is not None:
            zone.append(p)
    if len(zone) >= 3:
        det.tracking_zone = zone

    for item in data.get("dimensions") or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        p1 = _clamp_point(item.get("x1"), item.get("y1"), w, h, up)
        p2 = _clamp_point(item.get("x2"), item.get("y2"), w, h, up)
        if p1 is None or p2 is None:
            continue
        det.dimensions.append(VisionDimension(text=text, p1=p1, p2=p2))

    det.notes = str(data.get("notes") or "").strip()
    return det


# ---------------------------------------------------------------- main entry


def _call_on_region(
    cfg: VisionConfig,
    src: np.ndarray,
    region: tuple[int, int, int, int],
    is_tile: bool,
    exemplar_msgs: list[dict] | None = None,
) -> VisionDetection:
    """One API call covering `region` (x, y, w, h) of the source image.
    The returned detection is already translated into full-frame coords."""
    x, y, w, h = region
    crop = src[y : y + h, x : x + w]
    b64, sent_w, sent_h, upscale, grid = _prepare_image(crop)
    messages = [
        {"role": "system", "content": _SYSTEM_PROMPT},
        *(exemplar_msgs or []),
        {
            "role": "user",
            "content": [
                {"type": "text", "text": _user_prompt(sent_w, sent_h, grid, is_tile)},
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{b64}"},
                },
            ],
        },
    ]
    content = _post_chat(cfg, messages)
    try:
        det = parse_vision_response(content, w, h, upscale)
    except (ValueError, json.JSONDecodeError) as e:
        raise VisionUnavailable(
            f"Model returned unparseable JSON: {e}. Raw head: {content[:200]}"
        )
    if is_tile:
        det.tracking_zone = None  # tiles never see the whole footprint
    return _offset_detection(det, x, y)


def detect_with_vision(
    image_bytes: bytes,
    cfg: VisionConfig | None = None,
    *,
    detail: str = "auto",
    exemplar: tuple[bytes, dict] | None = None,
) -> VisionDetection:
    """Run the vision model on a blueprint; return detections in
    source-image pixel coordinates.

    `detail`: "fast" = one whole-image call. "thorough" = whole-image
    call (zone/dimensions/large shapes) + k×k overlapping tile calls for
    high-resolution walls/obstacles, stitched. "auto" picks by image
    size. Tile calls run concurrently; a single failed tile degrades the
    result instead of failing it.

    `exemplar`: a prior user-corrected (image_bytes, annotations) pair —
    see `learn.dataset.find_exemplar` — injected as a few-shot worked
    example so the model imitates verified corrections. Whole-image
    call only: repeating it per tile would multiply token cost for
    guidance that's stylistic, not positional.

    Raises VisionUnavailable when no key is configured or the whole-image
    call errors — callers fall back to the CV-only pipeline.
    """
    c = (cfg or config_from_env()).resolved()
    if not c.api_key:
        raise VisionUnavailable(
            "No vision API key — set one in the AI detection settings or "
            "export OPENAI_API_KEY / XAI_API_KEY."
        )
    if not (c.base_url and c.model):
        raise VisionUnavailable("Vision provider base URL / model not configured.")

    src = _decode(image_bytes)
    h, w = src.shape[:2]
    k = tiles_for(max(h, w), detail)

    exemplar_msgs = None
    if exemplar is not None:
        try:
            exemplar_msgs = _exemplar_messages(*exemplar)
        except (ValueError, KeyError, TypeError):
            exemplar_msgs = None  # a bad exemplar must never sink detection

    whole = _call_on_region(
        c, src, (0, 0, w, h), is_tile=False, exemplar_msgs=exemplar_msgs
    )
    whole.n_calls = 1
    if k <= 1:
        return whole

    boxes = _tile_boxes(w, h, k)
    tile_dets: list[VisionDetection] = []
    errors: list[str] = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futures = [
            ex.submit(_call_on_region, c, src, box, True) for box in boxes
        ]
        for fut in futures:
            try:
                tile_dets.append(fut.result())
            except VisionUnavailable as e:
                errors.append(str(e))

    # Stitch. Tile walls supersede whole-image walls (far better
    # localization) — but if every tile came back empty/failed, keep the
    # whole-pass walls rather than nothing.
    tile_walls = [wl for d in tile_dets for wl in d.walls]
    merged = VisionDetection(
        walls=tile_walls if tile_walls else whole.walls,
        obstacles=merge_obstacle_pool(
            whole.obstacles + [o for d in tile_dets for o in d.obstacles]
        ),
        tracking_zone=whole.tracking_zone,
        dimensions=_merge_dimension_pool(
            whole.dimensions + [dim for d in tile_dets for dim in d.dimensions]
        ),
        notes="; ".join(
            filter(None, [whole.notes] + [d.notes for d in tile_dets])
        )[:500],
        raw_response=whole.raw_response,
        n_calls=1 + len(boxes),
    )
    if errors:
        merged.notes = (
            f"{len(errors)} of {len(boxes)} tile calls failed; coverage may "
            f"be partial. " + merged.notes
        )[:500]
    return merged
