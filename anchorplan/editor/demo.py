"""Streamlit demo for the AnchorPlan editor.

Run with:
    streamlit run anchorplan/editor/demo.py

Same sys.path shim as `app/main.py`: Streamlit adds the script's
directory to sys.path but not the project root, which breaks
`from anchorplan...` imports.

Flow:
  1. User uploads blueprint (or proceeds without one)
  2. Optional: run CV wall detection, review proposed walls, accept all
  3. Editor mounts with the current SiteModel and the blueprint image
  4. User edits the SiteModel; changes round-trip back to Python in real time

Phase 10 added the CV wall-detection step. The editor itself is unchanged.
"""
from __future__ import annotations

import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import streamlit as st  # noqa: E402

from anchorplan.app import theme  # noqa: E402
from anchorplan.cv import WallDetectParams, detect_walls  # noqa: E402
from anchorplan.editor import anchorplan_editor  # noqa: E402
from anchorplan.schema import (  # noqa: E402
    Blueprint,
    Point2D,
    ReferencePoint,
    Scale,
    ScaleLine,
    SiteModel,
    Tag,
    TrackingZone,
    Wall,
)

st.set_page_config(page_title="AnchorPlan Editor · SiteVue AI", layout="wide")
theme.inject()
theme.header(
    "AnchorPlan Editor",
    "Upload a blueprint, auto-detect walls, then annotate tracking zones, "
    "obstacles, columns, and mount candidates.",
    overline="SITEVUE AI · EDITOR DEMO",
)


def _initial_site() -> SiteModel:
    return SiteModel(
        project_name="Demo Site",
        blueprint=Blueprint(
            image_filename="blueprint.png",
            scale=Scale(
                real_per_px=0.05,
                scale_line=ScaleLine(
                    x1=0, y1=0, x2=100, y2=0, real_distance=5.0
                ),
            ),
        ),
        tag=Tag(type="worker-worn", height_m=1.2),
        tracking_zones=[
            TrackingZone(
                id="tz_main",
                polygon=[
                    Point2D(x=0, y=0),
                    Point2D(x=20, y=0),
                    Point2D(x=20, y=15),
                    Point2D(x=0, y=15),
                ],
                mount_height_default_m=3.0,
            )
        ],
        reference_point=ReferencePoint(x=0, y=0, label="SW corner"),
    )


def _next_wall_id(site: SiteModel) -> str:
    existing = {w.id for w in site.walls}
    i = 1
    while True:
        candidate = f"wall_{i}"
        if candidate not in existing:
            return candidate
        i += 1


if "site" not in st.session_state:
    st.session_state.site = _initial_site()
if "last_detection" not in st.session_state:
    st.session_state.last_detection = None
if "detection_for" not in st.session_state:
    st.session_state.detection_for = None  # bytes hash of the image last scanned

site: SiteModel = st.session_state.site

uploaded = st.file_uploader(
    "Blueprint image (PNG/JPEG — leave empty to render a blank canvas)",
    type=["png", "jpg", "jpeg"],
)
blueprint_bytes = uploaded.read() if uploaded else None
blueprint_ext = uploaded.name.rsplit(".", 1)[-1] if uploaded else "png"

# ---- CV wall detection (Phase 10) -------------------------------------

if blueprint_bytes:
    with st.expander("Auto-detect walls (Phase 10 — OpenCV Hough)", expanded=False):
        col1, col2 = st.columns([1, 2])
        with col1:
            min_length = st.number_input(
                "Min wall length (px)", value=30, min_value=5, step=5
            )
            threshold = st.number_input(
                "Hough threshold", value=80, min_value=10, step=10
            )
            if st.button("Detect walls", key="detect_btn"):
                params = WallDetectParams(
                    min_length_px=float(min_length),
                    hough_threshold=int(threshold),
                )
                st.session_state.last_detection = detect_walls(
                    blueprint_bytes, params=params
                )
                st.session_state.detection_for = hash(blueprint_bytes)

        with col2:
            proposed = st.session_state.last_detection
            if proposed and st.session_state.detection_for == hash(blueprint_bytes):
                st.write(f"**{len(proposed)} wall segments detected**")
                # Show a compact preview table — first 10 rows
                preview = [
                    {
                        "#": i + 1,
                        "from": f"({p.p1.x:.0f}, {p.p1.y:.0f})",
                        "to": f"({p.p2.x:.0f}, {p.p2.y:.0f})",
                        "length_px": round(p.length_px, 1),
                        "confidence": round(p.confidence, 2),
                    }
                    for i, p in enumerate(proposed[:10])
                ]
                st.dataframe(preview, hide_index=True, use_container_width=True)
                if len(proposed) > 10:
                    st.caption(f"… and {len(proposed) - 10} more")

                accept_col, clear_col = st.columns(2)
                with accept_col:
                    if st.button(
                        f"Accept all {len(proposed)} walls",
                        type="primary",
                        key="accept_btn",
                    ):
                        new_walls = []
                        next_site = site.model_copy(deep=True)
                        for p in proposed:
                            new_walls.append(
                                Wall(
                                    id=_next_wall_id(next_site),
                                    p1=p.p1,
                                    p2=p.p2,
                                )
                            )
                            next_site.walls.append(new_walls[-1])
                        st.session_state.site = next_site
                        st.session_state.last_detection = None
                        st.success(f"Added {len(new_walls)} walls to the SiteModel")
                        st.rerun()
                with clear_col:
                    if st.button("Discard", key="discard_btn"):
                        st.session_state.last_detection = None
                        st.rerun()
            elif st.session_state.last_detection is None:
                st.caption("Click **Detect walls** to scan the uploaded blueprint.")

# ---- Editor -----------------------------------------------------------

new_site = anchorplan_editor(
    site=site,
    blueprint_bytes=blueprint_bytes,
    blueprint_ext=blueprint_ext,
    width=900,
    height=600,
    key="demo_editor",
)

if new_site is not site:
    st.session_state.site = new_site
    site = new_site

# ---- Inspector --------------------------------------------------------

st.subheader("SiteModel state (what Python sees)")
st.write(
    f"Walls: {len(site.walls)} • Tracking zones: {len(site.tracking_zones)} • "
    f"Obstacles: {len(site.obstacles)} • Columns: {len(site.columns)} • "
    f"Manual mounts: {len(site.manual_candidates)}"
)
with st.expander("Full JSON"):
    st.json(site.model_dump())
