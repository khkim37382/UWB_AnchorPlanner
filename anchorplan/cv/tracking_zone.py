"""Infer a starting tracking zone from a wall set.

Heuristic: walk the longest axis-aligned walls (perimeter) and return
the bounding rectangle they enclose. The user refines this in the
editor — the auto-inference just saves a manual click around the
floor.

For non-rectangular floor plans, the bounding box overshoots — the
user is expected to edit the polygon vertices afterwards. v1.5 could
do concave-hull or arrangement-based polygon recovery.
"""
from __future__ import annotations

from anchorplan.cv.wall_detect import ProposedWall, _angle_diff
from anchorplan.schema import Point2D


def infer_tracking_zone(
    walls: list[ProposedWall],
    *,
    inset_px: float = 12.0,
    angle_tol_deg: float = 4.0,
) -> list[Point2D] | None:
    """Return a 4-point polygon for the tracking zone, or None if the
    wall set doesn't have a clear perimeter.

    Strategy: gather all axis-aligned walls, take the longest 4 (sorted
    by length), use their bounding box. Inset by `inset_px` so the
    tracking polygon sits just inside the perimeter walls rather than
    on top of them — that keeps grid sampling out of the walls.
    """
    axis_aligned = []
    for w in walls:
        if (
            _angle_diff(w.angle_deg, 0.0) <= angle_tol_deg
            or _angle_diff(w.angle_deg, 90.0) <= angle_tol_deg
        ):
            axis_aligned.append(w)
    if len(axis_aligned) < 4:
        return None

    # Take the longest walls — these are most likely to be the perimeter.
    longest = sorted(axis_aligned, key=lambda w: w.length_px, reverse=True)[:8]

    xs = [p.x for w in longest for p in (w.p1, w.p2)]
    ys = [p.y for w in longest for p in (w.p1, w.p2)]
    if not xs or not ys:
        return None
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)

    # Inset
    min_x += inset_px
    min_y += inset_px
    max_x -= inset_px
    max_y -= inset_px
    if max_x - min_x < 10 or max_y - min_y < 10:
        return None

    return [
        Point2D(x=min_x, y=min_y),
        Point2D(x=max_x, y=min_y),
        Point2D(x=max_x, y=max_y),
        Point2D(x=min_x, y=max_y),
    ]
