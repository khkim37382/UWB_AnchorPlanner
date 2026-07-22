"""PDF report orchestrator.

Lays out 9 sections via ReportLab SimpleDocTemplate. Each section is
built by a `_section_*` helper that returns a list of flowables; `_doc`
just concatenates them with `PageBreak()` separators.

This intentionally has no UI code — the Streamlit Export tab just calls
`generate_pdf(...)` and serves the resulting file. That makes the
generator usable from scripts and tests as well.
"""
from __future__ import annotations

import io
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from reportlab.lib import colors
from reportlab.lib.units import inch
from reportlab.platypus import (
    Image,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from anchorplan.optimize import OptimizationResult
from anchorplan.reports.figures import (
    build_annotated_blueprint_fig,
    build_p90_heatmap_fig,
    build_worst_case_fig,
)
from anchorplan.reports.styles import (
    CONTENT_W,
    MARGIN_B,
    MARGIN_L,
    MARGIN_R,
    MARGIN_T,
    PAGE_SIZE,
    body_row_style,
    build_paragraph_styles,
    header_row_style,
)
from anchorplan.schema import HardwareProfile, MaterialLibrary, SiteModel
from anchorplan.validate import MCValidationResult, cluster_weak_zones

_FIG_WIDTH = CONTENT_W
_FIG_HEIGHT = 5.5 * inch


def generate_pdf(
    site: SiteModel,
    hardware: HardwareProfile,
    materials: MaterialLibrary,
    optimization: OptimizationResult,
    mc: MCValidationResult | None,
    blueprint_bytes: bytes | None,
    output_path: Path | str,
) -> Path:
    """Produce a 9-section PDF deliverable.

    Parameters
    ----------
    site
        Final SiteModel state.
    hardware, materials
        Library profiles used by the optimizer (printed in the
        assumptions section).
    optimization
        The OptimizationResult to report on. Must have a non-None
        `evaluation` and a non-empty `selected_candidates`.
    mc
        Optional Monte Carlo result. When provided, the worst-case
        heatmap uses observed errors; otherwise it falls back to the
        CRLB p99 estimate.
    blueprint_bytes
        Optional raw image bytes for the blueprint background.
    output_path
        Filesystem path where the PDF is written. `.pdf` extension
        added if missing.
    """
    if optimization.evaluation is None or not optimization.selected_candidates:
        raise ValueError(
            "PDF report requires an optimization with non-empty "
            "selected_candidates. Run optimize() first."
        )

    out = Path(output_path)
    if out.suffix.lower() != ".pdf":
        out = out.with_suffix(".pdf")
    out.parent.mkdir(parents=True, exist_ok=True)

    styles = build_paragraph_styles()
    doc = SimpleDocTemplate(
        str(out),
        pagesize=PAGE_SIZE,
        leftMargin=MARGIN_L,
        rightMargin=MARGIN_R,
        topMargin=MARGIN_T,
        bottomMargin=MARGIN_B,
        title=site.project_name,
        author="AnchorPlan",
    )

    flowables: list = []
    flowables.extend(_section_cover(site, optimization, styles))
    flowables.append(PageBreak())
    flowables.extend(_section_assumptions(site, hardware, materials, styles))
    flowables.append(PageBreak())
    flowables.extend(
        _section_blueprint(site, optimization, blueprint_bytes, styles)
    )
    flowables.append(PageBreak())
    flowables.extend(_section_p90_heatmap(site, optimization, mc, styles))
    flowables.append(PageBreak())
    flowables.extend(_section_worst_case(site, optimization, mc, styles))
    flowables.append(PageBreak())
    flowables.extend(_section_anchor_table(site, optimization, styles))
    flowables.append(PageBreak())
    flowables.extend(_section_weak_zones(site, optimization, mc, styles))
    flowables.append(PageBreak())
    flowables.extend(_section_bom(site, optimization, styles))
    flowables.append(PageBreak())
    flowables.extend(_section_installer_notes(site, hardware, styles))

    doc.build(flowables)
    return out


# ---------------------------------------------------------------- sections


def _section_cover(
    site: SiteModel, opt: OptimizationResult, styles
) -> list:
    ev = opt.evaluation
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    pass_text = (
        f"<font color='#0a8a3b'>PASSES</font>" if ev.passes_site
        else f"<font color='#d9534f'>FAILS</font>"
    )
    out = [
        Spacer(1, 1.5 * inch),
        Paragraph(site.project_name, styles["cover_title"]),
        Paragraph(
            f"UWB anchor placement plan • generated {today}",
            styles["cover_subtitle"],
        ),
        Spacer(1, 0.4 * inch),
        Paragraph(
            f"Site {pass_text} the configured accuracy floor.",
            styles["body"],
        ),
        Spacer(1, 0.3 * inch),
    ]
    # Summary table
    data = [
        ["Anchors selected", f"{ev.num_anchors}"],
        [
            "Total cost",
            f"{ev.total_cost:.0f} {ev.currency}",
        ],
        ["Overall pass rate", f"{ev.overall_pass_pct:.1f}%"],
        ["Outage", f"{ev.outage_pct:.2f}%"],
        ["Visibility pass", f"{ev.visibility_pass_pct:.1f}%"],
        ["GDOP pass", f"{ev.gdop_pass_pct:.1f}%"],
        ["Angular-spread pass", f"{ev.angular_spread_pass_pct:.1f}%"],
        [
            "Redundancy mode",
            site.settings.redundancy_mode,
        ],
    ]
    tbl = Table(data, colWidths=[2.5 * inch, 2 * inch])
    tbl.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
                ("FONTSIZE", (0, 0), (-1, -1), 11),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("LINEBELOW", (0, 0), (-1, -1), 0.5, colors.lightgrey),
                ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
            ]
        )
    )
    out.append(tbl)
    return out


def _section_assumptions(
    site: SiteModel,
    hardware: HardwareProfile,
    materials: MaterialLibrary,
    styles,
) -> list:
    s = site.settings
    targets_str = "; ".join(
        f"p{int(t.percentile)}≤{t.threshold_m}m @ {int(t.required_area_pct)}% area"
        for t in s.accuracy_targets
    )
    body = [
        Paragraph("Assumptions", styles["h1"]),
        Paragraph(
            f"<b>Hardware profile:</b> {hardware.display_name} "
            f"({hardware.center_frequency_hz / 1e9:.1f} GHz, "
            f"{hardware.bandwidth_hz / 1e6:.0f} MHz BW, "
            f"anchor h={hardware.default_anchor_height_m} m, "
            f"tag h={hardware.default_tag_height_m} m, "
            f"max range {hardware.max_range_m} m)",
            styles["body"],
        ),
        Paragraph(
            f"<b>Default material:</b> {site.default_material_id} "
            f"(library: {', '.join(materials.ids())})",
            styles["body"],
        ),
        Paragraph(
            f"<b>Tag scenario:</b> {site.tag.type} at {site.tag.height_m} m",
            styles["body"],
        ),
        Paragraph(
            f"<b>Accuracy targets:</b> {targets_str}; "
            f"max outage {s.max_outage_area_pct}%",
            styles["body"],
        ),
        Paragraph(
            f"<b>Visibility mode:</b> {s.visibility_mode} "
            f"(required detectable={s.required_detectable}, LOS={s.required_los})",
            styles["body"],
        ),
        Paragraph(
            f"<b>Geometry constraints:</b> GDOP ≤ {s.gdop_threshold}, "
            f"angular spread ≥ {s.angular_spread_min_deg}°",
            styles["body"],
        ),
        Paragraph(
            f"<b>Redundancy:</b> {s.redundancy_mode}",
            styles["body"],
        ),
        Paragraph(
            f"<b>Sampling:</b> grid {s.grid_spacing_m} m, "
            f"wall-candidate spacing {s.wall_candidate_spacing_m} m, "
            f"body shadow {'enabled' if s.body_shadow_enabled else 'disabled'}",
            styles["body"],
        ),
    ]

    # Per-object material overrides count
    overrides = sum(
        1
        for coll in (
            site.walls,
            site.obstacles,
            site.columns,
            site.racks,
        )
        for obj in coll
        if getattr(obj, "material_id", None) not in (None, site.default_material_id)
    )
    if overrides:
        body.append(
            Paragraph(
                f"<b>Material overrides:</b> {overrides} object(s) override the "
                f"site default.",
                styles["body"],
            )
        )

    forced = site.constraints.forced_candidate_ids
    banned = site.constraints.banned_candidate_ids
    locked = site.constraints.locked_anchor_ids
    if forced or banned or locked:
        body.append(
            Paragraph(
                f"<b>Constraints:</b> forced={len(forced)}, banned={len(banned)}, "
                f"locked={len(locked)}",
                styles["body"],
            )
        )

    return body


def _section_blueprint(
    site: SiteModel,
    opt: OptimizationResult,
    blueprint_bytes: bytes | None,
    styles,
) -> list:
    img_bytes = build_annotated_blueprint_fig(site, opt, blueprint_bytes)
    return [
        Paragraph("Annotated blueprint", styles["h1"]),
        _image(img_bytes),
        Paragraph(
            "Tracking zones (dashed blue), obstacles (red), walls (gray), "
            "anchors as triangles labeled A1..An, weak zones (dotted dark red), "
            "reference point as a green plus.",
            styles["caption"],
        ),
    ]


def _section_p90_heatmap(
    site: SiteModel,
    opt: OptimizationResult,
    mc: MCValidationResult | None,
    styles,
) -> list:
    img_bytes = build_p90_heatmap_fig(site, opt, mc)
    return [
        Paragraph("Coverage heatmap — p90 (CRLB)", styles["h1"]),
        _image(img_bytes),
        Paragraph(
            "Per-grid-point p90 positioning error predicted by the Cramér-Rao "
            "lower bound. Cooler colors = better.",
            styles["caption"],
        ),
    ]


def _section_worst_case(
    site: SiteModel,
    opt: OptimizationResult,
    mc: MCValidationResult | None,
    styles,
) -> list:
    img_bytes = build_worst_case_fig(site, opt, mc)
    source = "Monte Carlo observed" if mc is not None else "CRLB p99"
    return [
        Paragraph(f"Worst-case error — {source}", styles["h1"]),
        _image(img_bytes),
        Paragraph(
            "Worst observed error per grid point. The PDF was generated "
            "with Monte Carlo validation."
            if mc is not None
            else "The PDF was generated without a Monte Carlo run — values "
            "shown are the CRLB p99 prediction.",
            styles["caption"],
        ),
    ]


def _section_anchor_table(
    site: SiteModel, opt: OptimizationResult, styles
) -> list:
    ref = site.reference_point
    cost = site.cost_model
    header = [
        "Label",
        "candidate_id",
        "x (m)",
        "y (m)",
        "z (m)",
        "Mount",
        f"Cost ({cost.currency})",
        "Δx_ref",
        "Δy_ref",
    ]
    rows = [header]
    for i, c in enumerate(opt.selected_candidates, 1):
        per_cost = cost.cost_of(c.mount_type, c.hardware_profile_id, c.preferred)
        rows.append(
            [
                f"A{i}",
                c.id,
                f"{c.x:.2f}",
                f"{c.y:.2f}",
                f"{c.z:.2f}",
                c.mount_type,
                f"{per_cost:.2f}",
                f"{c.x - (ref.x if ref else 0):.2f}",
                f"{c.y - (ref.y if ref else 0):.2f}",
            ]
        )
    tbl = Table(rows, repeatRows=1, hAlign="LEFT")
    tbl.setStyle(TableStyle(header_row_style() + body_row_style()))
    return [
        Paragraph("Anchor placement schedule", styles["h1"]),
        Paragraph(
            f"{len(opt.selected_candidates)} anchors. Offsets are measured "
            f"from the reference point "
            + (f"({ref.x:.2f}, {ref.y:.2f}) labeled \"{ref.label}\"." if ref else "(none set)."),
            styles["caption"],
        ),
        tbl,
    ]


def _section_weak_zones(
    site: SiteModel,
    opt: OptimizationResult,
    mc: MCValidationResult | None,
    styles,
) -> list:
    mc_worst = (
        {p.point_id: p.worst_error_m for p in mc.per_point} if mc else None
    )
    zones = cluster_weak_zones(
        opt.evaluation.per_point,
        grid_spacing_m=site.settings.grid_spacing_m,
        mc_worst_errors=mc_worst,
    )
    out = [Paragraph("Weak zones", styles["h1"])]
    if not zones:
        out.append(
            Paragraph(
                "No weak zones — every sampled grid point passes the "
                "configured accuracy floor.",
                styles["body"],
            )
        )
        return out

    header = [
        "Zone",
        "Area (m²)",
        "Centroid",
        "Severity",
        "Dominant fail",
        "Points",
        "Suggested fix",
    ]
    rows = [header]
    for z in zones:
        rows.append(
            [
                z.id,
                f"{z.area_m2:.1f}",
                f"({z.centroid.x:.1f}, {z.centroid.y:.1f})",
                z.severity,
                z.dominant_fail_reason,
                str(z.failing_point_count),
                _shrink(z.suggested_fix, 70),
            ]
        )
    tbl = Table(rows, repeatRows=1, hAlign="LEFT")
    tbl.setStyle(TableStyle(header_row_style() + body_row_style()))
    out.append(tbl)
    return out


def _section_bom(site: SiteModel, opt: OptimizationResult, styles) -> list:
    cost = site.cost_model
    by_mount: dict[str, dict] = {}
    for c in opt.selected_candidates:
        b = by_mount.setdefault(
            c.mount_type, {"count": 0, "hardware": 0.0, "labor": 0.0, "bonus": 0.0}
        )
        b["count"] += 1
        b["hardware"] += cost.hardware_unit_cost.get(c.hardware_profile_id, 0.0)
        b["labor"] += cost.mount_labor_cost_by_type.get(c.mount_type, 0.0)
        if c.preferred:
            b["bonus"] += cost.manual_preference_bonus

    header = [
        "Mount type",
        "Count",
        f"Hardware ({cost.currency})",
        f"Labor ({cost.currency})",
        f"Preferred bonus ({cost.currency})",
        f"Subtotal ({cost.currency})",
    ]
    rows = [header]
    total = 0.0
    for k, b in sorted(by_mount.items()):
        subtotal = b["hardware"] + b["labor"] - b["bonus"]
        total += subtotal
        rows.append(
            [
                k,
                str(b["count"]),
                f"{b['hardware']:.2f}",
                f"{b['labor']:.2f}",
                f"-{b['bonus']:.2f}",
                f"{subtotal:.2f}",
            ]
        )
    rows.append(["TOTAL", str(opt.evaluation.num_anchors), "", "", "", f"{total:.2f}"])

    tbl = Table(rows, repeatRows=1, hAlign="LEFT")
    tbl.setStyle(
        TableStyle(
            header_row_style()
            + body_row_style()
            + [
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("LINEABOVE", (0, -1), (-1, -1), 1, colors.HexColor("#888888")),
            ]
        )
    )
    return [
        Paragraph("BOM / cost summary", styles["h1"]),
        tbl,
        Paragraph(
            "Cost components: hardware unit cost (per anchor), mount labor "
            "(per mount type), preferred-candidate bonus (subtracted).",
            styles["caption"],
        ),
    ]


def _section_installer_notes(
    site: SiteModel, hardware: HardwareProfile, styles
) -> list:
    notes = [
        f"Anchors should be mounted at the planned heights "
        f"({hardware.default_anchor_height_m} m default for wall mounts). "
        f"Ceiling mounts use the per-zone configured height.",
        "All cabling and PoE switch placement are out of scope for this "
        "report. Verify the host network supports the anchor unit's "
        "max throughput.",
        "After installation, perform a field validation pass: walk the "
        "tracking area with a calibrated tag and confirm observed errors "
        "match the simulated values in the heatmap section. Areas where "
        "the observed error exceeds the predicted bound by >2× warrant "
        "investigation (mis-aligned antenna, unexpected NLOS, or local "
        "interference).",
        "The materials database used here is a starting library; refine "
        "values against your facility's actual wall composition if you "
        "have measured loss data.",
    ]
    out = [Paragraph("Installer notes", styles["h1"])]
    for n in notes:
        out.append(Paragraph(n, styles["body"]))
        out.append(Spacer(1, 0.06 * inch))
    out.append(
        Paragraph(
            f"Hardware: <font name='Courier'>{hardware.id}</font> • "
            f"Center freq {hardware.center_frequency_hz / 1e9:.2f} GHz • "
            f"BW {hardware.bandwidth_hz / 1e6:.0f} MHz • "
            f"Calibration residual {hardware.calibration_residual_m * 100:.1f} cm",
            styles["caption"],
        )
    )
    return out


# ---------------------------------------------------------------- helpers


def _image(img_bytes: bytes) -> Image:
    """Wrap PNG bytes in a ReportLab Image flowable, scaled to fit content
    width."""
    return Image(io.BytesIO(img_bytes), width=_FIG_WIDTH, height=_FIG_HEIGHT)


def _shrink(text: str, max_len: int) -> str:
    return text if len(text) <= max_len else text[: max_len - 1] + "…"
