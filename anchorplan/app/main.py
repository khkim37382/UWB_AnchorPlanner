"""Streamlit app entry point.

Run with:
    streamlit run anchorplan/app/main.py

The user runs this from the project root (`anchorplan_mvp/`). Streamlit
adds the script's directory (`anchorplan/app/`) to `sys.path` but NOT
the project root, which breaks `from anchorplan...` imports. The
sys.path shim at the top handles that — it's safe to remove only when
the project is `pip install -e .`-installable.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Inject the project root onto sys.path BEFORE any anchorplan imports.
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import streamlit as st  # noqa: E402

from anchorplan.app import state as S  # noqa: E402
from anchorplan.app import theme  # noqa: E402
from anchorplan.app.tabs import (  # noqa: E402
    annotate,
    export,
    optimize,
    project,
    results,
    settings,
)

st.set_page_config(page_title="AnchorPlan · SiteVue AI", layout="wide")

theme.inject()
S.ensure_initialized(st.session_state)

theme.header(
    "AnchorPlan",
    "Physics-grounded UWB anchor placement. "
    "Upload a blueprint, annotate, optimize, export.",
)

tab_project, tab_annotate, tab_settings, tab_optimize, tab_results, tab_export = (
    st.tabs(
        ["Project", "Annotate", "Settings", "Optimize", "Results", "Export"]
    )
)

with tab_project:
    project.render()
with tab_annotate:
    annotate.render()
with tab_settings:
    settings.render()
with tab_optimize:
    optimize.render()
with tab_results:
    results.render()
with tab_export:
    export.render()
