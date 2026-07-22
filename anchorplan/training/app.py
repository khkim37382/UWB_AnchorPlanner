"""AnchorPlan training workbench — the teach-the-model loop as its own app.

A focused room for one job, separate from the planning app:

    upload sheet → auto-annotate → YOU correct it in the editor →
    "Save annotations" → ask Claude in the terminal to retrain →
    "Re-detect" with the new model → correct again (or load the next
    sheet) → repeat

Training is never launched from the app (user's choice): you save here,
then ask Claude to retrain, then move on to the next sheet. The
annotation ground rules the corrections must follow live in
ANNOTATION_RULES.md and are summarized in the sidebar.

Auto-annotation is a cascade: the trained U-Net when a checkpoint
exists (so the loop visibly improves), otherwise the offline
simplify+Hough pipeline for the cold start. Corrections are saved to
the shared dataset (`~/.anchorplan/dataset/`), so everything taught
here also powers the main app's few-shot exemplars and 🧠 ML detect.

Run with:
    .venv/bin/streamlit run anchorplan/training/app.py
"""
from __future__ import annotations

import sys
from pathlib import Path

# Inject the project root onto sys.path BEFORE any anchorplan imports
# (same shim as app/main.py — Streamlit only adds the script's dir).
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import streamlit as st  # noqa: E402

from anchorplan.app import theme  # noqa: E402
from anchorplan.app.tabs.annotate import (  # noqa: E402
    _editor_dims,
    _is_placeholder_zone,
)
from anchorplan.cv import (  # noqa: E402
    crop_to_png,
    detect_plan_region,
    pdf_page_count,
    render_pdf_to_png,
)
from anchorplan.editor import anchorplan_editor  # noqa: E402
from anchorplan.learn import list_examples, save_example  # noqa: E402
from anchorplan.learn.infer import checkpoint_meta  # noqa: E402
from anchorplan.learn.model import torch_available  # noqa: E402
from anchorplan.training.logic import (  # noqa: E402
    auto_detect,
    site_from_detection,
    site_to_annotations,
)

# Load project-root .env (OPENAI_API_KEY / XAI_API_KEY) so the room-vs-
# machine text classification works without pasting keys into a UI.
_ENV_FILE = _PROJECT_ROOT / ".env"
if _ENV_FILE.exists():
    import os

    for _line in _ENV_FILE.read_text().splitlines():
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _, _v = _line.partition("=")
            os.environ.setdefault(_k.strip(), _v.strip().strip("'\""))

# Session keys (own prefix — this app never touches the planner's state).
K_IMG = "train.image_bytes"
K_NAME = "train.image_name"
K_SITE = "train.site"
K_SOURCE = "train.detect_source"
K_ROUND = "train.round"
K_PREV_COUNT = "train.prev_wall_count"


# ---------------------------------------------------------------- glue


def load_sheet(raw: bytes, ext: str, name: str, autocrop: bool) -> None:
    """Rasterize / crop / detect / mount — one entry point for uploads."""
    if ext == "pdf":
        if pdf_page_count(raw) > 1:
            st.info("Multi-page PDF — using page 1.")
        raw = render_pdf_to_png(raw, page_index=0)
    if autocrop:
        box = detect_plan_region(raw)
        if box is not None:
            raw = crop_to_png(raw, box)
    walls, obstacles, source = auto_detect(raw)
    _, _, ds = _editor_dims(raw)
    st.session_state[K_IMG] = raw
    st.session_state[K_NAME] = name
    st.session_state[K_SITE] = site_from_detection(walls, obstacles, name, ds)
    st.session_state[K_SOURCE] = source
    st.session_state[K_ROUND] = 1
    st.session_state.pop(K_PREV_COUNT, None)


# ---------------------------------------------------------------- page

st.set_page_config(page_title="AnchorPlan · Training", layout="wide")
theme.inject()
theme.header(
    "Training workbench",
    "Teach the wall detector: correct → retrain → repeat",
)

# ---- sidebar: dataset + model status ------------------------------------
with st.sidebar:
    st.markdown("### Model status")
    examples = list_examples()
    st.metric("Saved examples", len(examples))
    meta = checkpoint_meta()
    if meta:
        st.markdown(
            f"Checkpoint: **{meta.get('steps', '?')} steps** on "
            f"**{meta.get('n_examples', '?')} sheet(s)**, final loss "
            f"`{meta.get('final_loss', 0):.3f}`"
        )
    else:
        st.caption("No trained model yet — the first detection uses the "
                   "offline CV pipeline.")
    if not torch_available():
        st.warning("PyTorch missing — `pip install torch` to train.")
    st.caption(
        "Training runs in the Claude Code terminal: save your "
        "annotations here, then ask Claude to retrain — it verifies the "
        "dataset, trains, and evaluates the result."
    )
    if examples:
        with st.expander("Dataset"):
            for e in examples:
                st.caption(
                    f"`{e.example_id}` — {e.n_walls} walls, "
                    f"{e.width}×{e.height}{' · ' + e.name if e.name else ''}"
                )

    st.markdown("### Annotation rules")
    with st.expander("How to label (the ground rules)", expanded=False):
        st.markdown(
            "**Walls**\n"
            "- Draw each wall as the **longest straight line** possible — "
            "one continuous segment, bridging door openings. Don't "
            "fragment a wall into a piece per bay.\n"
            "- **Solid lines only.** Dashed / dotted linework — "
            "centerlines, grids, crane envelopes, dashed staging "
            "outlines — is never a wall or an obstacle.\n"
            "- **No tiny fragments.** A real wall is substantial; an "
            "incredibly small wall piece is a detection mistake, not a "
            "feature.\n\n"
            "**Walls vs. obstacles — read the label**\n"
            "- Room-type labels → the boundary stays **walls**: "
            "RECEPTION & LOBBY, OPEN OFFICE, CONFERENCE, RESTROOMS, "
            "BREAK RM., LOCKERS.\n"
            "- Equipment / process labels → the boundary is an "
            "**obstacle**: ASSEMBLY LINE (AL-01), IMM-1 / INJ. MOULDING, "
            "CNC, presses, conveyors.\n"
            "- A **group of repeated boxes** with a name outside the set "
            "(PALLET RACKING, RAW MATERIAL STORAGE, FINISHED GOODS) → "
            "**obstacles**.\n\n"
            "Full text: `ANNOTATION_RULES.md` in the project root."
        )

# ---- step 1: load a sheet -------------------------------------------------
upload_col, crop_col = st.columns([3, 1])
with upload_col:
    uploaded = st.file_uploader(
        "Blueprint (PDF / PNG / JPEG)", type=["pdf", "png", "jpg", "jpeg"],
        key="train_uploader",
    )
with crop_col:
    st.write("")
    autocrop = st.checkbox(
        "Auto-crop to plan", value=True, key="train_autocrop",
        help="Drop the title block / legend before detecting.",
    )

if uploaded is not None and st.session_state.get(K_NAME) != uploaded.name:
    raw = uploaded.read()
    ext = uploaded.name.rsplit(".", 1)[-1].lower()
    try:
        with st.spinner("Detecting…"):
            load_sheet(raw, ext, uploaded.name, autocrop)
    except ValueError as e:
        st.error(f"Could not load sheet: {e}")

image_bytes = st.session_state.get(K_IMG)
if image_bytes is None:
    st.info(
        "**The loop**: upload a sheet → the current detector annotates it "
        "→ you fix walls and obstacles in the editor → hit **Save "
        "annotations** → ask Claude in the terminal to retrain → "
        "**Re-detect** shows what the model learned. Each round makes "
        "the auto-annotation better."
    )
    st.stop()

site = st.session_state[K_SITE]
canvas_w, canvas_h, ds = _editor_dims(image_bytes)
source = st.session_state.get(K_SOURCE, "cv")
round_n = st.session_state.get(K_ROUND, 1)

# ---- step 2: correct ------------------------------------------------------
src_label = (
    "🧠 trained model" if source == "ml" else "offline CV (no model yet)"
)
st.markdown(
    f"#### Round {round_n} — `{st.session_state.get(K_NAME, 'sheet')}` · "
    f"auto-annotated by {src_label} · **{len(site.walls)} walls, "
    f"{len(site.obstacles)} obstacles**"
)
prev = st.session_state.get(K_PREV_COUNT)
if prev is not None:
    st.caption(
        f"Your last correction had {prev} walls — compare with what the "
        f"retrained model found on its own above."
    )
st.caption(
    "Fix the detection below — three tools: **Select** (V) to delete or "
    "adjust, **Wall** (W) click-click to draw, **Obstacle** (O) click "
    "corners + double-click to close around machines/racks. Then save."
)

new_site = anchorplan_editor(
    site=site,
    blueprint_bytes=image_bytes,
    blueprint_ext="png",
    width=canvas_w,
    height=canvas_h,
    key="training_editor",
    simple_mode=True,
)
if new_site is not site:
    st.session_state[K_SITE] = new_site
    site = new_site

# ---- step 3: save -----------------------------------------------------------
# Training itself is NOT launched from the app (user's choice): save here,
# then ask Claude in the terminal to retrain — it verifies the dataset,
# runs `python -m anchorplan.learn.train`, and evaluates the result.
col_save, col_redetect, col_next = st.columns([1.6, 1.6, 1])

with col_save:
    if st.button(
        "💾 Save annotations",
        type="primary",
        key="train_save_btn",
        disabled=not (site.walls or site.obstacles),
        help="Writes your corrections to the dataset on disk "
        "(re-saving the same sheet overwrites its previous version).",
    ):
        walls, obstacles, zone = site_to_annotations(
            site, ds, placeholder_zone=_is_placeholder_zone(site)
        )
        ex_id = save_example(
            image_bytes, walls, obstacles, zone,
            name=st.session_state.get(K_NAME, ""),
        )
        st.session_state[K_PREV_COUNT] = len(walls)
        st.success(
            f"Saved **{len(walls)} walls + {len(obstacles)} obstacles** as "
            f"`{ex_id}`. Now ask Claude in the terminal to retrain."
        )

with col_redetect:
    if st.button(
        "🔁 Re-detect",
        key="train_redetect_btn",
        help="Re-run detection with the current model — use after Claude "
        "retrains to see what it learned. Replaces the canvas contents.",
    ):
        with st.spinner("Re-detecting…"):
            walls, obstacles, source = auto_detect(image_bytes)
        st.session_state[K_SITE] = site_from_detection(
            walls, obstacles, st.session_state.get(K_NAME, ""), ds
        )
        st.session_state[K_SOURCE] = source
        st.session_state[K_ROUND] = round_n + 1
        st.rerun()

with col_next:
    if st.button("⏭ Next sheet", key="train_next_btn"):
        for k in (K_IMG, K_NAME, K_SITE, K_SOURCE, K_ROUND, K_PREV_COUNT):
            st.session_state.pop(k, None)
        st.rerun()
