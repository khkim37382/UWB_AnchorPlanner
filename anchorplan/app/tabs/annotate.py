"""Annotate tab — guided flow: upload → crop → detect (AI or CV) →
review on an overlay → accept, with auto-scale from dimension text.

Detection runs through one of two paths that land in the SAME unified
review state, so the review/accept UI doesn't care which produced it:

  - **AI detect** (preferred): vision LLM + CV fusion (`cv/fuse.py`).
    Walls are semantically filtered and pixel-snapped, obstacles carry
    real labels/types, the tracking zone follows the actual footprint,
    and dimension annotations propose the scale automatically.
  - **CV detect** (offline fallback): the original Hough + rectangle +
    tesseract pipeline.

Everything stays a *proposal* until "Accept" — the overlay preview shows
exactly what will land in the SiteModel.
"""
from __future__ import annotations

import hashlib
import io
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np
import streamlit as st
from PIL import Image

from anchorplan.app import state as S
from anchorplan.cv import (
    TYPE_MATERIALS,
    FusedWall,
    VisionConfig,
    VisionUnavailable,
    WallDetectParams,
    classify_rectangle,
    crop_to_png,
    dedupe_walls,
    detect_plan_region,
    detect_walls,
    detect_with_vision,
    find_rectangles,
    fuse,
    infer_tracking_zone,
    merge_visions,
    offset_fusion,
    pdf_page_count,
    render_pdf_to_png,
    simplify_drawing,
    test_connection,
)
from anchorplan.cv.simplify import SimplifyParams
from anchorplan.editor import anchorplan_editor
from anchorplan.learn import (
    checkpoint_path,
    detect_walls_ml,
    find_exemplar,
    list_examples,
    save_example,
)
from anchorplan.learn.infer import checkpoint_meta
from anchorplan.schema import Obstacle, Point2D, Scale, ScaleLine, TrackingZone, Wall

# Maximum canvas dimension. Larger source blueprints get scaled down
# proportionally so the stage stays in a usable size range. Detected
# geometry is in source-image pixels and gets multiplied by
# `display_scale` when it enters the (canvas-pixel) SiteModel.
MAX_CANVAS_DIM = 1400
DEFAULT_CANVAS_W = 1000
DEFAULT_CANVAS_H = 650

# Transient session keys.
_AUTOCROP_BOX = "_autocrop_box"
_PRECROP_BLUEPRINT = "_precrop_blueprint"
_SIMPLIFY_PROPOSAL = "_simplify_proposal"  # generated, not yet applied
_SIMPLIFY_ACTIVE = "_simplify_active"  # applied — detection consumes this
_DETECTION = "_ai_detection"  # unified review state (AI or CV path)
_DETECT_APPLIED = "_detect_applied"
_SCALE_APPLIED = "_scale_applied"

# Simplify presets: (thick_frac, thick_min_px, run_frac, run_min_px).
# Structure = heavy strokes OR long straight runs; levels tune both
# discriminators together. The px floors must differ per level too, or
# all levels collapse to the same kernels on small uploads where the
# fractions land below the floors.
_SIMPLIFY_LEVELS = {
    "Keep more detail": (0.0011, 3, 0.012, 14),
    "Balanced (default)": (0.0016, 4, 0.02, 20),
    "Structure only": (0.0024, 6, 0.03, 30),
}

# Overlay colors (BGR) — brand gold for walls, brand sky for data layers.
_C_WALL = (7, 175, 253)  # #FDAF07
_C_WALL_LOW = (120, 120, 120)
_C_OBSTACLE = (240, 150, 90)  # #5A96F0
_C_ZONE = (110, 220, 110)
_C_DIM = (200, 80, 200)


def _editor_dims(image_bytes: bytes | None) -> tuple[int, int, float]:
    """Return (canvas_width, canvas_height, display_scale_factor)."""
    if not image_bytes:
        return DEFAULT_CANVAS_W, DEFAULT_CANVAS_H, 1.0
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            w, h = img.size
    except Exception:
        return DEFAULT_CANVAS_W, DEFAULT_CANVAS_H, 1.0

    scale = 1.0
    longest = max(w, h)
    if longest > MAX_CANVAS_DIM:
        scale = MAX_CANVAS_DIM / longest
        w = int(round(w * scale))
        h = int(round(h * scale))
    return w, h, scale


def _next_id(existing_ids: set[str], prefix: str) -> str:
    i = 1
    while True:
        cand = f"{prefix}_{i}"
        if cand not in existing_ids:
            return cand
        i += 1


def _clear_detection_state() -> None:
    st.session_state.pop(_DETECTION, None)


# ---------------------------------------------------------------- stepper


def _is_placeholder_zone(site) -> bool:
    """True while the only tracking zone is the untouched default_site
    placeholder — i.e. the user hasn't defined a real zone yet."""
    if len(site.tracking_zones) != 1:
        return not site.tracking_zones
    z = site.tracking_zones[0]
    default_ring = [(0.0, 0.0), (20.0, 0.0), (20.0, 15.0), (0.0, 15.0)]
    return z.id == "tz_main" and [
        (p.x, p.y) for p in z.polygon
    ] == default_ring


def _render_stepper(has_blueprint: bool) -> None:
    site = S.get_site(st.session_state)
    detected = bool(st.session_state.get(_DETECTION)) or st.session_state.get(
        _DETECT_APPLIED
    )
    accepted = bool(st.session_state.get(_DETECT_APPLIED)) or bool(site.walls)
    scale_set = bool(st.session_state.get(_SCALE_APPLIED)) or (
        site.blueprint.scale.real_per_px != 0.05  # default_site placeholder
    )

    steps = [
        ("1 · Upload", has_blueprint),
        ("2 · Crop (optional)", _PRECROP_BLUEPRINT in st.session_state),
        ("3 · Detect", bool(detected)),
        ("4 · Review & accept", accepted),
        ("5 · Scale", scale_set),
    ]
    chips = []
    for label, done in steps:
        mark = "✅" if done else "▫️"
        chips.append(f"{mark} **{label}**")
    st.markdown(" &nbsp;→&nbsp; ".join(chips))
    if has_blueprint and accepted and not scale_set:
        st.warning(
            "Scale is not set — meters are wrong until it is. Use the "
            "auto-scale proposal in the detect panel, or the Scale tool "
            "in the editor below.",
            icon="📏",
        )


# ---------------------------------------------------------------- autocrop


def _render_autocrop_panel(current_bytes: bytes, current_ext: str) -> None:
    """Detect the floor-plan region on a full CAD sheet and offer a crop."""
    with st.expander(
        "Step 2 — Auto-crop to floor plan (drop title block / legend / notes)",
        expanded=False,
    ):
        st.caption(
            "Full CAD sheets include panels — title block, legend, area "
            "schedule, notes — that produce junk walls and bogus labels. "
            "This finds the building footprint by its heavy 'cut' walls and "
            "proposes a crop. Review the preview before applying; it's "
            "reversible. Crop *before* detecting."
        )

        try:
            with Image.open(io.BytesIO(current_bytes)) as im:
                full_w, full_h = im.size
        except Exception:
            full_w, full_h = 0, 0

        col_btn, col_preview = st.columns([1, 3])
        with col_btn:
            if st.button("Detect plan region", key="autocrop_detect_btn"):
                try:
                    box = detect_plan_region(current_bytes)
                except ValueError as e:
                    box = None
                    st.error(f"Crop detection failed: {e}")
                st.session_state[_AUTOCROP_BOX] = box
                if box is None:
                    st.warning("No plan region found — the full sheet stays as-is.")

        with col_preview:
            box = st.session_state.get(_AUTOCROP_BOX)
            if box is not None:
                pct = 100 * box.area / (full_w * full_h) if full_w and full_h else 0
                st.markdown(
                    f"Proposed crop: **{box.w}×{box.h} px** "
                    f"({pct:.0f}% of the sheet)"
                )
                preview = None
                try:
                    preview = crop_to_png(current_bytes, box)
                    st.image(preview, caption="Cropped preview", use_column_width=True)
                except ValueError as e:
                    st.error(f"Could not build preview: {e}")

                apply_col, cancel_col = st.columns(2)
                with apply_col:
                    if st.button(
                        "Apply crop",
                        type="primary",
                        key="autocrop_apply_btn",
                        disabled=preview is None,
                    ):
                        st.session_state[_PRECROP_BLUEPRINT] = (
                            current_bytes,
                            current_ext,
                        )
                        S.set_blueprint(st.session_state, preview, "png")
                        _clear_detection_state()
                        st.session_state.pop(_AUTOCROP_BOX, None)
                        st.success("Cropped to the floor plan.")
                        st.rerun()
                with cancel_col:
                    if st.button("Cancel", key="autocrop_cancel_btn"):
                        st.session_state.pop(_AUTOCROP_BOX, None)
                        st.rerun()

        if _PRECROP_BLUEPRINT in st.session_state:
            if st.button("↩ Revert to full sheet", key="autocrop_revert_btn"):
                prev_bytes, prev_ext = st.session_state.pop(_PRECROP_BLUEPRINT)
                S.set_blueprint(st.session_state, prev_bytes, prev_ext)
                _clear_detection_state()
                st.session_state.pop(_AUTOCROP_BOX, None)
                st.rerun()


# ---------------------------------------------------------------- simplify


def _active_simplify(current_bytes: bytes) -> dict | None:
    """The applied clean render, or None if absent / stale (blueprint
    changed under it — e.g. a crop was applied after generating)."""
    simp = st.session_state.get(_SIMPLIFY_ACTIVE)
    if simp is None:
        return None
    if simp["image_hash"] != hashlib.sha1(current_bytes).hexdigest():
        st.session_state.pop(_SIMPLIFY_ACTIVE, None)
        return None
    return simp


def _render_simplify_panel(current_bytes: bytes) -> None:
    """Re-render the sheet as clean structural linework for detection.

    Detection consumes the renders; the stored blueprint (editor
    background, OCR, overlay) stays the original — unlike autocrop, this
    never replaces the blueprint, so coordinates and labels are safe.
    """
    img_hash = hashlib.sha1(current_bytes).hexdigest()
    active = _active_simplify(current_bytes)

    with st.expander(
        "Step 2b — Simplify drawing (re-render structure, mute noise)",
        expanded=False,
    ):
        st.caption(
            "Rebuilds the sheet keeping structural linework — strokes that "
            "are heavy OR run long and straight (so thin partitions "
            "survive) — while text, hatching, and dashed lines fade out. "
            "Detection then reads a clean print: CV gets pure "
            "black-on-white linework, the AI gets structure in black with "
            "annotations faded-but-legible (so labels and auto-scale "
            "dimensions still work). Strokes keep their exact pixel "
            "positions. Run *after* cropping."
        )

        if active is not None:
            st.success(
                f"Clean render active — detection will use it. Kept "
                f"{active['n_components']} structural elements "
                f"({100 * active['ink_kept_frac']:.0f}% of the ink)."
            )
            st.image(
                active["softened"],
                caption="Active render (AI variant — structure black, "
                "annotation faded)",
                use_column_width=True,
            )
            if st.button("✕ Remove clean render", key="simplify_remove_btn"):
                st.session_state.pop(_SIMPLIFY_ACTIVE, None)
                _clear_detection_state()
                st.rerun()
            return

        level = st.select_slider(
            "Structure threshold",
            options=list(_SIMPLIFY_LEVELS),
            value="Balanced (default)",
            key="simplify_level",
            help="What counts as structure: heavy strokes OR long straight "
            "runs (thin partitions qualify by length; text and dashed "
            "lines never do). If real walls vanish from the preview, move "
            "left; if annotation survives, move right.",
        )
        if st.button("Generate clean render", key="simplify_generate_btn"):
            try:
                t_frac, t_px, r_frac, r_px = _SIMPLIFY_LEVELS[level]
                result = simplify_drawing(
                    current_bytes,
                    SimplifyParams(
                        thick_frac=t_frac,
                        thick_min_px=t_px,
                        run_frac=r_frac,
                        run_min_px=r_px,
                    ),
                )
                st.session_state[_SIMPLIFY_PROPOSAL] = (img_hash, result)
            except ValueError as e:
                st.session_state.pop(_SIMPLIFY_PROPOSAL, None)
                st.error(f"Simplify failed: {e}")

        proposal = st.session_state.get(_SIMPLIFY_PROPOSAL)
        if proposal is None or proposal[0] != img_hash:
            return
        result = proposal[1]

        if result.n_components == 0:
            st.warning(
                "Nothing survived the structure threshold — try 'Keep "
                "more detail', or skip this step."
            )
        else:
            st.markdown(
                f"Kept **{result.n_components}** structural elements — "
                f"**{100 * result.ink_kept_frac:.0f}%** of the ink "
                f"(stroke ≥ {result.stroke_px} px)."
            )
        col_strict, col_soft = st.columns(2)
        with col_strict:
            st.image(
                result.strict_png,
                caption="CV variant — structure only",
                use_column_width=True,
            )
        with col_soft:
            st.image(
                result.softened_png,
                caption="AI variant — annotation faded, still legible",
                use_column_width=True,
            )
        apply_col, cancel_col = st.columns(2)
        with apply_col:
            if st.button(
                "Use for detection",
                type="primary",
                key="simplify_apply_btn",
                disabled=result.n_components == 0,
            ):
                st.session_state[_SIMPLIFY_ACTIVE] = {
                    "image_hash": img_hash,
                    "strict": result.strict_png,
                    "softened": result.softened_png,
                    "n_components": result.n_components,
                    "ink_kept_frac": result.ink_kept_frac,
                }
                st.session_state.pop(_SIMPLIFY_PROPOSAL, None)
                _clear_detection_state()
                st.rerun()
        with cancel_col:
            if st.button("Cancel", key="simplify_cancel_btn"):
                st.session_state.pop(_SIMPLIFY_PROPOSAL, None)
                st.rerun()


# ---------------------------------------------------------------- AI settings


def _render_ai_settings() -> list[VisionConfig]:
    """Provider settings. Returns the active configs: [primary] or
    [primary, secondary] when consensus mode is on."""
    cfg = S.get_vision_config(st.session_state)
    resolved = cfg.resolved()

    with st.expander(
        "AI detection settings"
        + (" — ✅ key configured" if resolved.api_key else " — ⚠️ no key set"),
        expanded=not resolved.api_key,
    ):
        st.caption(
            "AI detection sends the blueprint to a vision model through any "
            "OpenAI-compatible API — an OpenAI (ChatGPT) or xAI (Grok) key "
            "both work. The key lives only in this session (never saved into "
            "the project file). Env vars also work: OPENAI_API_KEY, "
            "XAI_API_KEY, or ANCHORPLAN_VISION_{PROVIDER,API_KEY,MODEL,BASE_URL}."
        )
        providers = ["openai", "xai", "custom"]
        labels = {
            "openai": "OpenAI (ChatGPT key)",
            "xai": "xAI (Grok key)",
            "custom": "Custom OpenAI-compatible endpoint",
        }
        idx = providers.index(cfg.provider) if cfg.provider in providers else 0
        provider = st.radio(
            "Provider",
            providers,
            index=idx,
            format_func=lambda p: labels[p],
            horizontal=True,
            key="ai_provider",
        )
        col_key, col_model = st.columns([2, 1])
        with col_key:
            api_key = st.text_input(
                "API key",
                value=cfg.api_key,
                type="password",
                key="ai_api_key",
                placeholder="sk-… / xai-… (or set via env var)",
            )
        with col_model:
            default_model = (
                cfg.model
                or VisionConfig(provider=provider).resolved().model
            )
            model = st.text_input("Model", value=default_model, key="ai_model")
        base_url = ""
        if provider == "custom":
            base_url = st.text_input(
                "Base URL",
                value=cfg.base_url,
                key="ai_base_url",
                placeholder="https://my-gateway.example.com/v1",
            )

        new_cfg = VisionConfig(
            provider=provider, api_key=api_key, model=model, base_url=base_url
        )
        if (
            new_cfg.provider != cfg.provider
            or new_cfg.api_key != cfg.api_key
            or new_cfg.model != cfg.model
            or new_cfg.base_url != cfg.base_url
        ):
            S.set_vision_config(st.session_state, new_cfg)
            cfg = new_cfg

        if st.button("Test connection", key="ai_test_btn"):
            with st.spinner("Pinging provider…"):
                ok, msg = test_connection(cfg)
            (st.success if ok else st.error)(msg)

        # ---- consensus mode: second provider --------------------------
        st.markdown("---")
        cfg2 = S.get_vision_config2(st.session_state)
        use_second = st.checkbox(
            "Consensus mode — also query a second provider and merge "
            "(best accuracy: agreeing detections get boosted, each model "
            "catches what the other missed; ~2× cost)",
            value=cfg2 is not None,
            key="ai_use_second",
        )
        if use_second:
            other = "xai" if provider == "openai" else "openai"
            if cfg2 is None:
                cfg2 = VisionConfig(provider=other).resolved()
            idx2 = providers.index(cfg2.provider) if cfg2.provider in providers else 0
            provider2 = st.radio(
                "Second provider",
                providers,
                index=idx2,
                format_func=lambda p: labels[p],
                horizontal=True,
                key="ai_provider2",
            )
            col_key2, col_model2 = st.columns([2, 1])
            with col_key2:
                api_key2 = st.text_input(
                    "API key (second)",
                    value=cfg2.api_key,
                    type="password",
                    key="ai_api_key2",
                )
            with col_model2:
                default_model2 = (
                    cfg2.model
                    or VisionConfig(provider=provider2).resolved().model
                )
                model2 = st.text_input(
                    "Model (second)", value=default_model2, key="ai_model2"
                )
            base_url2 = ""
            if provider2 == "custom":
                base_url2 = st.text_input(
                    "Base URL (second)", value=cfg2.base_url, key="ai_base_url2"
                )
            new_cfg2 = VisionConfig(
                provider=provider2, api_key=api_key2, model=model2,
                base_url=base_url2,
            )
            S.set_vision_config2(st.session_state, new_cfg2)
            cfg2 = new_cfg2
            if st.button("Test second connection", key="ai_test2_btn"):
                with st.spinner("Pinging second provider…"):
                    ok, msg = test_connection(cfg2)
                (st.success if ok else st.error)(msg)
            if provider2 == cfg.provider and model2 == cfg.model:
                st.warning(
                    "Both providers are the same model — consensus adds "
                    "cost without adding an independent opinion."
                )
        else:
            S.set_vision_config2(st.session_state, None)
            cfg2 = None

    configs = [cfg]
    if cfg2 is not None and cfg2.resolved().is_ready:
        configs.append(cfg2)
    return configs


# ---------------------------------------------------------------- detection


def _unify_ai(result) -> dict:
    """FusionResult → unified review state."""
    return {
        "source": "ai",
        "walls": result.walls,
        "cv_only": result.cv_only_walls,
        "obstacles": [
            {
                "polygon": o.polygon,
                "type": o.object_type,
                "label": o.label,
                "material": TYPE_MATERIALS.get(o.object_type, "metal"),
                "confidence": o.confidence,
                "include": True,
            }
            for o in result.obstacles
        ],
        "zone": result.tracking_zone,
        "scale": result.scale_estimate,
        "notes": result.notes,
    }


def _unify_cv(walls, rects_classified, zone) -> dict:
    """Classical pipeline output → unified review state."""
    consumed = {
        idx for rect, _ in rects_classified for idx in rect.wall_indices
    }
    fused_walls = [
        FusedWall(
            p1=w.p1, p2=w.p2, length_px=w.length_px,
            confidence=w.confidence, angle_deg=w.angle_deg, source="cv",
        )
        for i, w in enumerate(walls)
        if i not in consumed
    ]
    return {
        "source": "cv",
        "walls": fused_walls,
        "cv_only": [],
        "obstacles": [
            {
                "polygon": list(rect.corners),
                "type": cls.object_type,
                "label": cls.label_text,
                "material": cls.material_id,
                "confidence": 0.6,
                "include": True,
            }
            for rect, cls in rects_classified
        ],
        "zone": zone,
        "scale": None,
        "notes": "",
    }


def _plan_crop_box(current_bytes: bytes):
    """Crop box for the plan region, or None when cropping doesn't help.

    AI detection always crops to the building footprint first: the title
    block / legend would pollute results, and cropping means the plan
    fills the frame (higher effective resolution at the provider)."""
    try:
        with Image.open(io.BytesIO(current_bytes)) as im:
            full_w, full_h = im.size
        box = detect_plan_region(current_bytes)
    except Exception:
        return None
    if box is None or box.area >= 0.85 * full_w * full_h:
        return None  # crop wouldn't remove anything meaningful
    return box


def _run_detection(
    current_bytes: bytes,
    cfgs: list[VisionConfig],
    use_ai: bool,
    detail: str = "auto",
) -> None:
    """Run the chosen pipeline and stash the unified result in session.

    With two configs (consensus mode), both providers analyze the same
    cropped plan concurrently and `merge_visions` reconciles them before
    CV fusion.

    When a clean render is active (Step 2b), detection consumes it
    instead of the raw sheet: the AI reads the softened variant
    (structure black, annotations faded but legible — labels and
    auto-scale dimensions survive), Hough reads the strict variant.
    Both renders keep source dimensions, so coordinates, the crop box,
    and OCR on the original all line up."""
    simp = _active_simplify(current_bytes)
    if use_ai:
        box = _plan_crop_box(current_bytes)
        vision_src = simp["softened"] if simp else current_bytes
        cv_src = simp["strict"] if simp else current_bytes
        det_bytes = crop_to_png(vision_src, box) if box else vision_src
        cv_bytes = crop_to_png(cv_src, box) if box else cv_src
        cv_walls = detect_walls(cv_bytes)
        # Few-shot: the most similar user-corrected sheet, if any.
        exemplar = None
        if st.session_state.get("teach_use_exemplar", True):
            try:
                exemplar = find_exemplar(det_bytes)
            except Exception:
                exemplar = None
        with Image.open(io.BytesIO(det_bytes)) as im:
            plan_w, plan_h = im.size
        provider_names = " + ".join(c.resolved().model or c.provider for c in cfgs)
        with st.spinner(
            f"AI ({provider_names}) is reading the blueprint — walls, "
            "obstacles, labels, dimensions, footprint. Tiled/consensus "
            "modes send several calls; expect 1–3 minutes…"
        ):
            if len(cfgs) == 1:
                vision = detect_with_vision(
                    det_bytes, cfgs[0], detail=detail, exemplar=exemplar
                )
            else:
                visions = []
                errors = []
                with ThreadPoolExecutor(max_workers=len(cfgs)) as ex:
                    futures = [
                        ex.submit(
                            detect_with_vision,
                            det_bytes,
                            c,
                            detail=detail,
                            exemplar=exemplar,
                        )
                        for c in cfgs
                    ]
                    for c, fut in zip(cfgs, futures):
                        try:
                            v = fut.result()
                            for o in v.obstacles:
                                o.origin = c.provider
                            visions.append(v)
                        except VisionUnavailable as e:
                            errors.append(f"{c.provider}: {e}")
                if not visions:
                    raise VisionUnavailable("; ".join(errors))
                vision = merge_visions(visions, plan_w, plan_h)
                if errors:
                    vision.notes = (
                        f"One provider failed ({'; '.join(errors)}) — "
                        "results are single-model. " + vision.notes
                    )[:500]
        result = fuse(vision, cv_walls, plan_w, plan_h)
        if box is not None:
            offset_fusion(result, box.x, box.y)
        det = _unify_ai(result)
        det["n_calls"] = vision.n_calls
        det["cropped"] = box is not None
        det["n_providers"] = len(cfgs)
        det["exemplar"] = exemplar is not None
    else:
        cv_walls = detect_walls(simp["strict"] if simp else current_bytes)
        rects = find_rectangles(cv_walls)
        # OCR always reads the original — text is faded/erased on renders.
        rects_classified = [
            (r, classify_rectangle(current_bytes, r)) for r in rects
        ]
        zone = infer_tracking_zone(cv_walls)
        det = _unify_cv(cv_walls, rects_classified, zone)
    det["simplified"] = simp is not None
    det["image_hash"] = hashlib.sha1(current_bytes).hexdigest()
    st.session_state[_DETECTION] = det


def _run_ml_detection(current_bytes: bytes) -> None:
    """Wall detection via the locally trained U-Net (Teach panel).

    The model emits a clean wall mask which the standard Hough
    vectorizer converts to segments; rectangles / labels / zone then
    reuse the classical helpers, so the result lands in the same
    unified review state as the other two paths."""
    walls, _mask_png = detect_walls_ml(current_bytes)
    with Image.open(io.BytesIO(current_bytes)) as im:
        src_w, src_h = im.size
    walls = dedupe_walls(walls, src_w, src_h)
    rects = find_rectangles(walls)
    rects_classified = [
        (r, classify_rectangle(current_bytes, r)) for r in rects
    ]
    zone = infer_tracking_zone(walls)
    det = _unify_cv(walls, rects_classified, zone)
    det["source"] = "ml"
    det["simplified"] = False
    det["image_hash"] = hashlib.sha1(current_bytes).hexdigest()
    st.session_state[_DETECTION] = det


# ---------------------------------------------------------------- overlay


def _overlay_png(
    image_bytes: bytes,
    det: dict,
    conf_threshold: float,
    show_cv_only: bool,
    obstacle_rows: list[dict],
) -> bytes:
    """Render the pending detections onto the blueprint so the user sees
    exactly what 'Accept' will add."""
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    h, w = img.shape[:2]
    thick = max(2, round(max(h, w) / 700))
    font_scale = max(0.5, max(h, w) / 2800)

    overlay = img.copy()

    # Tracking zone — translucent fill first so it sits under everything.
    if det.get("zone"):
        pts = np.array([[int(p.x), int(p.y)] for p in det["zone"]], np.int32)
        cv2.fillPoly(overlay, [pts], _C_ZONE)
        img = cv2.addWeighted(overlay, 0.12, img, 0.88, 0)
        cv2.polylines(img, [pts], True, _C_ZONE, thick)

    # Obstacles — outline + label.
    for row in obstacle_rows:
        if not row.get("include", True):
            continue
        pts = np.array([[int(p.x), int(p.y)] for p in row["polygon"]], np.int32)
        ov = img.copy()
        cv2.fillPoly(ov, [pts], _C_OBSTACLE)
        img = cv2.addWeighted(ov, 0.18, img, 0.82, 0)
        cv2.polylines(img, [pts], True, _C_OBSTACLE, thick)
        tag = row["label"] or row["type"]
        if tag:
            cx = int(sum(p.x for p in row["polygon"]) / len(row["polygon"]))
            cy = int(sum(p.y for p in row["polygon"]) / len(row["polygon"]))
            cv2.putText(
                img, str(tag)[:24], (cx, cy), cv2.FONT_HERSHEY_SIMPLEX,
                font_scale, _C_OBSTACLE, max(1, thick - 1), cv2.LINE_AA,
            )

    # Walls.
    for wall in det["walls"]:
        if wall.confidence < conf_threshold:
            continue
        cv2.line(
            img,
            (int(wall.p1.x), int(wall.p1.y)),
            (int(wall.p2.x), int(wall.p2.y)),
            _C_WALL,
            thick,
        )
    if show_cv_only:
        for wall in det.get("cv_only", []):
            cv2.line(
                img,
                (int(wall.p1.x), int(wall.p1.y)),
                (int(wall.p2.x), int(wall.p2.y)),
                _C_WALL_LOW,
                max(1, thick - 1),
            )

    # Scale-dimension spans used by the auto-scale estimate.
    est = det.get("scale")
    if est is not None:
        for c in est.candidates:
            if not c.used or c.p1 is None:
                continue
            cv2.line(
                img,
                (int(c.p1.x), int(c.p1.y)),
                (int(c.p2.x), int(c.p2.y)),
                _C_DIM,
                max(1, thick - 1),
            )

    ok, buf = cv2.imencode(".png", img)
    return bytes(buf.tobytes()) if ok else image_bytes


# ---------------------------------------------------------------- apply


def _apply_detection(
    det: dict,
    obstacle_rows: list[dict],
    conf_threshold: float,
    include_cv_only: bool,
    apply_scale: bool,
    replace_zone: bool,
    display_scale: float,
) -> int:
    """Commit the reviewed detection set into the SiteModel (canvas px)."""
    site = S.get_site(st.session_state)
    next_site = site.model_copy(deep=True)
    ds = display_scale
    added = 0

    def cpt(p) -> Point2D:
        return Point2D(x=p.x * ds, y=p.y * ds)

    wall_ids = {w.id for w in next_site.walls}
    walls = [w for w in det["walls"] if w.confidence >= conf_threshold]
    if include_cv_only:
        walls += det.get("cv_only", [])
    for w in walls:
        new_id = _next_id(wall_ids, "wall")
        wall_ids.add(new_id)
        next_site.walls.append(
            Wall(
                id=new_id,
                p1=cpt(w.p1),
                p2=cpt(w.p2),
                material_id="concrete",
            )
        )
        added += 1

    obs_ids = {o.id for o in next_site.obstacles}
    for row in obstacle_rows:
        if not row.get("include", True):
            continue
        obj_type = row["type"] if row["type"] != "unknown" else "obstacle"
        new_id = _next_id(obs_ids, obj_type)
        obs_ids.add(new_id)
        next_site.obstacles.append(
            Obstacle(
                id=new_id,
                polygon=[cpt(p) for p in row["polygon"]],
                object_type=obj_type,
                material_id=row["material"] or None,
            )
        )
        added += 1

    if det.get("zone") and (replace_zone or not next_site.tracking_zones):
        zone_ids = (
            set()
            if replace_zone
            else {z.id for z in next_site.tracking_zones}
        )
        if replace_zone:
            next_site.tracking_zones = []
        new_id = _next_id(zone_ids, "tz")
        next_site.tracking_zones.append(
            TrackingZone(
                id=new_id,
                polygon=[cpt(p) for p in det["zone"]],
                mount_height_default_m=3.0,
            )
        )
        added += 1

    est = det.get("scale")
    if apply_scale and est is not None:
        # SiteModel coords are canvas px; canvas = source × ds, so
        # meters-per-canvas-px = meters-per-source-px ÷ ds.
        anchor = next(
            (c for c in est.candidates if c.used and c.p1 is not None), None
        )
        if anchor is not None:
            next_site.blueprint = next_site.blueprint.model_copy(
                update={
                    "scale": Scale(
                        real_per_px=est.real_per_px / ds,
                        scale_line=ScaleLine(
                            x1=anchor.p1.x * ds,
                            y1=anchor.p1.y * ds,
                            x2=anchor.p2.x * ds,
                            y2=anchor.p2.y * ds,
                            real_distance=anchor.meters,
                        ),
                    )
                }
            )
            st.session_state[_SCALE_APPLIED] = True

    S.set_site(st.session_state, next_site)
    st.session_state[_DETECT_APPLIED] = True
    return added


# ---------------------------------------------------------------- review UI


def _render_detect_panel(
    current_bytes: bytes, cfgs: list[VisionConfig], display_scale: float
) -> None:
    ready = cfgs[0].resolved().is_ready
    with st.expander("Step 3 — Auto-detect (AI + CV)", expanded=True):
        st.caption(
            "**AI detect** auto-crops to the plan region, then reads the "
            "drawing like a human — walls, obstacle types and labels, the "
            "real floor polygon, and the printed dimensions (which set the "
            "scale automatically) — and snaps the geometry to pixel-precise "
            "CV lines. Large sheets are scanned in high-resolution tiles. "
            "**CV detect** is the offline fallback (Hough lines + OCR)."
        )
        detail_labels = {
            "auto": "Auto (tile when the sheet is large)",
            "fast": "Fast — 1 AI call, coarser placement",
            "thorough": "Thorough — tiled, 5–10 AI calls, best accuracy",
        }
        detail = st.selectbox(
            "AI detail level",
            options=["auto", "thorough", "fast"],
            format_func=lambda d: detail_labels[d],
            key="ai_detail",
            help="Tiling sends overlapping sections at full resolution so "
            "the model can place geometry precisely. More calls = more "
            "accurate = slower (and a few cents more).",
        )
        ai_label = (
            f"🤖 AI detect ({len(cfgs)}-model consensus)"
            if len(cfgs) > 1
            else "🤖 AI detect"
        )
        has_model = checkpoint_path() is not None
        col_ai, col_cv, col_ml, col_clear = st.columns([1.5, 1.3, 1.3, 1])
        with col_ai:
            if st.button(
                ai_label,
                type="primary",
                key="ai_detect_btn",
                disabled=not ready,
                help=None if ready else "Set an API key in AI detection settings above.",
            ):
                try:
                    _run_detection(current_bytes, cfgs, use_ai=True, detail=detail)
                except VisionUnavailable as e:
                    st.error(f"AI detection failed: {e}")
                except Exception as e:  # surface, don't crash the tab
                    st.error(f"Unexpected AI-detection error: {e}")
        with col_cv:
            if st.button("CV detect (offline)", key="cv_detect_btn"):
                _run_detection(current_bytes, cfgs, use_ai=False)
        with col_ml:
            if st.button(
                "🧠 ML detect",
                key="ml_detect_btn",
                disabled=not has_model,
                help="Your locally trained model (free, offline)."
                if has_model
                else "Train a model first — Teach panel below.",
            ):
                try:
                    with st.spinner("Running your trained model…"):
                        _run_ml_detection(current_bytes)
                except Exception as e:
                    st.error(f"ML detection failed: {e}")
        with col_clear:
            if st.button("Discard proposal", key="discard_btn"):
                _clear_detection_state()
                st.rerun()

        det = st.session_state.get(_DETECTION)
        if det is None:
            return
        if det.get("image_hash") != hashlib.sha1(current_bytes).hexdigest():
            _clear_detection_state()  # blueprint changed under the proposal
            return

        st.markdown("#### Step 4 — Review")
        if det["source"] == "ai":
            st.caption(
                ("Detected on the clean render · " if det.get("simplified") else "")
                + ("Auto-cropped to the plan region · " if det.get("cropped") else "")
                + f"{det.get('n_calls', 1)} AI call(s)"
                + (
                    f" across {det['n_providers']} providers (consensus)"
                    if det.get("n_providers", 1) > 1
                    else ""
                )
                + (
                    " · guided by your corrected example"
                    if det.get("exemplar")
                    else ""
                )
            )
        elif det["source"] == "ml":
            st.caption("Detected by your locally trained model")
        elif det.get("simplified"):
            st.caption("Detected on the clean render")
        if det.get("notes"):
            st.info(f"Model notes: {det['notes']}")

        # --- wall confidence filter
        col_a, col_b, col_c = st.columns([2, 1.5, 1.5])
        with col_a:
            conf_thr = st.slider(
                "Wall confidence ≥",
                0.0,
                1.0,
                0.4,
                0.05,
                key="wall_conf_thr",
                help="Walls below this confidence are left out. The overlay "
                "updates live.",
            )
        n_pass = sum(1 for w in det["walls"] if w.confidence >= conf_thr)
        with col_b:
            st.metric("Walls", f"{n_pass} / {len(det['walls'])}")
        with col_c:
            show_cv_only = False
            if det.get("cv_only"):
                show_cv_only = st.checkbox(
                    f"Include {len(det['cv_only'])} unconfirmed CV lines",
                    value=False,
                    key="include_cv_only",
                    help="Lines Hough found but the AI did not confirm as "
                    "walls — usually dimension lines / text / hatching. "
                    "Shown gray on the overlay.",
                )

        # --- obstacle table
        obstacle_rows = det["obstacles"]
        if obstacle_rows:
            materials = S.get_materials(st.session_state)
            mat_options = materials.ids()
            edited = st.data_editor(
                [
                    {
                        "include": r["include"],
                        "type": r["type"],
                        "label": r["label"],
                        "material": r["material"],
                        "confidence": round(r["confidence"], 2),
                    }
                    for r in obstacle_rows
                ],
                column_config={
                    "include": st.column_config.CheckboxColumn("Add"),
                    "type": st.column_config.SelectboxColumn(
                        "Type",
                        options=["machine", "rack", "column", "room", "obstacle"],
                    ),
                    "label": st.column_config.TextColumn("Label (from drawing)"),
                    "material": st.column_config.SelectboxColumn(
                        "Material", options=mat_options
                    ),
                    "confidence": st.column_config.NumberColumn(
                        "Conf", disabled=True
                    ),
                },
                hide_index=True,
                use_container_width=True,
                key="obstacle_editor",
            )
            for row, ed in zip(obstacle_rows, edited):
                row["include"] = bool(ed["include"])
                row["type"] = ed["type"]
                row["label"] = ed["label"]
                row["material"] = ed["material"]

        # --- scale proposal
        est = det.get("scale")
        apply_scale = False
        if est is not None:
            badge = "✅ confident" if est.is_confident else "⚠️ verify visually"
            st.markdown(
                f"**Auto-scale**: `{est.real_per_px:.4f} m/px` from "
                f"**{est.n_used}** dimension annotation(s) "
                f"(spread {est.spread_pct:.1f}%, {est.n_rejected} outlier(s) "
                f"rejected) — {badge}"
            )
            with st.popover("Show dimension evidence"):
                st.dataframe(
                    [
                        {
                            "text": c.text,
                            "meters": round(c.meters, 3),
                            "pixels": round(c.px, 1),
                            "m/px": round(c.real_per_px, 5),
                            "used": "✓" if c.used else "✗ outlier",
                        }
                        for c in est.candidates
                    ],
                    hide_index=True,
                )
            apply_scale = st.checkbox(
                "Apply this scale on accept",
                value=True,
                key="apply_scale_chk",
            )
        elif det["source"] == "ai":
            st.caption(
                "No readable dimension annotations found — set the scale "
                "with the editor's Scale tool after accepting."
            )

        # --- zone handling
        replace_zone = False
        if det.get("zone"):
            site = S.get_site(st.session_state)
            replace_zone = st.checkbox(
                "Replace existing tracking zone with the detected floor area",
                value=_is_placeholder_zone(site),
                key="replace_zone_chk",
            )

        # --- overlay preview
        st.image(
            _overlay_png(
                current_bytes, det, conf_thr, show_cv_only, obstacle_rows
            ),
            caption="Proposal overlay — gold: walls · blue: obstacles · "
            "green: tracking zone · purple: dimensions used for scale · "
            "gray: unconfirmed CV lines",
            use_column_width=True,
        )

        # --- accept
        if st.button("✅ Accept into project", type="primary", key="accept_btn"):
            n = _apply_detection(
                det,
                obstacle_rows,
                conf_thr,
                show_cv_only,
                apply_scale,
                replace_zone,
                display_scale,
            )
            _clear_detection_state()
            S.bump_editor_nonce(st.session_state)
            st.success(f"Added {n} objects to the site model.")
            st.rerun()


# ---------------------------------------------------------------- bulk ops


def _bulk_material_panel() -> None:
    """Stand-alone widget for retagging materials across many objects at once."""
    site = S.get_site(st.session_state)
    materials = S.get_materials(st.session_state)
    mat_ids = ["(inherit / no override)"] + materials.ids()

    with st.expander("Bulk material assignment", expanded=False):
        st.caption(
            "Set the material on every object of a given category at once. "
            "Useful right after auto-detect to retag, say, all machine "
            "obstacles from generic 'metal' to 'concrete'."
        )

        # --- Walls
        if site.walls:
            col1, col2 = st.columns([3, 1])
            with col1:
                wall_mat = st.selectbox(
                    f"Walls ({len(site.walls)})",
                    options=mat_ids,
                    key="bulk_wall_mat",
                )
            with col2:
                st.write("")
                if st.button("Apply", key="bulk_wall_apply"):
                    new_walls = [
                        w.model_copy(
                            update={
                                "material_id": None
                                if wall_mat == mat_ids[0]
                                else wall_mat
                            }
                        )
                        for w in site.walls
                    ]
                    S.set_site(
                        st.session_state, site.model_copy(update={"walls": new_walls})
                    )
                    S.bump_editor_nonce(st.session_state)
                    st.success(f"Applied {wall_mat} to {len(new_walls)} walls.")
                    st.rerun()

        # --- Obstacles by object_type
        if site.obstacles:
            obj_types = sorted({o.object_type for o in site.obstacles})
            col1, col2, col3 = st.columns([2, 2, 1])
            with col1:
                target_type = st.selectbox(
                    "Obstacle type",
                    options=obj_types,
                    key="bulk_obs_type",
                )
            with col2:
                obs_mat = st.selectbox(
                    "Material",
                    options=mat_ids,
                    key="bulk_obs_mat",
                )
            with col3:
                st.write("")
                if st.button("Apply", key="bulk_obs_apply"):
                    new_obs = []
                    n_changed = 0
                    for o in site.obstacles:
                        if o.object_type == target_type:
                            new_obs.append(
                                o.model_copy(
                                    update={
                                        "material_id": None
                                        if obs_mat == mat_ids[0]
                                        else obs_mat
                                    }
                                )
                            )
                            n_changed += 1
                        else:
                            new_obs.append(o)
                    S.set_site(
                        st.session_state,
                        site.model_copy(update={"obstacles": new_obs}),
                    )
                    S.bump_editor_nonce(st.session_state)
                    st.success(f"Applied {obs_mat} to {n_changed} {target_type} obstacles.")
                    st.rerun()

        # --- Danger zone: start the geometry over
        if site.walls or site.obstacles:
            if st.button(
                "🗑 Clear ALL detected walls + obstacles",
                key="clear_geometry_btn",
                help="Removes every wall and obstacle so you can re-run "
                "detection from scratch. Tracking zones and anchors stay.",
            ):
                S.set_site(
                    st.session_state,
                    site.model_copy(update={"walls": [], "obstacles": []}),
                )
                st.session_state.pop(_DETECT_APPLIED, None)
                S.bump_editor_nonce(st.session_state)
                st.rerun()


# ---------------------------------------------------------------- teach


def _site_to_source_px(site, display_scale: float) -> tuple[list, list, list | None]:
    """SiteModel geometry (canvas px) → training annotations (source px).

    Inverse of `_apply_detection`'s `cpt`: canvas = source × ds."""
    ds = display_scale or 1.0
    walls = [
        {
            "x1": w.p1.x / ds, "y1": w.p1.y / ds,
            "x2": w.p2.x / ds, "y2": w.p2.y / ds,
        }
        for w in site.walls
    ]
    obstacles = [
        {
            "polygon": [[p.x / ds, p.y / ds] for p in o.polygon],
            "type": o.object_type,
            "label": "",
        }
        for o in site.obstacles
    ]
    zone = None
    if site.tracking_zones and not _is_placeholder_zone(site):
        zone = [
            [p.x / ds, p.y / ds] for p in site.tracking_zones[0].polygon
        ]
    return walls, obstacles, zone


def _render_teach_panel(current_bytes: bytes, display_scale: float) -> None:
    """The learning loop: detect → correct in the editor → save the
    corrected sheet → (a) it guides the next AI detect as a few-shot
    example immediately, (b) it feeds the local model when trained."""
    site = S.get_site(st.session_state)
    examples = list_examples()
    ckpt = checkpoint_path()

    with st.expander(
        f"Step 6 — Teach ({len(examples)} saved example(s)"
        + (", model trained)" if ckpt else ", no model yet)"),
        expanded=False,
    ):
        st.caption(
            "Close the loop: after you fix the detection in the editor "
            "below, save the corrected sheet. Saved examples immediately "
            "guide AI detect (the most similar one is shown to the model "
            "as a worked example), and they train your local model — "
            "which gets better every time you correct another sheet."
        )

        # ---- save the current annotations -----------------------------
        n_geom = len(site.walls) + len(site.obstacles)
        col_save, col_info = st.columns([1.5, 2.5])
        with col_save:
            if st.button(
                "💾 Save as training example",
                key="teach_save_btn",
                disabled=n_geom == 0,
                help=None if n_geom else "Annotate some geometry first.",
            ):
                walls, obstacles, zone = _site_to_source_px(site, display_scale)
                ex_id = save_example(
                    current_bytes, walls, obstacles, zone,
                    name=site.project_name,
                )
                st.success(
                    f"Saved {len(walls)} walls / {len(obstacles)} obstacles "
                    f"as example `{ex_id}` (re-saving this sheet updates it)."
                )
        with col_info:
            st.caption(
                f"Current annotations: **{len(site.walls)} walls, "
                f"{len(site.obstacles)} obstacles**. Save *after* "
                "correcting — the example should be what detection "
                "*should have* returned."
            )

        st.checkbox(
            "Use my corrections to guide AI detect (few-shot exemplar)",
            value=True,
            key="teach_use_exemplar",
            help="Sends the most similar saved sheet + its verified "
            "annotations to the vision model as a worked example. "
            "Adds roughly one image of token cost per detect.",
        )

        # ---- dataset table --------------------------------------------
        if examples:
            with st.popover("Show saved examples"):
                st.dataframe(
                    [
                        {
                            "id": e.example_id,
                            "size": f"{e.width}×{e.height}",
                            "walls": e.n_walls,
                            "obstacles": e.n_obstacles,
                            "saved": e.saved_at[:16].replace("T", " "),
                        }
                        for e in examples
                    ],
                    hide_index=True,
                )

        # ---- training --------------------------------------------------
        st.markdown("---")
        meta = checkpoint_meta() or {}
        if ckpt:
            st.markdown(
                f"**Local model**: trained on "
                f"{meta.get('n_examples', '?')} sheet(s), "
                f"{meta.get('steps', '?')} steps, final loss "
                f"{meta.get('final_loss', 0):.3f} — `{ckpt.name}`. "
                "Use the **🧠 ML detect** button in Step 3."
            )
        else:
            st.caption(
                "No local model yet. Save at least one corrected sheet, "
                "then train. With 1–2 sheets it memorizes your drawing "
                "style (still useful on similar sheets); it generalizes "
                "as the dataset grows."
            )
        col_steps, col_train = st.columns([1.5, 2.5])
        with col_steps:
            steps = st.number_input(
                "Training steps", 100, 5000, 600, 100, key="teach_steps",
                help="600 steps ≈ a few minutes on this Mac's GPU (MPS).",
            )
        with col_train:
            st.write("")
            if st.button(
                "🏋️ Train model now",
                key="teach_train_btn",
                disabled=not examples,
                help=None if examples else "Save an example first.",
            ):
                import subprocess
                import sys as _sys
                from pathlib import Path as _Path

                root = _Path(__file__).resolve().parents[3]
                log = root / ".train_stdout.log"
                with log.open("w") as out:
                    subprocess.Popen(
                        [
                            _sys.executable, "-m", "anchorplan.learn.train",
                            "--steps", str(int(steps)),
                        ],
                        cwd=root, stdout=out, stderr=subprocess.STDOUT,
                        start_new_session=True,
                    )
                st.info(
                    "Training started in the background — progress below. "
                    "The 🧠 ML detect button activates when the checkpoint "
                    "lands."
                )

        # ---- progress tail ---------------------------------------------
        from anchorplan.learn.train import log_file

        tail_path = log_file()
        if tail_path.exists():
            lines = tail_path.read_text().splitlines()[-6:]
            if lines:
                st.code("\n".join(lines), language=None)
        if st.button("🔄 Refresh status", key="teach_refresh_btn"):
            st.rerun()


# ---------------------------------------------------------------- render


def render() -> None:
    st.subheader("Annotate")

    current_bytes, current_ext = S.get_blueprint(st.session_state)
    _render_stepper(bool(current_bytes))

    # ---- Step 1: upload ---------------------------------------------------
    uploaded = st.file_uploader(
        "Step 1 — Blueprint (PDF / PNG / JPEG)",
        type=["pdf", "png", "jpg", "jpeg"],
        key="annotate_uploader",
    )
    if uploaded is not None:
        raw_bytes = uploaded.read()
        new_ext = uploaded.name.rsplit(".", 1)[-1].lower()
        # PDFs are rasterized to PNG up front: the editor background, PIL
        # sizing, and the CV pipeline all expect raster bytes.
        if new_ext == "pdf":
            try:
                n_pages = pdf_page_count(raw_bytes)
                if n_pages > 1:
                    st.info(
                        f"PDF has {n_pages} pages — rendering page 1. "
                        "Crop/split externally if a different sheet is needed."
                    )
                new_bytes = render_pdf_to_png(raw_bytes, page_index=0)
                new_ext = "png"
            except ValueError as e:
                st.error(f"Could not read PDF: {e}")
                new_bytes = current_bytes
                new_ext = current_ext
        else:
            new_bytes = raw_bytes
        if new_bytes is not None and new_bytes != current_bytes:
            S.set_blueprint(st.session_state, new_bytes, new_ext)
            _clear_detection_state()
            st.session_state.pop(_DETECT_APPLIED, None)
            st.session_state.pop(_SCALE_APPLIED, None)
            current_bytes, current_ext = new_bytes, new_ext

    # ---- Step 2: auto-crop ------------------------------------------------
    if current_bytes:
        _render_autocrop_panel(current_bytes, current_ext)
        # The panel may have replaced the blueprint (crop / revert).
        current_bytes, current_ext = S.get_blueprint(st.session_state)

    # ---- Step 2b: simplify (clean structural re-render) --------------------
    if current_bytes:
        _render_simplify_panel(current_bytes)

    canvas_w, canvas_h, display_scale = _editor_dims(current_bytes)

    # ---- Steps 3+4: detect + review ---------------------------------------
    if current_bytes:
        cfgs = _render_ai_settings()
        _render_detect_panel(current_bytes, cfgs, display_scale)
        _bulk_material_panel()
        _render_teach_panel(current_bytes, display_scale)

    # ---- Step 5 / editor ----------------------------------------------------
    site = S.get_site(st.session_state)
    if current_bytes:
        st.caption(
            f"Canvas: {canvas_w} × {canvas_h} px"
            + (" (scaled to fit; source was larger)" if display_scale < 1.0 else "")
        )
    new_site = anchorplan_editor(
        site=site,
        blueprint_bytes=current_bytes,
        blueprint_ext=current_ext,
        width=canvas_w,
        height=canvas_h,
        key=f"app_editor_{S.get_editor_nonce(st.session_state)}",
    )
    if new_site is not site:
        S.set_site(st.session_state, new_site)
