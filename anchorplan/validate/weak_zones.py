"""Weak-zone clustering.

Groups contiguous failing grid points into named zones the PDF report can
show with one bullet each: area, centroid, dominant failure reason, severity,
and a one-line suggested fix.

Implementation: shapely buffer-union. Each failing grid point becomes a
square buffer of half-spacing radius; we union them, then iterate the
resulting MultiPolygon. That cleanly merges adjacent and diagonally-adjacent
points without requiring an explicit graph search.
"""
from __future__ import annotations

from collections import Counter
from typing import Iterable

from shapely.geometry import MultiPolygon
from shapely.geometry import Point as ShapelyPoint
from shapely.geometry import Polygon as ShapelyPolygon
from shapely.ops import unary_union

from anchorplan.optimize.evaluation import PerPointResult
from anchorplan.schema.site import Point2D, WeakZone

# ---------------------------------------------------------------- severity


def _severity_from_error(worst_error_m: float | None) -> str:
    """Bucket by worst observed/predicted error."""
    if worst_error_m is None:
        return "high"
    if worst_error_m > 2.0:
        return "high"
    if worst_error_m > 1.0:
        return "medium"
    return "low"


def _suggested_fix(dominant_reason: str) -> str:
    return {
        "outage": "Add a wall or ceiling anchor with a clear line-of-sight to this zone.",
        "visibility": "Increase anchor density along the nearest wall — LOS coverage is too thin.",
        "crlb_unsolvable": "Add an anchor at a bearing the zone cannot currently see.",
        "gdop": "Spread anchors more evenly around this zone; current geometry is collinear or clustered.",
        "angular_spread": "Add an anchor on the opposite side of the zone to widen bearing coverage.",
    }.get(dominant_reason, "Add or relocate an anchor near this zone to improve coverage.")


# ---------------------------------------------------------------- clustering


def _polygon_to_point2d(poly: ShapelyPolygon) -> list[Point2D]:
    return [Point2D(x=float(x), y=float(y)) for x, y in poly.exterior.coords]


def cluster_weak_zones(
    per_point: Iterable[PerPointResult],
    grid_spacing_m: float,
    mc_worst_errors: dict[int, float] | None = None,
) -> list[WeakZone]:
    """Cluster failing grid points into contiguous WeakZone polygons.

    Parameters
    ----------
    per_point
        Iterable of PerPointResult from evaluate_layout(). Only entries with
        `overall_pass = False` are included.
    grid_spacing_m
        Grid step size (same as Settings.grid_spacing_m). Buffer radius is
        `grid_spacing_m * 0.55` — slightly more than half so 8-neighbours
        merge but isolated points stay separate.
    mc_worst_errors
        Optional map of point_id → observed worst-case error (m), from MC
        validation. Used to set severity. Without it, severity falls back
        to "high" for outage and "medium" otherwise.
    """
    failing = [p for p in per_point if not p.overall_pass]
    if not failing:
        return []

    buffer_radius = grid_spacing_m * 0.55
    failing_geoms = [ShapelyPoint(p.x, p.y).buffer(buffer_radius) for p in failing]
    merged = unary_union(failing_geoms)

    if isinstance(merged, ShapelyPolygon):
        polys = [merged]
    elif isinstance(merged, MultiPolygon):
        polys = list(merged.geoms)
    else:
        polys = []

    zones: list[WeakZone] = []
    for i, poly in enumerate(polys, start=1):
        members = [p for p in failing if poly.contains(ShapelyPoint(p.x, p.y))]
        if not members:
            continue

        reasons = [r for p in members for r in p.failure_reasons] or ["unknown"]
        dominant = Counter(reasons).most_common(1)[0][0]

        if mc_worst_errors:
            errs = [
                mc_worst_errors.get(p.point_id, float("inf"))
                for p in members
                if mc_worst_errors.get(p.point_id) is not None
            ]
            worst_obs = max(errs) if errs else None
        else:
            worst_obs = None
        severity = (
            "high"
            if dominant in ("outage", "visibility")
            else _severity_from_error(worst_obs)
        )

        centroid = poly.centroid
        worst_p_target = None
        worst_p_err = None
        target_failures = [r for r in reasons if r.startswith("target_p")]
        if target_failures:
            # report the *highest* percentile that failed (= the strictest)
            percentiles = [
                int(r.split("target_p", 1)[1])
                for r in target_failures
                if r[len("target_p") :].isdigit()
            ]
            if percentiles:
                worst_p_target = float(max(percentiles))
                # Map to a member's error at that target
                worst_p_err = max(
                    (
                        p.errors_at_targets_m[k]
                        for p in members
                        for k, ok in enumerate(p.per_target_pass)
                        if not ok and p.errors_at_targets_m[k] != float("inf")
                    ),
                    default=None,
                )

        zones.append(
            WeakZone(
                id=f"zone_{i}",
                polygon=_polygon_to_point2d(poly),
                area_m2=float(poly.area),
                centroid=Point2D(x=float(centroid.x), y=float(centroid.y)),
                severity=severity,  # type: ignore[arg-type]
                dominant_fail_reason=dominant,
                failing_point_count=len(members),
                worst_p_percentile=worst_p_target,
                worst_p_error_m=worst_p_err,
                suggested_fix=_suggested_fix(dominant),
            )
        )

    return zones
