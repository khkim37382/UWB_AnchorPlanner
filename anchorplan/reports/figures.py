"""matplotlib figure builders for the PDF report.

Each `build_*_fig(...)` returns PNG bytes (ready to drop into a
ReportLab `Image` flowable). The PDF orchestrator never sees a
matplotlib Figure directly — it just gets the rendered pixels.

Three figures ship:
  - annotated_blueprint: blueprint image + zones + walls + obstacles +
    anchors + weak zones
  - p90_heatmap: scatter of grid points colored by p90 error + anchors
  - worst_case_fig: scatter colored by MC worst (if available) else
    CRLB-derived worst

Color/style choices mirror the live Plotly heatmap so PDF and app look
the same.
"""
from __future__ import annotations

import io
from typing import Iterable

import numpy as np
from matplotlib import patches as mpatches
from matplotlib import pyplot as plt

from anchorplan.optimize import OptimizationResult
from anchorplan.optimize.evaluation import PerPointResult
from anchorplan.schema import Point2D, SiteModel
from anchorplan.validate import MCValidationResult, cluster_weak_zones

# Keep PNGs reasonable in size for embedding
_DPI = 130


def _save_to_png(fig: plt.Figure) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=_DPI, bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()


def _polygon_xy(poly: list[Point2D]) -> tuple[list[float], list[float]]:
    xs = [p.x for p in poly] + [poly[0].x]
    ys = [p.y for p in poly] + [poly[0].y]
    return xs, ys


def _maybe_load_blueprint(blueprint_bytes: bytes | None) -> np.ndarray | None:
    """Decode blueprint bytes into a numpy array ready for plt.imshow.
    Returns None if no blueprint or decoding fails."""
    if not blueprint_bytes:
        return None
    try:
        import cv2  # imported lazily so reports stays import-safe even

        # without cv2 (e.g. headless CI without the dep installed)
        arr = np.frombuffer(blueprint_bytes, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            return None
        # cv2 returns BGR; matplotlib expects RGB
        return img[:, :, ::-1]
    except Exception:
        return None


# ---------------------------------------------------------------- annotated blueprint


def build_annotated_blueprint_fig(
    site: SiteModel,
    result: OptimizationResult,
    blueprint_bytes: bytes | None = None,
) -> bytes:
    """Annotated blueprint: zones, walls, obstacles, weak zones, anchors."""
    fig, ax = plt.subplots(figsize=(9, 6))

    bp_img = _maybe_load_blueprint(blueprint_bytes)
    if bp_img is not None:
        ax.imshow(bp_img, origin="upper", interpolation="nearest")

    # Tracking zones (dashed blue + 5% fill)
    for z in site.tracking_zones:
        xs, ys = _polygon_xy(z.polygon)
        ax.fill(xs, ys, alpha=0.05, color="#2c7be5", linewidth=0)
        ax.plot(xs, ys, color="#2c7be5", linestyle="--", linewidth=1.5)

    # Obstacles (red translucent fill)
    for o in site.obstacles:
        xs, ys = _polygon_xy(o.polygon)
        ax.fill(xs, ys, alpha=0.18, color="#d9534f", linewidth=0)
        ax.plot(xs, ys, color="#d9534f", linewidth=1.5)

    # Walls
    for w in site.walls:
        ax.plot([w.p1.x, w.p2.x], [w.p1.y, w.p2.y], color="#222", linewidth=1.6)

    # Weak zones from CRLB
    if result.evaluation is not None:
        weak = cluster_weak_zones(
            result.evaluation.per_point,
            grid_spacing_m=site.settings.grid_spacing_m,
        )
        for z in weak:
            xs, ys = _polygon_xy(z.polygon)
            ax.fill(xs, ys, alpha=0.18, color="#7a1b1b", linewidth=0)
            ax.plot(xs, ys, color="#7a1b1b", linewidth=1, linestyle=":")

    # Anchors as triangles with labels
    for i, c in enumerate(result.selected_candidates, 1):
        ax.scatter(
            c.x,
            c.y,
            marker="^",
            s=90,
            facecolors="#000",
            edgecolors="#fff",
            linewidths=1.2,
            zorder=5,
        )
        ax.annotate(
            f"A{i}",
            (c.x, c.y),
            textcoords="offset points",
            xytext=(6, 6),
            fontsize=8,
            fontweight="bold",
            color="#000",
            zorder=5,
        )

    # Reference point
    if site.reference_point is not None:
        rp = site.reference_point
        ax.scatter(
            rp.x,
            rp.y,
            marker="+",
            s=150,
            color="#0a8a3b",
            linewidths=2,
            zorder=4,
        )
        ax.annotate(
            rp.label,
            (rp.x, rp.y),
            textcoords="offset points",
            xytext=(8, -10),
            fontsize=8,
            color="#0a8a3b",
        )

    ax.set_aspect("equal")
    if bp_img is None:
        # Without a blueprint, invert Y so canvas-style coordinates read
        # top-down (matches the editor).
        ax.invert_yaxis()
    ax.set_xlabel("x (image px / m)")
    ax.set_ylabel("y")
    ax.set_title("Annotated blueprint with anchor placement")

    # Legend (small)
    legend_handles = [
        mpatches.Patch(color="#2c7be5", alpha=0.4, label="Tracking zone"),
        mpatches.Patch(color="#d9534f", alpha=0.4, label="Obstacle"),
        mpatches.Patch(color="#7a1b1b", alpha=0.4, label="Weak zone"),
    ]
    ax.legend(handles=legend_handles, loc="lower right", fontsize=7, framealpha=0.9)

    return _save_to_png(fig)


# ---------------------------------------------------------------- p90 heatmap


def _heatmap_values(
    per_point: list[PerPointResult],
    metric: str,
    mc: MCValidationResult | None,
) -> tuple[np.ndarray, str, str]:
    if metric == "p90":
        return (
            np.array(
                [
                    p.errors_at_targets_m[0] if p.crlb_solvable else np.nan
                    for p in per_point
                ]
            ),
            "viridis_r",
            "p90 error (m, CRLB estimate)",
        )
    if metric == "worst":
        # If MC ran, use the observed worst; otherwise use CRLB p99
        if mc is not None:
            arr = mc.worst_array
            arr = np.where(np.isfinite(arr), arr, np.nan)
            return arr, "viridis_r", "Worst-case error (m, Monte Carlo)"
        # Fallback: CRLB p99 + bias
        vals = []
        for p in per_point:
            if not p.crlb_solvable or len(p.errors_at_targets_m) < 2:
                vals.append(np.nan)
            else:
                vals.append(p.errors_at_targets_m[1])
        return np.array(vals), "viridis_r", "Worst-case error (m, CRLB p99)"
    raise ValueError(f"unknown metric: {metric}")


def _scatter_heatmap(
    site: SiteModel,
    result: OptimizationResult,
    mc: MCValidationResult | None,
    metric: str,
    title: str,
) -> bytes:
    fig, ax = plt.subplots(figsize=(9, 6))

    # Background tracking zones for context
    for z in site.tracking_zones:
        xs, ys = _polygon_xy(z.polygon)
        ax.fill(xs, ys, alpha=0.04, color="#2c7be5", linewidth=0)
        ax.plot(xs, ys, color="#2c7be5", linestyle="--", linewidth=1.0, alpha=0.5)

    per_point = result.evaluation.per_point if result.evaluation else []
    if per_point:
        xs = np.array([p.x for p in per_point])
        ys = np.array([p.y for p in per_point])
        vals, cmap, label = _heatmap_values(per_point, metric, mc)
        sc = ax.scatter(
            xs, ys, c=vals, cmap=cmap, s=22, edgecolor="none"
        )
        fig.colorbar(sc, ax=ax, shrink=0.85, label=label)

    # Anchors on top
    for i, c in enumerate(result.selected_candidates, 1):
        ax.scatter(
            c.x,
            c.y,
            marker="^",
            s=90,
            facecolors="#000",
            edgecolors="#fff",
            linewidths=1.2,
            zorder=5,
        )
        ax.annotate(
            f"A{i}",
            (c.x, c.y),
            textcoords="offset points",
            xytext=(6, 6),
            fontsize=8,
            fontweight="bold",
            color="#000",
            zorder=5,
        )

    ax.set_aspect("equal")
    ax.invert_yaxis()
    ax.set_xlabel("x (m)")
    ax.set_ylabel("y (m)")
    ax.set_title(title)
    return _save_to_png(fig)


def build_p90_heatmap_fig(
    site: SiteModel,
    result: OptimizationResult,
    mc: MCValidationResult | None = None,
) -> bytes:
    """Coverage heatmap colored by p90 CRLB error."""
    return _scatter_heatmap(
        site,
        result,
        mc,
        metric="p90",
        title="Coverage — p90 error (CRLB)",
    )


def build_worst_case_fig(
    site: SiteModel,
    result: OptimizationResult,
    mc: MCValidationResult | None = None,
) -> bytes:
    """Worst-case heatmap. Uses Monte Carlo observed worst if available,
    otherwise falls back to CRLB p99."""
    title = (
        "Worst-case error — Monte Carlo observed"
        if mc is not None
        else "Worst-case error — CRLB p99"
    )
    return _scatter_heatmap(site, result, mc, metric="worst", title=title)
