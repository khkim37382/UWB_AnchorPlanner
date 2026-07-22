"""Results tab — Plotly heatmap, anchor table, weak zones, MC, sensitivity."""
from __future__ import annotations

import numpy as np
import streamlit as st

from anchorplan.app import state as S
from anchorplan.app.coords import site_in_meters
from anchorplan.app.heatmap import (
    METRIC_LABELS,
    HeatmapMetric,
    build_plotly_heatmap,
    metric_available,
)
from anchorplan.optimize import evaluate_layout, optimize
from anchorplan.schema import Constraints
from anchorplan.validate import cluster_weak_zones, monte_carlo_validate


def render() -> None:
    st.subheader("Results")

    result = S.get_optimization(st.session_state)
    if result is None or result.evaluation is None:
        st.info("Run optimization first (see the Optimize tab).")
        return

    # The OptimizationResult was produced from the meter-space site (see
    # Optimize tab). Use the same coord-converted site here so heatmap
    # axes match the anchor and grid-point positions.
    site = site_in_meters(S.get_site(st.session_state))
    mc = S.get_mc_validation(st.session_state)

    # ---- Anchor placement table -----------------------------------------
    st.markdown("### Anchor placement")
    ref = site.reference_point
    cost = site.cost_model
    rows = []
    for i, c in enumerate(result.selected_candidates, 1):
        per_cost = cost.cost_of(c.mount_type, c.hardware_profile_id, c.preferred)
        rows.append(
            {
                "label": f"A{i}",
                "candidate_id": c.id,
                "x": round(c.x, 2),
                "y": round(c.y, 2),
                "z": round(c.z, 2),
                "mount_type": c.mount_type,
                "antenna": c.antenna_orientation,
                f"cost ({cost.currency})": round(per_cost, 2),
                "Δx from ref": round(c.x - (ref.x if ref else 0), 2),
                "Δy from ref": round(c.y - (ref.y if ref else 0), 2),
            }
        )
    st.dataframe(rows, hide_index=True, use_container_width=True)

    # ---- Heatmap (Plotly) ----------------------------------------------
    st.markdown("### Coverage heatmap")

    # Build the list of metrics, greying out MC-only ones if MC hasn't run.
    all_metrics: list[HeatmapMetric] = [
        "overall_pass",
        "p90_error",
        "p99_error",
        "detectable_count",
        "los_count",
        "gdop",
        "angular_spread",
        "outage_only",
        "mc_p90",
        "mc_worst",
    ]
    available = [m for m in all_metrics if metric_available(m, mc)]
    if mc is None:
        st.caption(
            "Run Monte Carlo (below) to enable the **mc_p90** and **mc_worst** "
            "metrics."
        )

    metric = st.selectbox(
        "Metric",
        options=available,
        format_func=lambda m: METRIC_LABELS[m],
        index=0,
    )
    fig = build_plotly_heatmap(result, site, mc, metric=metric)
    st.caption(
        "🔍 Scroll to zoom, drag to pan, double-click to reset. "
        "Anchors are the small black circles (A1…An); zoom in to read the labels."
    )
    st.plotly_chart(
        fig,
        use_container_width=True,
        config={
            "scrollZoom": True,
            "displaylogo": False,
            "doubleClick": "reset",
        },
    )

    # ---- Weak zones -----------------------------------------------------
    zones = cluster_weak_zones(
        result.evaluation.per_point,
        grid_spacing_m=site.settings.grid_spacing_m,
    )
    if zones:
        st.markdown(f"### Weak zones ({len(zones)})")
        zone_rows = [
            {
                "id": z.id,
                "area_m²": round(z.area_m2, 1),
                "centroid": f"({z.centroid.x:.1f}, {z.centroid.y:.1f})",
                "severity": z.severity,
                "dominant fail": z.dominant_fail_reason,
                "failing points": z.failing_point_count,
                "suggested fix": z.suggested_fix,
            }
            for z in zones
        ]
        st.dataframe(zone_rows, hide_index=True, use_container_width=True)
    else:
        st.success("No weak zones — every grid point passes.")

    st.divider()

    # ---- Monte Carlo validation -----------------------------------------
    st.markdown("### Monte Carlo validation")
    col1, col2 = st.columns([1, 2])
    with col1:
        n_trials = st.number_input(
            "Trials per point", min_value=20, max_value=2000, value=200, step=50
        )
        if st.button("Run Monte Carlo", type="primary"):
            with st.spinner(
                f"Running {n_trials} trials over {len(result.grid_points)} grid points…"
            ):
                rng = np.random.default_rng(0)
                mc_new = monte_carlo_validate(
                    result.table,
                    result.selected_candidate_ids,
                    site,
                    n_trials=int(n_trials),
                    rng=rng,
                )
                S.set_mc_validation(st.session_state, mc_new)
            st.success("Monte Carlo done — refresh the heatmap metric to view.")
            st.rerun()

    with col2:
        if mc is not None:
            mc_col1, mc_col2, mc_col3, mc_col4 = st.columns(4)
            mc_col1.metric("Site (MC)", "PASS" if mc.passes_site else "FAIL")
            mc_col2.metric("Outage", f"{mc.outage_pct:.1f}%")
            finite_p90 = mc.p90_array[np.isfinite(mc.p90_array)]
            mc_col3.metric(
                "Median p90",
                f"{np.median(finite_p90) * 100:.0f} cm" if finite_p90.size else "—",
            )
            mc_col4.metric(
                "Worst p90",
                f"{np.max(finite_p90) * 100:.0f} cm" if finite_p90.size else "—",
            )
            target_rows = [
                {
                    "percentile": f"p{int(t.percentile)}",
                    "threshold (m)": t.threshold_m,
                    "required area %": t.required_area_pct,
                    "achieved area %": round(t.area_pct_passing, 1),
                    "status": "✅ PASS" if t.target_passes_site else "❌ FAIL",
                }
                for t in mc.per_target
            ]
            st.dataframe(target_rows, hide_index=True, use_container_width=True)

    st.divider()

    # ---- Sensitivity ---------------------------------------------------
    st.markdown("### Sensitivity — what-if")
    st.caption(
        "Quick what-if without committing to a re-run. **Remove** drops "
        "the anchor from the current selection and re-evaluates. **Ban** "
        "adds it to `constraints.banned_candidate_ids` and re-runs the "
        "full optimizer from scratch (slower)."
    )

    sens_rows = []
    for i, c in enumerate(result.selected_candidates, 1):
        sens_rows.append((i, c))

    for i, c in sens_rows:
        col_label, col_remove, col_ban = st.columns([2, 1, 1])
        with col_label:
            st.write(f"**A{i}** — `{c.id}` at ({c.x:.1f}, {c.y:.1f})")
        with col_remove:
            if st.button("Remove & re-evaluate", key=f"sens_remove_{c.id}"):
                _show_remove_one(result, site, c.id, i)
        with col_ban:
            if st.button("Ban & re-optimize", key=f"sens_ban_{c.id}"):
                _ban_and_reoptimize(c.id)


def _show_remove_one(result, site, candidate_id: str, label_idx: int) -> None:
    """Show a side-by-side delta between the current layout and the same
    layout minus one anchor."""
    selected = [
        cid for cid in result.selected_candidate_ids if cid != candidate_id
    ]
    minus = evaluate_layout(selected, result.table, site)

    current = result.evaluation
    col1, col2, col3 = st.columns(3)
    col1.metric(
        "Pass rate",
        f"{minus.overall_pass_pct:.1f}%",
        delta=f"{minus.overall_pass_pct - current.overall_pass_pct:+.1f}%",
        delta_color="normal",
    )
    col2.metric(
        "Outage",
        f"{minus.outage_pct:.1f}%",
        delta=f"{minus.outage_pct - current.outage_pct:+.1f}%",
        delta_color="inverse",
    )
    col3.metric(
        "Site status (without A{idx})".format(idx=label_idx),
        "PASS" if minus.passes_site else "FAIL",
        delta_color="normal" if minus.passes_site else "inverse",
    )
    if minus.site_pass_reasons:
        st.warning(
            "Removal would break:\n"
            + "\n".join(f"- {r}" for r in minus.site_pass_reasons)
        )
    else:
        st.success("Layout still passes without this anchor.")


def _ban_and_reoptimize(candidate_id: str) -> None:
    """Add the candidate to banned, then re-run optimize() in place."""
    site_raw = S.get_site(st.session_state)
    hardware = S.get_hardware(st.session_state)
    materials = S.get_materials(st.session_state)

    c = site_raw.constraints
    if candidate_id in c.banned_candidate_ids:
        st.info(f"`{candidate_id}` is already banned.")
        return
    new_constraints = Constraints(
        forced_candidate_ids=[
            x for x in c.forced_candidate_ids if x != candidate_id
        ],
        banned_candidate_ids=[*c.banned_candidate_ids, candidate_id],
        locked_anchor_ids=[x for x in c.locked_anchor_ids if x != candidate_id],
    )
    next_site = site_raw.model_copy(update={"constraints": new_constraints})
    S.set_site(st.session_state, next_site)

    with st.spinner(f"Re-optimizing without {candidate_id}…"):
        new_result = optimize(site_in_meters(next_site), hardware, materials)
    S.set_optimization(st.session_state, new_result)
    st.success(
        f"Re-optimized. New layout: {new_result.evaluation.num_anchors} anchors, "
        f"cost {new_result.evaluation.total_cost:.0f} {new_result.evaluation.currency}."
    )
    st.rerun()
