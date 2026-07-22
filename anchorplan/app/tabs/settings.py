"""Settings tab — accuracy targets, visibility mode, redundancy, spacings."""
from __future__ import annotations

import streamlit as st

from anchorplan.app import state as S
from anchorplan.schema.site import AccuracyTarget, Settings


def render() -> None:
    site = S.get_site(st.session_state)
    s = site.settings

    st.subheader("Settings")

    # ---- Accuracy targets ------------------------------------------------
    st.markdown("### Accuracy targets")
    st.caption(
        "Each row: a percentile error threshold and the fraction of the "
        "tracking area that must achieve it. Site passes only when every "
        "row is satisfied."
    )

    new_targets: list[AccuracyTarget] = []
    for i, t in enumerate(s.accuracy_targets):
        col1, col2, col3, col4 = st.columns([1, 1, 1, 0.4])
        with col1:
            p = st.number_input(
                "Percentile",
                value=float(t.percentile),
                min_value=1.0,
                max_value=99.99,
                step=1.0,
                key=f"acc_pct_{i}",
            )
        with col2:
            thr = st.number_input(
                "Threshold (m)",
                value=float(t.threshold_m),
                min_value=0.01,
                step=0.05,
                key=f"acc_thr_{i}",
            )
        with col3:
            area = st.number_input(
                "Required area %",
                value=float(t.required_area_pct),
                min_value=1.0,
                max_value=100.0,
                step=1.0,
                key=f"acc_area_{i}",
            )
        with col4:
            keep = not st.checkbox("Remove", key=f"acc_remove_{i}", value=False)
        if keep:
            new_targets.append(
                AccuracyTarget(
                    percentile=p, threshold_m=thr, required_area_pct=area
                )
            )

    if st.button("+ Add accuracy target"):
        new_targets.append(
            AccuracyTarget(percentile=95, threshold_m=0.30, required_area_pct=95)
        )

    if not new_targets:
        # Schema validator requires at least one target — refuse to commit
        # an empty list, leaving the prior settings unchanged.
        st.warning("Keep at least one accuracy target.")
        new_targets = list(s.accuracy_targets)

    max_outage = st.number_input(
        "Max outage area %",
        value=float(s.max_outage_area_pct),
        min_value=0.0,
        max_value=100.0,
        step=0.5,
        help="Fraction of the tracking area where <3 anchors are detectable.",
    )

    # ---- Visibility -------------------------------------------------------
    st.markdown("### Visibility")
    col1, col2, col3 = st.columns(3)
    with col1:
        mode = st.selectbox(
            "Visibility mode",
            options=["mixed", "any_detectable", "los_only"],
            index=["mixed", "any_detectable", "los_only"].index(s.visibility_mode),
        )
    with col2:
        req_det = st.number_input(
            "Required detectable", min_value=1, value=int(s.required_detectable)
        )
    with col3:
        req_los = st.number_input(
            "Required LOS (mixed mode)",
            min_value=0,
            value=int(s.required_los),
            help="Ignored unless visibility_mode is 'mixed'.",
        )

    # ---- Geometry quality ------------------------------------------------
    st.markdown("### Geometry quality")
    col1, col2 = st.columns(2)
    with col1:
        gdop_threshold = st.number_input(
            "GDOP threshold", min_value=0.1, value=float(s.gdop_threshold), step=0.5
        )
    with col2:
        spread = st.number_input(
            "Min angular spread (°)",
            min_value=0.0,
            max_value=360.0,
            value=float(s.angular_spread_min_deg),
            step=5.0,
        )

    # ---- Redundancy + sampling -------------------------------------------
    st.markdown("### Redundancy + sampling")
    col1, col2, col3 = st.columns(3)
    with col1:
        redundancy = st.selectbox(
            "Redundancy mode",
            options=["none", "n_minus_1"],
            index=0 if s.redundancy_mode == "none" else 1,
            help="`n_minus_1` requires the layout to still satisfy constraints if any single anchor fails.",
        )
    with col2:
        grid = st.number_input(
            "Grid spacing (m)",
            min_value=0.1,
            value=float(s.grid_spacing_m),
            step=0.25,
        )
    with col3:
        wall_spacing = st.number_input(
            "Wall candidate spacing (m)",
            min_value=0.5,
            value=float(s.wall_candidate_spacing_m),
            step=0.5,
        )

    body_shadow = st.checkbox(
        "Apply body shadow (orientation-averaged)",
        value=s.body_shadow_enabled,
        help="Adds ~5 dB orientation-averaged loss to every link. Conservative.",
    )

    # ---- Commit ----------------------------------------------------------
    new_settings = Settings(
        accuracy_targets=new_targets,
        max_outage_area_pct=max_outage,
        visibility_mode=mode,
        required_detectable=int(req_det),
        required_los=int(req_los),
        gdop_threshold=gdop_threshold,
        angular_spread_min_deg=spread,
        redundancy_mode=redundancy,
        grid_spacing_m=grid,
        wall_candidate_spacing_m=wall_spacing,
        body_shadow_enabled=body_shadow,
        max_saved_scenarios_per_project=s.max_saved_scenarios_per_project,
    )
    if new_settings.model_dump() != s.model_dump():
        S.set_site(st.session_state, site.model_copy(update={"settings": new_settings}))
