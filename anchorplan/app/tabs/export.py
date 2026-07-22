"""Export tab — .anchorproj + CSV + PDF report."""
from __future__ import annotations

import csv
import io
import tempfile

import streamlit as st

from anchorplan.app import state as S
from anchorplan.app.coords import site_in_meters
from anchorplan.persistence import save_project
from anchorplan.reports import generate_pdf


def render() -> None:
    st.subheader("Export")

    site = S.get_site(st.session_state)
    result = S.get_optimization(st.session_state)
    bp_bytes, bp_ext = S.get_blueprint(st.session_state)
    cost = site.cost_model

    # ---- .anchorproj -----------------------------------------------------
    st.markdown("### Project archive")
    st.caption(
        "`.anchorproj` is a zip containing the SiteModel JSON, blueprint, "
        "and any cached results."
    )
    try:
        with tempfile.NamedTemporaryFile(
            suffix=".anchorproj", delete=False
        ) as f:
            tmp_path = f.name
        save_project(
            site,
            bp_bytes if bp_bytes else b"",
            bp_ext if bp_bytes else "png",
            tmp_path,
        )
        with open(tmp_path, "rb") as f:
            st.download_button(
                "Download .anchorproj",
                data=f.read(),
                file_name=f"{_sanitize(site.project_name)}.anchorproj",
                mime="application/zip",
                use_container_width=True,
            )
    except Exception as e:  # pragma: no cover — UI surface only
        st.error(f"Could not build archive: {e}")

    # ---- CSV anchor schedule ---------------------------------------------
    st.markdown("### CSV anchor schedule")
    if result is None or not result.selected_candidates:
        st.info(
            "Run optimization first (see the Optimize tab) to enable CSV export."
        )
    else:
        buf = io.StringIO()
        writer = csv.writer(buf)
        ref = site.reference_point
        writer.writerow(
            [
                "label",
                "candidate_id",
                "x_m",
                "y_m",
                "z_m",
                "mount_type",
                "antenna_orientation",
                "preferred",
                f"per_unit_cost_{cost.currency}",
                "offset_x_from_ref_m",
                "offset_y_from_ref_m",
            ]
        )
        for i, c in enumerate(result.selected_candidates, 1):
            per_cost = cost.cost_of(c.mount_type, c.hardware_profile_id, c.preferred)
            writer.writerow(
                [
                    f"A{i}",
                    c.id,
                    round(c.x, 3),
                    round(c.y, 3),
                    round(c.z, 3),
                    c.mount_type,
                    c.antenna_orientation,
                    c.preferred,
                    round(per_cost, 2),
                    round(c.x - (ref.x if ref else 0.0), 3),
                    round(c.y - (ref.y if ref else 0.0), 3),
                ]
            )
        st.download_button(
            "Download anchor schedule (CSV)",
            data=buf.getvalue(),
            file_name=f"{_sanitize(site.project_name)}_anchors.csv",
            mime="text/csv",
            use_container_width=True,
        )

    # ---- Per-grid-point CSV ----------------------------------------------
    if result is not None and result.evaluation is not None:
        st.markdown("### Per-grid-point CSV (engineering detail)")
        buf = io.StringIO()
        writer = csv.writer(buf)
        n_targets = len(site.settings.accuracy_targets)
        writer.writerow(
            [
                "point_id",
                "x_m",
                "y_m",
                "detectable_count",
                "los_count",
                "visibility_pass",
                "crlb_solvable",
                "gdop",
                "gdop_pass",
                "angular_spread_deg",
                "angular_spread_pass",
                "in_outage",
                *[
                    f"err_p{int(t.percentile)}_m"
                    for t in site.settings.accuracy_targets
                ],
                *[
                    f"pass_p{int(t.percentile)}"
                    for t in site.settings.accuracy_targets
                ],
                "overall_pass",
                "failure_reasons",
            ]
        )
        for p in result.evaluation.per_point:
            writer.writerow(
                [
                    p.point_id,
                    round(p.x, 3),
                    round(p.y, 3),
                    p.detectable_count,
                    p.los_count,
                    p.visibility_pass,
                    p.crlb_solvable,
                    round(p.gdop, 3) if isinstance(p.gdop, float) else p.gdop,
                    p.gdop_pass,
                    round(p.angular_spread_deg, 1),
                    p.angular_spread_pass,
                    p.in_outage,
                    *[round(e, 4) for e in p.errors_at_targets_m[:n_targets]],
                    *p.per_target_pass[:n_targets],
                    p.overall_pass,
                    ";".join(p.failure_reasons),
                ]
            )
        st.download_button(
            "Download grid-point detail (CSV)",
            data=buf.getvalue(),
            file_name=f"{_sanitize(site.project_name)}_grid_points.csv",
            mime="text/csv",
            use_container_width=True,
        )

    # ---- PDF report ------------------------------------------------------
    st.markdown("### PDF report")
    if result is None or result.evaluation is None or not result.selected_candidates:
        st.info(
            "Run optimization first (see the Optimize tab) to enable PDF export."
        )
    else:
        st.caption(
            "Produces a 9-section deliverable: cover • assumptions • "
            "annotated blueprint • p90 heatmap • worst-case heatmap • "
            "anchor schedule • weak zones • BOM/cost • installer notes."
        )
        hardware = S.get_hardware(st.session_state)
        materials = S.get_materials(st.session_state)
        mc = S.get_mc_validation(st.session_state)

        if st.button("Generate PDF", type="primary", use_container_width=True):
            try:
                with st.spinner("Rendering PDF…"):
                    with tempfile.NamedTemporaryFile(
                        suffix=".pdf", delete=False
                    ) as f:
                        tmp_path = f.name
                    # The OptimizationResult holds meter-space anchor/grid
                    # positions; convert the site too so the PDF's heatmap
                    # axes align. The embedded blueprint image stays at
                    # native pixel resolution (the annotated-blueprint
                    # figure won't line up with overlay geometry — Phase
                    # 15.5 item).
                    generate_pdf(
                        site_in_meters(site),
                        hardware,
                        materials,
                        optimization=result,
                        mc=mc,
                        blueprint_bytes=bp_bytes,
                        output_path=tmp_path,
                    )
                with open(tmp_path, "rb") as f:
                    pdf_bytes = f.read()
                st.download_button(
                    "Download PDF report",
                    data=pdf_bytes,
                    file_name=f"{_sanitize(site.project_name)}.pdf",
                    mime="application/pdf",
                    use_container_width=True,
                )
                st.success(
                    "PDF ready — "
                    + (
                        "uses Monte Carlo observed worst case."
                        if mc is not None
                        else "uses CRLB p99 as the worst-case fallback (run MC for observed)."
                    )
                )
            except Exception as e:  # pragma: no cover — UI surface only
                st.error(f"PDF generation failed: {e}")


def _sanitize(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in name) or "project"
