"""Pure helpers for the training workbench (no Streamlit) — testable
without a script run; app.py is the page glue around these.

Detection pipeline (the user-facing mental model is two things only,
walls and obstacles):

  1. wall segments — trained U-Net when a checkpoint exists, else
     simplify+Hough (the cascade)
  2. closed rectangles among those walls (`find_rectangles`)
  3. OCR the text printed inside each rectangle
  4. ask a TEXT-ONLY chat call: is "QC LAB" a room or is "CNC-04" a
     machine? (`classify_labels_llm`; keyword table fallback offline)
  5. verdict drives geometry: a **room**'s boundary stays walls; a
     **machine / rack** becomes an obstacle and consumes its boundary
     lines so they aren't double-counted as walls
"""
from __future__ import annotations

from anchorplan.app import state as S
from anchorplan.cv import (
    TYPE_MATERIALS,
    classify_labels_llm,
    classify_rectangle,
    dedupe_walls,
    detect_walls,
    find_rectangles,
    simplify_drawing,
)

try:
    # Tolerate a live Streamlit server whose cached anchorplan.cv predates
    # these symbols — failing the import would kill the whole page (and the
    # user's unsaved session annotations with it). Detection degrades to
    # unfiltered / un-bridged walls until the server restarts; saving is
    # unaffected.
    from anchorplan.cv import filter_solid_walls
except ImportError:  # pragma: no cover

    def filter_solid_walls(walls, image_bytes, **_kw):
        return walls

try:
    from anchorplan.cv import merge_collinear_runs
except ImportError:  # pragma: no cover

    def merge_collinear_runs(walls, image_w, image_h):
        return walls

try:
    from anchorplan.cv import drop_short_walls
except ImportError:  # pragma: no cover

    def drop_short_walls(walls, image_w, image_h, **_kw):
        return walls

try:
    # Image-based rectangle detection — robust to fragmented wall
    # vectorization, which is what makes obstacles actually appear.
    # On a stale cached server this symbol may be missing; fall back to
    # the wall-based detector so the page still loads.
    from anchorplan.cv import detect_rectangles_image, rect_contains
except ImportError:  # pragma: no cover
    detect_rectangles_image = None

    def rect_contains(outer, inner, margin_px=2.0):
        ox0, oy0, ox1, oy1 = outer.bbox
        ix0, iy0, ix1, iy1 = inner.bbox
        return (
            outer is not inner
            and ox0 <= ix0 + margin_px
            and oy0 <= iy0 + margin_px
            and ox1 >= ix1 - margin_px
            and oy1 >= iy1 - margin_px
            and outer.area_px > inner.area_px * 1.05
        )
from anchorplan.learn import checkpoint_path, detect_walls_ml
from anchorplan.learn.dataset import _decode_size
from anchorplan.learn.model import torch_available
from anchorplan.schema import Obstacle, Point2D, Wall

_OBSTACLE_TYPES = {"machine", "rack", "column", "obstacle"}


def detect_wall_segments(image_bytes: bytes) -> tuple[list, str]:
    """The cascade: trained model when available, else simplify+Hough.
    Returns (walls with .p1/.p2 in source px, source label).

    Both paths finish with a resolution-scaled duplicate collapse —
    thick strokes and CAD double-line walls otherwise reach the editor
    as stacked near-identical segments (delete one, an identical twin
    is still underneath)."""
    if checkpoint_path() is not None and torch_available():
        walls, _mask = detect_walls_ml(image_bytes)
        source = "ml"
    else:
        walls = detect_walls(simplify_drawing(image_bytes).strict_png)
        source = "cv"
    w, h = _decode_size(image_bytes)
    walls = dedupe_walls(walls, w, h)
    # Drafting rule (user-confirmed): walls are SOLID lines — dashed /
    # dotted linework (centerlines, grid, crane envelopes) never is.
    # Verified against the original ink, so it holds for any detector.
    walls = filter_solid_walls(walls, image_bytes)
    # Annotation rule (user-confirmed): draw each wall as the LONGEST
    # straight line possible — one continuous segment bridging the small
    # gaps at door openings, not a fragment per bay. Runs AFTER the solid
    # filter on purpose: a bridged wall spans an inkless doorway gap that
    # would fail the coverage check, so dashed-line rejection happens on
    # the un-bridged fragments first.
    walls = merge_collinear_runs(walls, w, h)
    # Annotation rule (user-confirmed): there should be no incredibly
    # small wall fragments — a tiny stray piece signals a detection
    # mistake, not a real wall. Runs LAST so anything genuinely part of a
    # longer wall has already been bridged by merge_collinear_runs.
    walls = drop_short_walls(walls, w, h)
    return walls, source


def split_rooms_and_obstacles(
    walls: list, rects: list, classifications: list[tuple[str, str]]
) -> tuple[list, list[dict]]:
    """Apply the semantic verdicts to the geometry.

    `classifications[i]` = (object_type, label_text) for `rects[i]`.
    Rooms keep their boundary as walls; obstacle-types consume theirs
    (`rect.wall_indices`). Returns (kept_walls, obstacle_dicts) with
    obstacles as {polygon: [(x, y), ...], type, label} in source px.
    """
    consumed: set[int] = set()
    obstacles: list[dict] = []
    for rect, (obj_type, label) in zip(rects, classifications):
        if obj_type not in _OBSTACLE_TYPES:
            continue  # room / unknown — boundary stays walls
        consumed.update(rect.wall_indices)
        obstacles.append(
            {
                "polygon": [(p.x, p.y) for p in rect.corners],
                "type": obj_type,
                "label": label,
            }
        )
    kept = [w for i, w in enumerate(walls) if i not in consumed]
    return kept, obstacles


def _repeated_groups(rects: list) -> list[set[int]]:
    """Clusters of ≥3 same-shaped, near-each-other rectangles.

    Drafting rule (user-confirmed): several same-shaped rectangles near
    each other with one shared nearby label — pallet racking, dock
    rows — are a storage group. Two rects 'match' when both bbox
    dimensions agree within 25% and they sit within ~3 widths of each
    other; a connected cluster of ≥3 is a group. Returned as explicit
    groups (not just a flat set) so the caller can reason per-group —
    e.g. a labeled office strip is also a 'group' but must NOT be forced
    to obstacle just for being repetitive.
    """
    n = len(rects)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(n):
        wi, hi = rects[i].width_px, rects[i].height_px
        cxi = (rects[i].bbox[0] + rects[i].bbox[2]) / 2
        cyi = (rects[i].bbox[1] + rects[i].bbox[3]) / 2
        for j in range(i + 1, n):
            wj, hj = rects[j].width_px, rects[j].height_px
            if not (
                0.75 <= (wi + 1) / (wj + 1) <= 1.33
                and 0.75 <= (hi + 1) / (hj + 1) <= 1.33
            ):
                continue
            cxj = (rects[j].bbox[0] + rects[j].bbox[2]) / 2
            cyj = (rects[j].bbox[1] + rects[j].bbox[3]) / 2
            gap = ((cxi - cxj) ** 2 + (cyi - cyj) ** 2) ** 0.5
            if gap <= 3.0 * max(min(wi, hi), min(wj, hj)):
                parent[find(i)] = find(j)

    members: dict[int, set[int]] = {}
    for i in range(n):
        members.setdefault(find(i), set()).add(i)
    return [g for g in members.values() if len(g) >= 3]


def _group_repeated_rects(rects: list) -> set[int]:
    """Flat set of indices in any repeated-shape group (see
    `_repeated_groups`)."""
    out: set[int] = set()
    for g in _repeated_groups(rects):
        out |= g
    return out


def _wall_on_rect_boundary(wall, bbox, tol: float) -> bool:
    """True if `wall` lies along one of the rectangle's four edges.

    Image-detected rectangles carry no `wall_indices`, so this is how an
    obstacle reclaims its boundary segments: a wall on the box outline is
    consumed (not left double-counted as a free-standing wall)."""
    x0, y0, x1, y1 = bbox
    p1, p2 = wall.p1, wall.p2
    dx, dy = abs(p1.x - p2.x), abs(p1.y - p2.y)
    if dy <= tol and dx > dy:  # horizontal wall → top / bottom edge
        y = (p1.y + p2.y) / 2.0
        if abs(y - y0) <= tol or abs(y - y1) <= tol:
            xa, xb = sorted((p1.x, p2.x))
            return min(xb, x1) - max(xa, x0) > -tol  # x-extents overlap
    if dx <= tol and dy > dx:  # vertical wall → left / right edge
        x = (p1.x + p2.x) / 2.0
        if abs(x - x0) <= tol or abs(x - x1) <= tol:
            ya, yb = sorted((p1.y, p2.y))
            return min(yb, y1) - max(ya, y0) > -tol
    return False


def auto_detect(image_bytes: bytes) -> tuple[list, list[dict], str]:
    """Full pipeline → (walls, obstacle dicts, source label)."""
    walls, source = detect_wall_segments(image_bytes)
    # Corner tolerance must scale with the sheet: 12 px closes corners
    # on a 1500 px upload but misses constantly at 4–7k px.
    w, h = _decode_size(image_bytes)
    corner_tol = max(12.0, 0.006 * max(w, h))
    # Rectangles come from the IMAGE (closed solid-line boxes), not from
    # the vectorized walls — the wall-based detector closes ~0 rectangles
    # on a fragmented U-Net mask, which is why obstacles never appeared.
    # Each rect then reclaims the wall segments lying on its boundary so a
    # box promoted to an obstacle isn't double-counted as walls too.
    if detect_rectangles_image is not None:
        rects = detect_rectangles_image(image_bytes)
        for r in rects:
            r.wall_indices = [
                i for i, wl in enumerate(walls)
                if _wall_on_rect_boundary(wl, r.bbox, corner_tol)
            ]
    else:  # pragma: no cover — stale cached server
        rects = find_rectangles(walls, corner_tolerance_px=corner_tol)
    if not rects:
        return walls, [], source

    # OCR each rectangle's interior; labels often sit NEXT TO the shape
    # (user-confirmed), so an empty interior retries on an expanded
    # region around the rect (negative padding grows the crop).
    out_pad = -int(round(0.02 * max(w, h)))
    keyword = []
    for r in rects:
        k = classify_rectangle(image_bytes, r)
        if not k.label_text.strip():
            k = classify_rectangle(image_bytes, r, crop_padding_px=out_pad)
        keyword.append(k)
    texts = [k.label_text.strip() for k in keyword]

    # One batched text-only LLM call decides room vs machine; anything
    # it can't settle falls back to the keyword classifier's opinion.
    verdicts = classify_labels_llm([t for t in texts if t])

    # A rectangle that ENCLOSES a clearly-smaller detected rectangle is a
    # container — a subdivided room cluster, or a room holding a machine.
    # It keeps its boundary as walls and is never itself an obstacle.
    containers = {
        i for i, outer in enumerate(rects)
        if any(rect_contains(outer, inner) for inner in rects)
    }

    # Repeated-shape groups: a row of identical boxes. Two readings:
    #   - no member reads as a room  → storage racking → force obstacle
    #     (the unlabeled pallet-racking case the rule was written for).
    #   - any member reads as a room → a LABELED room strip (the office
    #     run: OPEN OFFICE / CONFERENCE / RESTROOMS / …). Trust the labels
    #     and propagate "room" to the whole strip — same-sized cells in a
    #     row are the same kind, so the unlabeled / OCR-garbled cells
    #     between them are rooms too, not obstacles.
    rack_force: set[int] = set()
    room_group: set[int] = set()
    for g in _repeated_groups(rects):
        if any(verdicts.get(texts[i]) == "room" or i in containers for i in g):
            room_group |= g
        else:
            rack_force |= g

    classifications: list[tuple[str, str]] = []
    for i, (k, text) in enumerate(zip(keyword, texts)):
        llm = verdicts.get(text, "")
        if i in containers or i in room_group or llm == "room":
            obj_type = "room"
        elif llm and llm != "unknown":
            obj_type = llm
        elif i in rack_force:
            obj_type = "rack"
        else:
            obj_type = k.object_type
        classifications.append((obj_type, text))

    kept_walls, obstacles = split_rooms_and_obstacles(
        walls, rects, classifications
    )
    return kept_walls, obstacles, source


def site_from_detection(
    walls: list, obstacles: list[dict], name: str, display_scale: float
):
    """A minimal SiteModel carrying the detection (canvas px) so the
    Konva editor can mount it for correction."""
    site = S.default_site().model_copy(
        update={"project_name": name or "Training sheet"}
    )
    ds = display_scale
    site.walls.clear()
    for i, w in enumerate(walls, 1):
        site.walls.append(
            Wall(
                id=f"wall_{i}",
                p1=Point2D(x=w.p1.x * ds, y=w.p1.y * ds),
                p2=Point2D(x=w.p2.x * ds, y=w.p2.y * ds),
                material_id="concrete",
            )
        )
    site.obstacles.clear()
    for i, o in enumerate(obstacles, 1):
        site.obstacles.append(
            Obstacle(
                id=f"{o['type']}_{i}",
                polygon=[
                    Point2D(x=x * ds, y=y * ds) for x, y in o["polygon"]
                ],
                object_type=o["type"],
                material_id=TYPE_MATERIALS.get(o["type"], "metal"),
            )
        )
    return site


def site_to_annotations(site, display_scale: float, placeholder_zone: bool):
    """Editor SiteModel (canvas px) → dataset annotations (source px).
    `placeholder_zone` = the zone is still the untouched default ring
    (caller checks — keeps this module free of annotate-tab imports)."""
    ds = display_scale or 1.0
    walls = [
        {"x1": w.p1.x / ds, "y1": w.p1.y / ds,
         "x2": w.p2.x / ds, "y2": w.p2.y / ds}
        for w in site.walls
    ]
    obstacles = [
        {"polygon": [[p.x / ds, p.y / ds] for p in o.polygon],
         "type": o.object_type, "label": ""}
        for o in site.obstacles
    ]
    zone = None
    if site.tracking_zones and not placeholder_zone:
        zone = [[p.x / ds, p.y / ds] for p in site.tracking_zones[0].polygon]
    return walls, obstacles, zone
