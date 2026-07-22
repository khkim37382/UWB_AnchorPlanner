"""Interactive Plotly heatmap for the Results tab.

Builds a `plotly.graph_objects.Figure` with up to four layered traces:

  1. Geometry backdrop: tracking zones (light blue outline), walls
     (gray lines), obstacles (red fill).
  2. Grid-point scatter colored by the chosen metric, with a hover
     popover showing per-point diagnostics.
  3. Selected anchors as small circular markers labeled A1..An.
  4. Weak-zone polygons as translucent red fills.

The same module also exposes a metric registry so the UI tab can drive
mode selection from one place.

PDF export (Phase 14) reuses this module via `to_matplotlib(...)` —
deferred for now, but the structure makes adding it straightforward.
"""
from __future__ import annotations

from typing import Iterable, Literal

import numpy as np
import plotly.graph_objects as go

from anchorplan.optimize import OptimizationResult
from anchorplan.optimize.evaluation import PerPointResult
from anchorplan.schema import Point2D, SiteModel
from anchorplan.validate import MCValidationResult, cluster_weak_zones

HeatmapMetric = Literal[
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


METRIC_LABELS: dict[HeatmapMetric, str] = {
    "overall_pass": "Per-point pass (1) / fail (0)",
    "p90_error": "p90 error — CRLB (m)",
    "p99_error": "p99 error — CRLB (m)",
    "detectable_count": "Detectable anchor count",
    "los_count": "LOS anchor count",
    "gdop": "GDOP",
    "angular_spread": "Angular spread (°)",
    "outage_only": "In outage (1 = yes)",
    "mc_p90": "p90 error — Monte Carlo (m)",
    "mc_worst": "Worst error — Monte Carlo (m)",
}


def metric_available(metric: HeatmapMetric, mc: MCValidationResult | None) -> bool:
    """Some metrics require Monte Carlo validation."""
    if metric in ("mc_p90", "mc_worst"):
        return mc is not None
    return True


# ---------------------------------------------------------------- value extraction


def _per_point_values(
    metric: HeatmapMetric,
    per_point: list[PerPointResult],
    mc: MCValidationResult | None,
) -> tuple[np.ndarray, str, str]:
    """Return (values, colorscale, label) for the chosen metric."""
    n = len(per_point)
    if metric == "overall_pass":
        return (
            np.array([1.0 if p.overall_pass else 0.0 for p in per_point]),
            "RdYlGn",
            METRIC_LABELS[metric],
        )
    if metric == "p90_error":
        return (
            np.array(
                [
                    p.errors_at_targets_m[0] if p.crlb_solvable else np.nan
                    for p in per_point
                ]
            ),
            "Viridis_r",
            METRIC_LABELS[metric],
        )
    if metric == "p99_error":
        return (
            np.array(
                [
                    p.errors_at_targets_m[1]
                    if (p.crlb_solvable and len(p.errors_at_targets_m) > 1)
                    else np.nan
                    for p in per_point
                ]
            ),
            "Viridis_r",
            METRIC_LABELS[metric],
        )
    if metric == "detectable_count":
        return (
            np.array([p.detectable_count for p in per_point], dtype=float),
            "Viridis",
            METRIC_LABELS[metric],
        )
    if metric == "los_count":
        return (
            np.array([p.los_count for p in per_point], dtype=float),
            "Viridis",
            METRIC_LABELS[metric],
        )
    if metric == "gdop":
        vals = np.array(
            [
                p.gdop if (p.crlb_solvable and np.isfinite(p.gdop)) else np.nan
                for p in per_point
            ]
        )
        return vals, "Viridis_r", METRIC_LABELS[metric]
    if metric == "angular_spread":
        return (
            np.array([p.angular_spread_deg for p in per_point], dtype=float),
            "Viridis",
            METRIC_LABELS[metric],
        )
    if metric == "outage_only":
        return (
            np.array([1.0 if p.in_outage else 0.0 for p in per_point]),
            "Reds",
            METRIC_LABELS[metric],
        )
    if metric in ("mc_p90", "mc_worst"):
        if mc is None:
            return np.full(n, np.nan), "Viridis_r", METRIC_LABELS[metric]
        arr = mc.p90_array if metric == "mc_p90" else mc.worst_array
        # Replace inf with nan for plotting
        return (
            np.where(np.isfinite(arr), arr, np.nan),
            "Viridis_r",
            METRIC_LABELS[metric],
        )
    raise ValueError(f"unknown metric: {metric}")


def _hover_text(
    per_point: list[PerPointResult],
    mc: MCValidationResult | None,
) -> list[str]:
    """Per-point hover string. Plotly renders it via `hovertemplate`."""
    out = []
    mc_lookup = {p.point_id: p for p in mc.per_point} if mc else {}
    for p in per_point:
        lines = [
            f"<b>point #{p.point_id}</b>  ({p.x:.1f}, {p.y:.1f})",
            f"detectable: {p.detectable_count} • LOS: {p.los_count}",
            f"GDOP: {p.gdop:.2f}" if p.crlb_solvable else "GDOP: —",
            f"spread: {p.angular_spread_deg:.0f}°",
        ]
        for k, err in enumerate(p.errors_at_targets_m):
            if not np.isfinite(err):
                continue
            lines.append(f"p?_{k}: {err * 100:.0f} cm")
        if mc and p.point_id in mc_lookup:
            mp = mc_lookup[p.point_id]
            if np.isfinite(mp.p90_error_m):
                lines.append(f"MC p90: {mp.p90_error_m * 100:.0f} cm")
            if np.isfinite(mp.worst_error_m):
                lines.append(f"MC worst: {mp.worst_error_m * 100:.0f} cm")
        if p.failure_reasons:
            lines.append("⚠ " + ", ".join(p.failure_reasons))
        elif p.overall_pass:
            lines.append("✅ passing")
        out.append("<br>".join(lines))
    return out


# ---------------------------------------------------------------- geometry traces


def _polygon_trace(
    polygons: Iterable[list[Point2D]],
    name: str,
    line_color: str,
    fill_color: str | None = None,
    dash: str | None = None,
) -> list[go.Scatter]:
    traces: list[go.Scatter] = []
    for poly in polygons:
        if not poly:
            continue
        xs = [p.x for p in poly] + [poly[0].x]
        ys = [p.y for p in poly] + [poly[0].y]
        trace = go.Scatter(
            x=xs,
            y=ys,
            mode="lines",
            line=dict(color=line_color, width=1.5, dash=dash or "solid"),
            fill="toself" if fill_color else None,
            fillcolor=fill_color,
            hoverinfo="skip",
            showlegend=False,
            name=name,
        )
        traces.append(trace)
    return traces


def _wall_trace(site: SiteModel) -> go.Scatter | None:
    if not site.walls:
        return None
    xs: list[float | None] = []
    ys: list[float | None] = []
    for w in site.walls:
        xs.extend([w.p1.x, w.p2.x, None])
        ys.extend([w.p1.y, w.p2.y, None])
    return go.Scatter(
        x=xs,
        y=ys,
        mode="lines",
        line=dict(color="#444", width=2),
        hoverinfo="skip",
        showlegend=False,
        name="walls",
    )


# ---------------------------------------------------------------- main entry


def build_plotly_heatmap(
    result: OptimizationResult,
    site: SiteModel,
    mc: MCValidationResult | None,
    metric: HeatmapMetric = "overall_pass",
) -> go.Figure:
    """Render the heatmap as a Plotly Figure.

    `mc` is optional — pass it to enable the `mc_p90`/`mc_worst` metrics
    and to enrich the hover popover with observed errors. Passing None
    falls back to CRLB-only data.
    """
    per_point = result.evaluation.per_point if result.evaluation else []

    fig = go.Figure()

    # --- 1. Backdrop: tracking zones (dashed blue) ---
    for t in _polygon_trace(
        (z.polygon for z in site.tracking_zones),
        name="tracking zone",
        line_color="#2c7be5",
        fill_color="rgba(44, 123, 229, 0.05)",
        dash="dash",
    ):
        fig.add_trace(t)

    # --- 2. Obstacles (red translucent fill) ---
    for t in _polygon_trace(
        (o.polygon for o in site.obstacles),
        name="obstacle",
        line_color="#d9534f",
        fill_color="rgba(217, 83, 79, 0.18)",
    ):
        fig.add_trace(t)

    # --- 3. Walls ---
    wt = _wall_trace(site)
    if wt is not None:
        fig.add_trace(wt)

    # --- 4. Grid-point heatmap ---
    if per_point:
        values, colorscale, label = _per_point_values(metric, per_point, mc)
        fig.add_trace(
            go.Scatter(
                x=[p.x for p in per_point],
                y=[p.y for p in per_point],
                mode="markers",
                marker=dict(
                    color=values,
                    colorscale=colorscale,
                    size=7,
                    showscale=True,
                    colorbar=dict(title=dict(text=label, side="right")),
                    line=dict(width=0),
                ),
                hovertext=_hover_text(per_point, mc),
                hoverinfo="text",
                showlegend=False,
                name="grid",
            )
        )

    # --- 5. Weak-zone polygons (only when something fails) ---
    if per_point:
        weak = cluster_weak_zones(per_point, grid_spacing_m=site.settings.grid_spacing_m)
        for z in weak:
            xs = [p.x for p in z.polygon] + [z.polygon[0].x]
            ys = [p.y for p in z.polygon] + [z.polygon[0].y]
            fig.add_trace(
                go.Scatter(
                    x=xs,
                    y=ys,
                    mode="lines",
                    line=dict(color="#7a1b1b", width=1.5, dash="dot"),
                    fill="toself",
                    fillcolor="rgba(122, 27, 27, 0.12)",
                    hovertext=(
                        f"<b>{z.id}</b><br>"
                        f"area: {z.area_m2:.1f} m²<br>"
                        f"severity: {z.severity}<br>"
                        f"reason: {z.dominant_fail_reason}<br>"
                        f"{z.suggested_fix}"
                    ),
                    hoverinfo="text",
                    showlegend=False,
                    name=z.id,
                )
            )

    # --- 6. Selected anchors (triangles + labels) ---
    if result.selected_candidates:
        xs = [c.x for c in result.selected_candidates]
        ys = [c.y for c in result.selected_candidates]
        labels = [f"A{i+1}" for i in range(len(result.selected_candidates))]
        hover = [
            f"<b>{lbl}</b><br>"
            f"id: {c.id}<br>"
            f"mount: {c.mount_type}<br>"
            f"position: ({c.x:.1f}, {c.y:.1f}, {c.z:.1f})<br>"
            f"orientation: {c.antenna_orientation}"
            for lbl, c in zip(labels, result.selected_candidates)
        ]
        fig.add_trace(
            go.Scatter(
                x=xs,
                y=ys,
                mode="markers+text",
                marker=dict(
                    symbol="circle",
                    size=9,
                    color="#111",
                    line=dict(color="#fff", width=1.5),
                ),
                text=labels,
                textposition="top center",
                textfont=dict(size=9, color="#111"),
                hovertext=hover,
                hoverinfo="text",
                showlegend=False,
                name="anchors",
            )
        )

    fig.update_layout(
        margin=dict(l=10, r=10, t=10, b=10),
        # Drag to pan, scroll to zoom (scrollZoom enabled in st.plotly_chart
        # config). Double-click resets the view.
        dragmode="pan",
        xaxis=dict(title="x (m)", scaleanchor="y", scaleratio=1),
        yaxis=dict(title="y (m)", autorange="reversed"),
        height=820,
        plot_bgcolor="#fff",
    )
    return fig
