"""Fuse vision-LLM detections with classical-CV geometry.

The two sources have complementary failure modes:

  - The vision model knows WHAT things are (wall vs. dimension line,
    machine vs. room, the real footprint polygon) but places them with
    positional slop.
  - Hough detection knows exactly WHERE edges are (sub-pixel) but not
    what they are — it happily reports dimension lines, hatching, and
    text strokes as walls.

Fusion: each vision wall is snapped onto the collinear CV segment(s) it
overlaps, inheriting their pixel-precise line. Vision walls with no CV
support keep their own geometry (CV missed a faint wall). CV segments
with no vision support are returned separately as likely junk — shown
to the user but excluded by default. Obstacle edges snap to nearby CV
lines the same way.

Post-passes: near-axis walls snap to exact horizontal/vertical, endpoints
that nearly meet are welded into shared corners, walls that merely trace
an obstacle's outline are dropped (the obstacle already models that
attenuation), and a tracking zone that spans ~the whole sheet (the model
returned the border, not the floor) is rejected and rebuilt from the
detected walls' extent.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from anchorplan.cv.scale_estimate import ScaleEstimate, estimate_scale
from anchorplan.cv.vision_detect import (
    VisionDetection,
    VisionObstacle,
    VisionWall,
    _merge_dimension_pool,
    merge_obstacle_pool,
)
from anchorplan.cv.wall_detect import (
    ProposedWall,
    WallDetectParams,
    _angle_diff,
    _angle_of,
    _length,
    _merge_collinear,
    _perpendicular_distance,
    _projections_overlap,
)
from anchorplan.schema.site import Point2D

# Default material per detected object type — editable in the review UI
# and via the bulk-material panel afterwards.
TYPE_MATERIALS: dict[str, str] = {
    "machine": "metal",
    "rack": "metal",
    "column": "concrete",
    "room": "drywall",
    "obstacle": "metal",
}


@dataclass
class FusedWall:
    p1: Point2D
    p2: Point2D
    length_px: float
    confidence: float
    angle_deg: float
    source: str  # "both" | "vision" | "cv"


@dataclass
class FusionResult:
    walls: list[FusedWall] = field(default_factory=list)
    cv_only_walls: list[FusedWall] = field(default_factory=list)
    obstacles: list[VisionObstacle] = field(default_factory=list)
    tracking_zone: list[Point2D] | None = None
    scale_estimate: ScaleEstimate | None = None
    notes: str = ""


# ---------------------------------------------------------------- helpers


def _axis_snap(p1: Point2D, p2: Point2D, tol_deg: float = 3.0) -> tuple[Point2D, Point2D]:
    """Snap a near-horizontal/vertical segment exactly onto the axis."""
    angle = _angle_of(p1, p2)
    if _angle_diff(angle, 0.0) <= tol_deg:
        y = (p1.y + p2.y) / 2.0
        return Point2D(x=p1.x, y=y), Point2D(x=p2.x, y=y)
    if _angle_diff(angle, 90.0) <= tol_deg:
        x = (p1.x + p2.x) / 2.0
        return Point2D(x=x, y=p1.y), Point2D(x=x, y=p2.y)
    return p1, p2


def _project_extent(
    origin: Point2D, ux: float, uy: float, pts: list[Point2D]
) -> tuple[float, float]:
    ts = [(p.x - origin.x) * ux + (p.y - origin.y) * uy for p in pts]
    return min(ts), max(ts)


def _matches(vw: ProposedWall, cw: ProposedWall, angle_tol: float, perp_tol: float) -> bool:
    """Does CV segment `cw` lie along vision wall `vw`?"""
    if _angle_diff(vw.angle_deg, cw.angle_deg) > angle_tol:
        return False
    if (
        _perpendicular_distance(cw.p1, vw.p1, vw.p2) > perp_tol
        or _perpendicular_distance(cw.p2, vw.p1, vw.p2) > perp_tol
    ):
        return False
    return _projections_overlap(vw, cw, margin=perp_tol)


def _snap_to_cv(vw: ProposedWall, matches: list[ProposedWall]) -> tuple[Point2D, Point2D]:
    """Rebuild the vision wall's geometry from its supporting CV segments.

    The line direction/offset comes from the longest CV match (pixel-
    precise); the extent is the union of all matches' projections,
    clipped to not exceed the vision wall's own extent by more than a
    snap margin (CV segments can run past a junction).
    """
    best = max(matches, key=lambda c: c.length_px)
    dx, dy = best.p2.x - best.p1.x, best.p2.y - best.p1.y
    norm = math.hypot(dx, dy)
    ux, uy = dx / norm, dy / norm
    origin = best.p1

    lo, hi = _project_extent(origin, ux, uy, [p for m in matches for p in (m.p1, m.p2)])
    v_lo, v_hi = _project_extent(origin, ux, uy, [vw.p1, vw.p2])
    margin = 25.0  # px — how far past the vision extent CV evidence may extend it
    lo = max(lo, v_lo - margin)
    hi = min(hi, v_hi + margin)
    if hi - lo < 2.0:
        lo, hi = v_lo, v_hi  # degenerate clip — fall back to vision extent

    return (
        Point2D(x=origin.x + ux * lo, y=origin.y + uy * lo),
        Point2D(x=origin.x + ux * hi, y=origin.y + uy * hi),
    )


def snap_junctions(walls: list[FusedWall], tol_px: float) -> list[FusedWall]:
    """Weld endpoints that nearly meet into shared corners (greedy
    clustering, cluster centroid wins). Clean junctions matter because
    the physics layer ray-casts against these segments."""
    endpoints: list[tuple[int, int, Point2D]] = []  # (wall_idx, end_idx, point)
    for i, w in enumerate(walls):
        endpoints.append((i, 0, w.p1))
        endpoints.append((i, 1, w.p2))

    assigned: dict[tuple[int, int], Point2D] = {}
    used = [False] * len(endpoints)
    for i, (_, _, p) in enumerate(endpoints):
        if used[i]:
            continue
        cluster = [i]
        for j in range(i + 1, len(endpoints)):
            if used[j]:
                continue
            q = endpoints[j][2]
            if math.hypot(p.x - q.x, p.y - q.y) <= tol_px:
                cluster.append(j)
        if len(cluster) > 1:
            cx = sum(endpoints[k][2].x for k in cluster) / len(cluster)
            cy = sum(endpoints[k][2].y for k in cluster) / len(cluster)
            centroid = Point2D(x=cx, y=cy)
            for k in cluster:
                assigned[(endpoints[k][0], endpoints[k][1])] = centroid
                used[k] = True
        used[i] = True

    out: list[FusedWall] = []
    for i, w in enumerate(walls):
        p1 = assigned.get((i, 0), w.p1)
        p2 = assigned.get((i, 1), w.p2)
        out.append(
            FusedWall(
                p1=p1,
                p2=p2,
                length_px=_length(p1, p2),
                confidence=w.confidence,
                angle_deg=_angle_of(p1, p2),
                source=w.source,
            )
        )
    return out


def _rectify_obstacle(obs: VisionObstacle, tol_deg: float = 6.0) -> VisionObstacle:
    """If a 4-corner obstacle is nearly axis-aligned, snap it to its
    bounding box — vision corner slop otherwise leaves it slightly
    rhomboid, which reads as sloppy in the editor."""
    if len(obs.polygon) != 4:
        return obs
    for i in range(4):
        a, b = obs.polygon[i], obs.polygon[(i + 1) % 4]
        angle = _angle_of(a, b)
        if _angle_diff(angle, 0.0) > tol_deg and _angle_diff(angle, 90.0) > tol_deg:
            return obs
    xs = [p.x for p in obs.polygon]
    ys = [p.y for p in obs.polygon]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    obs.polygon = [
        Point2D(x=x0, y=y0),
        Point2D(x=x1, y=y0),
        Point2D(x=x1, y=y1),
        Point2D(x=x0, y=y1),
    ]
    return obs


def _snap_obstacle_edges(
    obs: VisionObstacle, cv_walls: list[ProposedWall], tol: float
) -> VisionObstacle:
    """Snap an axis-aligned rectangular obstacle's edges onto nearby CV
    lines — the drawn outline is where the CV line is, not where the
    vision model guessed. Non-rectangular obstacles pass through."""
    if len(obs.polygon) != 4:
        return obs
    xs = sorted({round(p.x, 3) for p in obs.polygon})
    ys = sorted({round(p.y, 3) for p in obs.polygon})
    if len(xs) != 2 or len(ys) != 2:
        return obs  # not an axis-aligned rect (rectify runs first)
    x0, x1 = xs
    y0, y1 = ys

    def best_line(target: float, vertical: bool, span_lo: float, span_hi: float) -> float:
        best, best_d = target, tol + 1
        for w in cv_walls:
            if vertical:
                if _angle_diff(w.angle_deg, 90.0) > 4.0:
                    continue
                coord = (w.p1.x + w.p2.x) / 2.0
                w_lo, w_hi = sorted((w.p1.y, w.p2.y))
            else:
                if _angle_diff(w.angle_deg, 0.0) > 4.0:
                    continue
                coord = (w.p1.y + w.p2.y) / 2.0
                w_lo, w_hi = sorted((w.p1.x, w.p2.x))
            if w_hi < span_lo or w_lo > span_hi:  # no overlap with the edge
                continue
            d = abs(coord - target)
            if d <= tol and d < best_d:
                best, best_d = coord, d
        return best

    nx0 = best_line(x0, True, y0, y1)
    nx1 = best_line(x1, True, y0, y1)
    ny0 = best_line(y0, False, x0, x1)
    ny1 = best_line(y1, False, x0, x1)
    if nx1 - nx0 < 4 or ny1 - ny0 < 4:
        return obs  # snapping collapsed the rect — keep the original
    obs.polygon = [
        Point2D(x=nx0, y=ny0),
        Point2D(x=nx1, y=ny0),
        Point2D(x=nx1, y=ny1),
        Point2D(x=nx0, y=ny1),
    ]
    return obs


def _wall_on_obstacle_edge(
    w: FusedWall, obstacles: list[VisionObstacle], pad: float
) -> bool:
    """True if the wall lies ALONG an obstacle's outline — those walls
    duplicate the obstacle's own attenuation (NLOS double-count). Walls
    merely crossing an obstacle's interior (e.g. a partition through a
    big room polygon) are NOT dropped — that was a real bug: bbox
    containment deleted legitimate interior walls inside large rooms."""
    w_len = max(1e-9, w.length_px)
    for o in obstacles:
        n = len(o.polygon)
        for i in range(n):
            a, b = o.polygon[i], o.polygon[(i + 1) % n]
            edge_angle = _angle_of(a, b)
            if _angle_diff(w.angle_deg, edge_angle) > 8.0:
                continue
            if (
                _perpendicular_distance(w.p1, a, b) > pad
                or _perpendicular_distance(w.p2, a, b) > pad
            ):
                continue
            # Longitudinal overlap: ≥60% of the wall must lie along the edge.
            dx, dy = b.x - a.x, b.y - a.y
            norm = math.hypot(dx, dy)
            if norm < 1e-9:
                continue
            ux, uy = dx / norm, dy / norm
            t1 = (w.p1.x - a.x) * ux + (w.p1.y - a.y) * uy
            t2 = (w.p2.x - a.x) * ux + (w.p2.y - a.y) * uy
            lo, hi = sorted((t1, t2))
            overlap = min(hi, norm + pad) - max(lo, -pad)
            if overlap >= 0.6 * w_len:
                return True
    return False


def _polygon_area(poly: list[Point2D]) -> float:
    """Shoelace, absolute."""
    n = len(poly)
    s = 0.0
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        s += a.x * b.y - b.x * a.y
    return abs(s) / 2.0


def _zone_from_walls(
    walls: list[FusedWall], image_max_dim: int
) -> list[Point2D] | None:
    """Fallback tracking zone: the detected walls' bounding box, inset.
    Used when the model returned no zone or a sheet-sized one."""
    if len(walls) < 4:
        return None
    # Long walls only — short fragments shouldn't stretch the floor area.
    longest = sorted(walls, key=lambda w: w.length_px, reverse=True)
    longest = longest[: max(4, len(longest) // 3)]
    xs = [p.x for w in longest for p in (w.p1, w.p2)]
    ys = [p.y for w in longest for p in (w.p1, w.p2)]
    inset = max(8.0, 0.01 * image_max_dim)
    x0, x1 = min(xs) + inset, max(xs) - inset
    y0, y1 = min(ys) + inset, max(ys) - inset
    if x1 - x0 < 20 or y1 - y0 < 20:
        return None
    return [
        Point2D(x=x0, y=y0),
        Point2D(x=x1, y=y0),
        Point2D(x=x1, y=y1),
        Point2D(x=x0, y=y1),
    ]


def offset_fusion(result: FusionResult, dx: float, dy: float) -> FusionResult:
    """Translate every coordinate — used to map a detection that ran on a
    cropped plan region back into full-sheet coordinates."""
    if not dx and not dy:
        return result

    def mv(p: Point2D) -> Point2D:
        return Point2D(x=p.x + dx, y=p.y + dy)

    for w in result.walls + result.cv_only_walls:
        w.p1, w.p2 = mv(w.p1), mv(w.p2)
    for o in result.obstacles:
        o.polygon = [mv(p) for p in o.polygon]
    if result.tracking_zone:
        result.tracking_zone = [mv(p) for p in result.tracking_zone]
    if result.scale_estimate:
        for c in result.scale_estimate.candidates:
            if c.p1 is not None:
                c.p1, c.p2 = mv(c.p1), mv(c.p2)
    return result


# ---------------------------------------------------------------- consensus


def _as_proposed(w: VisionWall) -> ProposedWall:
    return ProposedWall(
        p1=w.p1, p2=w.p2, length_px=_length(w.p1, w.p2),
        confidence=w.confidence, angle_deg=_angle_of(w.p1, w.p2),
    )


def _union_along(a: VisionWall, b: VisionWall) -> tuple[Point2D, Point2D]:
    """Span of two agreeing walls along the higher-confidence one's line."""
    base = a if a.confidence >= b.confidence else b
    dx, dy = base.p2.x - base.p1.x, base.p2.y - base.p1.y
    norm = math.hypot(dx, dy)
    if norm < 1e-9:
        return base.p1, base.p2
    ux, uy = dx / norm, dy / norm
    lo, hi = _project_extent(base.p1, ux, uy, [a.p1, a.p2, b.p1, b.p2])
    return (
        Point2D(x=base.p1.x + ux * lo, y=base.p1.y + uy * lo),
        Point2D(x=base.p1.x + ux * hi, y=base.p1.y + uy * hi),
    )


def merge_visions(
    dets: list[VisionDetection], image_w: int, image_h: int
) -> VisionDetection:
    """Consensus-merge detections from independent models (e.g. GPT-4o
    AND Grok on the same blueprint).

    Two independent models agreeing is strong evidence: agreeing walls
    merge to their union span with boosted confidence; walls only one
    model saw survive mildly demoted (models miss things — union beats
    intersection for recall). Obstacles pool through the label/type-
    aware dedup, which boosts cross-model duplicates. The tracking zone
    comes from whichever model produced a plausible (non-sheet-sized)
    floor polygon, largest first.
    """
    dets = [d for d in dets if d is not None]
    if not dets:
        return VisionDetection()
    if len(dets) == 1:
        return dets[0]

    perp_tol = max(15.0, 0.015 * max(image_w, image_h))
    merged_walls: list[VisionWall] = [
        VisionWall(p1=w.p1, p2=w.p2, confidence=w.confidence)
        for w in dets[0].walls
    ]
    for other in dets[1:]:
        for w2 in other.walls:
            pw2 = _as_proposed(w2)
            match = next(
                (
                    mw
                    for mw in merged_walls
                    if _matches(_as_proposed(mw), pw2, 6.0, perp_tol)
                ),
                None,
            )
            if match is not None:
                p1, p2 = _union_along(match, w2)
                match.p1, match.p2 = p1, p2
                match.confidence = min(
                    1.0, max(match.confidence, w2.confidence) + 0.15
                )
            else:
                merged_walls.append(
                    VisionWall(p1=w2.p1, p2=w2.p2, confidence=w2.confidence * 0.9)
                )

    obstacle_pool: list[VisionObstacle] = []
    for i, d in enumerate(dets):
        for o in d.obstacles:
            o.origin = o.origin or f"model{i}"
            obstacle_pool.append(o)

    # Zone: plausible candidates only (a floor is a substantial fraction
    # of the frame but never ~all of it); biggest plausible wins.
    frame = float(image_w * image_h)
    zone = None
    best_area = 0.0
    for d in dets:
        if not d.tracking_zone:
            continue
        a = _polygon_area(d.tracking_zone)
        if 0.10 * frame <= a <= 0.85 * frame and a > best_area:
            zone, best_area = d.tracking_zone, a

    return VisionDetection(
        walls=merged_walls,
        obstacles=merge_obstacle_pool(obstacle_pool),
        tracking_zone=zone,
        dimensions=_merge_dimension_pool(
            [dim for d in dets for dim in d.dimensions]
        ),
        notes=" | ".join(filter(None, (d.notes for d in dets)))[:500],
        raw_response=dets[0].raw_response,
        n_calls=sum(d.n_calls for d in dets),
    )


# ---------------------------------------------------------------- main


def fuse(
    vision: VisionDetection,
    cv_walls: list[ProposedWall],
    image_w: int,
    image_h: int,
    *,
    angle_tol_deg: float = 6.0,
) -> FusionResult:
    """Combine a VisionDetection with Hough CV walls into one reviewed-
    quality detection set, all in source-image pixel coordinates.

    `image_w`/`image_h` are the dimensions of the frame the detections
    live in (the cropped plan region when crop-first ran).
    """
    image_max_dim = max(image_w, image_h)
    # Positional slop scales with image size: ~1.2% of the long side.
    perp_tol = max(12.0, 0.012 * image_max_dim)

    obstacles = [
        _snap_obstacle_edges(_rectify_obstacle(o), cv_walls, perp_tol)
        for o in vision.obstacles
    ]

    fused: list[FusedWall] = []
    cv_matched = [False] * len(cv_walls)
    for vw_raw in vision.walls:
        vw = ProposedWall(
            p1=vw_raw.p1,
            p2=vw_raw.p2,
            length_px=_length(vw_raw.p1, vw_raw.p2),
            confidence=vw_raw.confidence,
            angle_deg=_angle_of(vw_raw.p1, vw_raw.p2),
        )
        matches = []
        for i, cw in enumerate(cv_walls):
            if _matches(vw, cw, angle_tol_deg, perp_tol):
                matches.append(cw)
                cv_matched[i] = True
        if matches:
            p1, p2 = _snap_to_cv(vw, matches)
            p1, p2 = _axis_snap(p1, p2)
            fused.append(
                FusedWall(
                    p1=p1,
                    p2=p2,
                    length_px=_length(p1, p2),
                    confidence=min(1.0, max(vw.confidence, 0.9) + 0.05),
                    angle_deg=_angle_of(p1, p2),
                    source="both",
                )
            )
        else:
            p1, p2 = _axis_snap(vw_raw.p1, vw_raw.p2)
            fused.append(
                FusedWall(
                    p1=p1,
                    p2=p2,
                    length_px=_length(p1, p2),
                    confidence=vw_raw.confidence * 0.85,
                    angle_deg=_angle_of(p1, p2),
                    source="vision",
                )
            )

    # The vision model sometimes reports one physical wall as two
    # overlapping segments (and tiled detection guarantees seam splits);
    # reuse the CV merge pass to collapse them.
    merge_params = WallDetectParams(
        merge_distance_px=perp_tol / 2.0,
        merge_angle_tol_deg=3.0,
        merge_perpendicular_px=perp_tol / 2.0,
        min_length_px=0.0,
    )
    # Merge within each source group separately so the tag survives —
    # duplicates of the same physical wall land in the same group anyway
    # (both snapped to the same CV line, or both vision-only).
    remerged: list[FusedWall] = []
    for source in ("both", "vision"):
        group = [w for w in fused if w.source == source]
        as_proposed = [
            ProposedWall(
                p1=w.p1, p2=w.p2, length_px=w.length_px,
                confidence=w.confidence, angle_deg=w.angle_deg,
            )
            for w in group
        ]
        for m in _merge_collinear(as_proposed, merge_params):
            remerged.append(
                FusedWall(
                    p1=m.p1, p2=m.p2, length_px=m.length_px,
                    confidence=m.confidence, angle_deg=m.angle_deg,
                    source=source,
                )
            )
    fused = remerged

    # Drop wall segments that trace an obstacle's outline (edge-only —
    # interior walls crossing a big room polygon stay).
    fused = [
        w for w in fused if not _wall_on_obstacle_edge(w, obstacles, pad=perp_tol)
    ]

    fused = snap_junctions(fused, tol_px=perp_tol)

    # CV segments no vision wall claimed: likely dimension lines / text /
    # hatching. Excluded by default, surfaced for opt-in review.
    cv_only = []
    for i, cw in enumerate(cv_walls):
        if cv_matched[i]:
            continue
        candidate = FusedWall(
            p1=cw.p1, p2=cw.p2, length_px=cw.length_px,
            confidence=cw.confidence * 0.4, angle_deg=cw.angle_deg,
            source="cv",
        )
        if not _wall_on_obstacle_edge(candidate, obstacles, pad=perp_tol):
            cv_only.append(candidate)

    # Tracking zone sanity: a zone covering ~the whole frame is the sheet
    # border, not the floor. Reject it and rebuild from the walls.
    zone = vision.tracking_zone
    notes = vision.notes
    if zone is not None:
        if _polygon_area(zone) > 0.85 * image_w * image_h:
            zone = None
            notes = (
                "Model's tracking zone spanned the whole frame — rejected; "
                "using the detected walls' extent instead. " + notes
            )[:500]
    if zone is None:
        zone = _zone_from_walls(fused, image_max_dim)

    return FusionResult(
        walls=fused,
        cv_only_walls=cv_only,
        obstacles=obstacles,
        tracking_zone=zone,
        scale_estimate=estimate_scale(vision.dimensions),
        notes=notes,
    )
