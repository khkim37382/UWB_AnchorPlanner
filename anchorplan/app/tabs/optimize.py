"""Optimize tab — runs pre-flight + greedy + refinement + redundancy.

The user's SiteModel comes out of the editor in canvas-pixel coordinates.
The optimizer and physics layers expect meters, so we convert here via
`site_in_meters(...)` and pass the meter-space copy downstream. The
original pixel-space site stays in session state for the editor's use.
"""
from __future__ import annotations

import time

import numpy as np
import streamlit as st

from anchorplan.app import state as S
from anchorplan.app.coords import site_in_meters
from anchorplan.feasibility import run_preflight
from anchorplan.optimize import optimize

# Speed presets: (label, emoji, grid_spacing_m, wall_candidate_spacing_m, blurb).
# Coarser grid / sparser candidates cut runtime dramatically (grid spacing
# helps quadratically) with little loss in placement quality. Ordered fastest
# → most accurate.
SPEED_PRESETS = [
    ("Incredibly fast", "🚀", 6.0, 16.0, "Rough preview — surface blockers in seconds."),
    ("Fast", "⚡", 4.0, 10.0, "Quick iterations while you tune the site."),
    ("Medium", "⚖️", 3.0, 8.0, "Recommended balance of speed and resolution."),
    ("Slow / accurate", "🐢", 2.0, 5.0, "Final high-resolution run before export."),
]


def _estimate_seconds(n_candidates: float, n_grid: float, max_anchors: int) -> float:
    """Rough wall-clock estimate for an optimize() run on this machine.

    Calibrated on an M-series Mac: the physics table costs ~73 µs per
    (candidate × grid-point) cell, and greedy re-evaluates the whole grid for
    every anchor it places, adding ~18 µs per cell per anchor. This is an
    UPPER bound — greedy stops early once the site passes, often well before
    `max_anchors`.
    """
    cells = max(0.0, n_candidates) * max(0.0, n_grid)
    return cells * (7.3e-5 + max_anchors * 1.8e-5)


def _fmt_duration(seconds: float) -> str:
    if seconds < 90:
        return f"~{seconds:.0f} s"
    if seconds < 5400:
        return f"~{seconds / 60:.0f} min"
    return f"~{seconds / 3600:.1f} h"


def render() -> None:
    st.subheader("Optimize")

    site_raw = S.get_site(st.session_state)
    hardware = S.get_hardware(st.session_state)
    materials = S.get_materials(st.session_state)

    # Convert editor coords (canvas pixels) → meters once per render.
    # Idempotent when `blueprint.scale.real_per_px == 1.0` (already meters).
    site = site_in_meters(site_raw)
    if site is not site_raw:
        with st.expander(
            f"Coordinate conversion applied ({site_raw.blueprint.scale.real_per_px:.4f} m/px → meters)",
            expanded=False,
        ):
            st.caption(
                "The editor stores geometry in canvas pixels. The optimizer "
                "expects meters. Conversion happens automatically here using "
                "the blueprint scale. Set the scale in the editor (Set Scale "
                "tool) if you haven't already."
            )

    # ---- Pre-flight (always show — gives the user fast feedback) ---------
    from anchorplan.optimize import generate_candidates, sample_grid_points

    candidates = generate_candidates(site, hardware)
    grid_points = sample_grid_points(site)
    feasibility = run_preflight(
        site, hardware, materials, candidates=candidates, grid_points=grid_points
    )

    by_sev = feasibility.by_severity
    n_blockers = len(by_sev["blocker"])
    n_warnings = len(by_sev["warning"])
    n_info = len(by_sev["info"])

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Candidates", len(candidates))
    col2.metric("Grid points", len(grid_points))
    col3.metric("Blockers", n_blockers, delta_color="inverse")
    col4.metric("Warnings", n_warnings)

    if feasibility.warnings:
        with st.expander(
            f"Pre-flight: {n_blockers} blocker(s), {n_warnings} warning(s), {n_info} info",
            expanded=n_blockers > 0,
        ):
            for w in feasibility.warnings:
                icon = (
                    "⛔" if w.severity == "blocker"
                    else "⚠️" if w.severity == "warning"
                    else "ℹ️"
                )
                st.markdown(f"{icon} **`{w.code}`** — {w.message}")

    # ---- Speed preset ----------------------------------------------------
    st.markdown("### Speed preset")
    st.caption(
        "Runtime is driven by grid spacing and candidate spacing. Coarser "
        "settings run **much** faster with little loss in placement quality — "
        "grid spacing helps quadratically. Estimates below are for *this* site "
        "at 50 anchors (rough upper bound; greedy often stops earlier)."
    )
    g0 = site.settings.grid_spacing_m
    c0 = site.settings.wall_candidate_spacing_m
    P0, C0 = len(grid_points), len(candidates)
    pcols = st.columns(len(SPEED_PRESETS))
    for (label, emoji, g, c, blurb), pcol in zip(SPEED_PRESETS, pcols):
        with pcol:
            # Scale current counts rather than recompute: P ∝ 1/grid², C ∝ 1/cand.
            est_p = P0 * (g0 / g) ** 2 if g0 else P0
            est_c = C0 * (c0 / c) if c0 else C0
            est = _fmt_duration(_estimate_seconds(est_c, est_p, 50))
            is_current = abs(g - g0) < 1e-9 and abs(c - c0) < 1e-9
            st.markdown(f"**{emoji} {label}**")
            st.caption(f"grid {g:g} m · cand {c:g} m  \n{blurb}  \nest. **{est}**")
            if st.button(
                "✓ Active" if is_current else "Use",
                key=f"speed_preset_{label}",
                disabled=is_current,
                use_container_width=True,
            ):
                new_settings = site_raw.settings.model_copy(
                    update={"grid_spacing_m": g, "wall_candidate_spacing_m": c}
                )
                S.set_site(
                    st.session_state,
                    site_raw.model_copy(update={"settings": new_settings}),
                )
                # Remount the editor so its stale replay can't revert the change.
                S.bump_editor_nonce(st.session_state)
                st.rerun()

    # ---- Run button ------------------------------------------------------
    st.markdown("### Run")
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        max_anchors = st.number_input(
            "Max anchors (safety cap)",
            min_value=1,
            value=50,
            step=5,
            help="Hard upper bound. Greedy stops here even if the site isn't passing.",
        )
    with col2:
        min_separation = st.number_input(
            "Min anchor spacing (m)",
            min_value=0.0,
            value=5.0,
            step=1.0,
            help=(
                "Minimum distance between any two anchors. Stops the optimizer "
                "stacking anchors in one spot and spreads them toward the edges. "
                "Set 0 to disable. Keep well below your natural anchor spacing."
            ),
        )
    with col3:
        do_refine = st.checkbox("Run local-search refinement", value=True)
    with col4:
        st.write("")
        run = st.button(
            "Run optimization",
            type="primary",
            disabled=n_blockers > 0,
            use_container_width=True,
            help=(
                "Disabled because pre-flight reported blockers."
                if n_blockers > 0
                else None
            ),
        )

    est = _fmt_duration(
        _estimate_seconds(len(candidates), len(grid_points), int(max_anchors))
    )
    st.caption(
        f"Current settings → **{len(candidates)} candidates × "
        f"{len(grid_points)} grid points**, up to {int(max_anchors)} anchors "
        f"(grid {site.settings.grid_spacing_m:g} m · cand "
        f"{site.settings.wall_candidate_spacing_m:g} m). "
        f"Estimated run time: **{est}** (upper bound). "
        f"Use a faster preset above if that's too long."
    )

    if run:
        # Real progress bar: the optimizer reports actual sub-progress
        # (fraction of physics-table links computed, then anchors placed),
        # so the bar tracks work done — not a timer.
        bar = st.progress(0.0, text="Starting…")

        def _on_progress(frac: float, msg: str) -> None:
            bar.progress(min(max(frac, 0.0), 1.0), text=msg)

        t0 = time.perf_counter()
        try:
            result = optimize(
                site,
                hardware,
                materials,
                max_anchors=int(max_anchors),
                refine=do_refine,
                min_separation_m=float(min_separation),
                progress_cb=_on_progress,
            )
        finally:
            bar.empty()
        S.set_optimization(st.session_state, result)
        ev = result.evaluation
        st.success(
            f"Done in {time.perf_counter() - t0:.0f}s — "
            f"{ev.num_anchors if ev else 0} anchors, "
            f"{ev.overall_pass_pct:.0f}% pass."
            if ev
            else f"Done in {time.perf_counter() - t0:.0f}s."
        )

    # ---- Result summary --------------------------------------------------
    result = S.get_optimization(st.session_state)
    if result is None:
        return

    st.divider()
    st.markdown("### Latest result")

    if result.halted_by_preflight:
        st.error("Halted by pre-flight blockers — see warnings above.")
        return
    if result.evaluation is None:
        st.error("Optimizer returned no evaluation.")
        return

    ev = result.evaluation
    col1, col2, col3, col4 = st.columns(4)
    col1.metric(
        "Site",
        "PASS" if ev.passes_site else "FAIL",
        delta_color="normal" if ev.passes_site else "inverse",
    )
    col2.metric("Anchors", ev.num_anchors)
    col3.metric("Cost", f"{ev.total_cost:.0f} {ev.currency}")
    col4.metric("Pass rate", f"{ev.overall_pass_pct:.1f}%")

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Outage", f"{ev.outage_pct:.1f}%")
    col2.metric("Visibility", f"{ev.visibility_pass_pct:.1f}%")
    col3.metric("GDOP", f"{ev.gdop_pass_pct:.1f}%")
    col4.metric("Ang. spread", f"{ev.angular_spread_pass_pct:.1f}%")

    # Per-target table
    target_rows = [
        {
            "percentile": f"p{int(t.percentile)}",
            "threshold (m)": t.threshold_m,
            "required area %": t.required_area_pct,
            "achieved area %": round(t.area_pct_passing, 1),
            "status": "✅ PASS" if t.target_passes_site else "❌ FAIL",
        }
        for t in ev.per_target
    ]
    st.dataframe(target_rows, hide_index=True, use_container_width=True)

    # Reasons + timings
    if ev.site_pass_reasons:
        st.warning("Site failure reasons:\n" + "\n".join(f"- {r}" for r in ev.site_pass_reasons))

    with st.expander("Stage timings"):
        st.write(
            {
                "physics_table_build_s": round(result.physics_table_build_s, 3),
                "greedy_s": round(result.greedy_s, 3),
                "refinement_s": round(result.refinement_s, 3),
                "redundancy_s": round(result.redundancy_s, 3),
                "elapsed_s": round(result.elapsed_s, 3),
                "termination_reason": result.termination_reason,
            }
        )

    if result.redundancy is not None:
        st.markdown("### Redundancy (n−1)")
        if result.redundancy_verified:
            st.success(
                f"Layout verified — survives every single-anchor failure. "
                f"Patched +{len(result.redundancy.patches_added)} anchor(s)."
            )
        else:
            st.warning(
                f"Could not achieve n−1 robustness with available candidates. "
                f"{len(result.redundancy.initial_failures)} subset(s) initially failed; "
                f"{len(result.redundancy.patches_added)} patch(es) added."
            )
