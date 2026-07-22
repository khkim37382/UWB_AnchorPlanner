\
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Tuple, Dict
import math
import numpy as np
from shapely.geometry import Point, Polygon, LineString
from shapely.prepared import prep


@dataclass
class AnchorCandidate:
    id: str
    x: float
    y: float
    wall_label: str = "boundary"


@dataclass
class AnchorResult:
    id: str
    x: float
    y: float
    nearest_reference: str
    offset_x: float
    offset_y: float
    coverage_points: int


def meters_from_feet(value: float) -> float:
    return value * 0.3048


def feet_from_meters(value: float) -> float:
    return value / 0.3048


def sample_points_in_polygon(poly: Polygon, spacing: float) -> List[Tuple[float, float]]:
    """Sample points inside polygon at given real-world spacing."""
    minx, miny, maxx, maxy = poly.bounds
    pts = []
    x_vals = np.arange(minx, maxx + spacing, spacing)
    y_vals = np.arange(miny, maxy + spacing, spacing)
    prepared = prep(poly)
    for x in x_vals:
        for y in y_vals:
            p = Point(float(x), float(y))
            if prepared.contains(p):
                pts.append((float(x), float(y)))
    return pts


def make_boundary_candidates(poly: Polygon, spacing: float, inward_offset: float = 0.0) -> List[AnchorCandidate]:
    """
    Generate candidate anchor points along the outer boundary of a polygon.

    For a factory, this represents wall-mounted anchors.
    """
    boundary = poly.exterior
    length = boundary.length
    candidates = []
    n = max(1, int(length // spacing))
    for i in range(n):
        d = i * spacing
        p = boundary.interpolate(d)
        candidates.append(AnchorCandidate(id=f"C{i+1}", x=float(p.x), y=float(p.y)))
    return candidates


def line_blocked_by_obstacles(a: Tuple[float, float], b: Tuple[float, float], obstacles: List[Polygon]) -> bool:
    line = LineString([a, b])
    for obs in obstacles:
        # If the line crosses/touches an obstacle interior, treat as blocked.
        if line.crosses(obs) or line.within(obs) or line.intersects(obs.buffer(1e-9)):
            return True
    return False


def gdop_2d(anchor_positions: List[Tuple[float, float]], tag: Tuple[float, float]) -> float:
    """
    Simple 2D geometry dilution of precision approximation.
    Lower is better. Infinite means bad/unsolvable geometry.
    """
    if len(anchor_positions) < 3:
        return float("inf")

    H = []
    tx, ty = tag
    for ax, ay in anchor_positions:
        dx = tx - ax
        dy = ty - ay
        r = math.hypot(dx, dy)
        if r < 1e-6:
            continue
        H.append([dx / r, dy / r])

    if len(H) < 3:
        return float("inf")

    H = np.array(H, dtype=float)
    try:
        Q = np.linalg.inv(H.T @ H)
        return float(math.sqrt(np.trace(Q)))
    except np.linalg.LinAlgError:
        return float("inf")


def visible_anchor_ids_for_point(
    point: Tuple[float, float],
    candidates: List[AnchorCandidate],
    obstacles: List[Polygon],
    max_range: float,
) -> List[str]:
    visible = []
    for c in candidates:
        dist = math.hypot(point[0] - c.x, point[1] - c.y)
        if dist <= max_range and not line_blocked_by_obstacles((c.x, c.y), point, obstacles):
            visible.append(c.id)
    return visible


def optimize_anchors_greedy(
    tracking_polygon: Polygon,
    obstacles: List[Polygon],
    candidate_spacing: float = 20.0,
    grid_spacing: float = 8.0,
    max_range: float = 150.0,
    required_visible_anchors: int = 4,
    gdop_threshold: float = 4.0,
    max_anchors: int = 40,
) -> Dict:
    """
    Greedy optimizer:
    - Samples tracking points.
    - Generates anchor candidates on polygon boundary.
    - Repeatedly picks the anchor that improves coverage the most.
    - Then computes final visibility and geometry stats.

    Units are arbitrary but must be consistent, e.g. feet.
    """

    sample_points = sample_points_in_polygon(tracking_polygon, grid_spacing)
    candidates = make_boundary_candidates(tracking_polygon, candidate_spacing)

    if not sample_points:
        return {
            "error": "No sample points inside tracking polygon. Check your scale/tracking area.",
            "sample_points": [],
            "candidates": candidates,
            "selected": [],
        }

    candidate_by_id = {c.id: c for c in candidates}

    # Precompute which sample points each candidate can see.
    coverage_by_candidate = {c.id: set() for c in candidates}
    visible_by_point_candidate = {idx: [] for idx in range(len(sample_points))}

    for idx, p in enumerate(sample_points):
        for c in candidates:
            dist = math.hypot(p[0] - c.x, p[1] - c.y)
            if dist <= max_range and not line_blocked_by_obstacles((c.x, c.y), p, obstacles):
                coverage_by_candidate[c.id].add(idx)
                visible_by_point_candidate[idx].append(c.id)

    selected_ids: List[str] = []
    selected_set = set()

    def current_point_score(idx: int, selected: List[str]) -> int:
        return sum(1 for cid in selected if idx in coverage_by_candidate[cid])

    for _ in range(max_anchors):
        # Determine undersatisfied points.
        point_scores = [current_point_score(i, selected_ids) for i in range(len(sample_points))]
        if all(s >= required_visible_anchors for s in point_scores):
            break

        best_id = None
        best_gain = -1

        for c in candidates:
            if c.id in selected_set:
                continue

            gain = 0
            for idx in coverage_by_candidate[c.id]:
                s = point_scores[idx]
                if s < required_visible_anchors:
                    # Strong reward for moving points toward the required count.
                    gain += required_visible_anchors - s

            if gain > best_gain:
                best_gain = gain
                best_id = c.id

        if best_id is None or best_gain <= 0:
            break

        selected_ids.append(best_id)
        selected_set.add(best_id)

    selected = [candidate_by_id[cid] for cid in selected_ids]

    # Final stats.
    final_visibility_counts = []
    final_gdops = []
    covered_points = 0
    gdop_good_points = 0

    for p in sample_points:
        visible_selected = [
            (c.x, c.y)
            for c in selected
            if math.hypot(p[0] - c.x, p[1] - c.y) <= max_range
            and not line_blocked_by_obstacles((c.x, c.y), p, obstacles)
        ]
        final_visibility_counts.append(len(visible_selected))
        if len(visible_selected) >= required_visible_anchors:
            covered_points += 1

        g = gdop_2d(visible_selected, p)
        final_gdops.append(g)
        if len(visible_selected) >= required_visible_anchors and g <= gdop_threshold:
            gdop_good_points += 1

    total = len(sample_points)
    coverage_pct = 100.0 * covered_points / total if total else 0.0
    gdop_good_pct = 100.0 * gdop_good_points / total if total else 0.0

    return {
        "sample_points": sample_points,
        "candidates": candidates,
        "selected": selected,
        "coverage_pct": coverage_pct,
        "gdop_good_pct": gdop_good_pct,
        "visibility_counts": final_visibility_counts,
        "gdops": final_gdops,
        "total_sample_points": total,
        "covered_points": covered_points,
        "gdop_good_points": gdop_good_points,
        "settings": {
            "candidate_spacing": candidate_spacing,
            "grid_spacing": grid_spacing,
            "max_range": max_range,
            "required_visible_anchors": required_visible_anchors,
            "gdop_threshold": gdop_threshold,
        },
    }


def anchor_measurements_from_reference(
    selected: List[AnchorCandidate],
    reference_origin: Tuple[float, float],
    x_axis_label: str = "east/right",
    y_axis_label: str = "south/down",
) -> List[Dict]:
    """
    Convert selected anchors into simple offset instructions from a reference point.
    For blueprints, the reference point can be the top-left corner or a user-selected corner.
    """
    ox, oy = reference_origin
    rows = []
    for i, a in enumerate(selected, start=1):
        rows.append(
            {
                "Anchor": f"A{i}",
                "X": round(a.x, 2),
                "Y": round(a.y, 2),
                f"Offset {x_axis_label} from reference": round(a.x - ox, 2),
                f"Offset {y_axis_label} from reference": round(a.y - oy, 2),
                "Mount height": "User-defined, e.g. 10 ft",
            }
        )
    return rows
