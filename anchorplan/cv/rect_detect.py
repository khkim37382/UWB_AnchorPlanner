"""Find rectangular obstacles in a set of detected wall segments.

Walls in a CAD-exported blueprint that form a closed quadrilateral
(machine, rack, room outline, …) are better represented as a single
Obstacle than as 4 individual walls. Doing so:

  - Halves the user's edit burden (1 object instead of 4)
  - Prevents NLOS double-counting in the physics layer when a ray
    crosses the same physical wall twice (once via the wall, once
    via the obstacle's edge)

Algorithm:
  1. Filter to walls that are within angle tolerance of axis-aligned.
  2. For each pair of horizontal walls (h1, h2) and pair of vertical
     walls (v1, v2), check if their endpoints form a tight rectangle:
     the 4 corners are within `corner_tolerance` pixels of each
     other's endpoints.
  3. Each matched quartet becomes a Rectangle; constituent walls are
     marked as consumed and excluded from later checks (a wall can
     only belong to one rectangle).

The "axis-aligned only" restriction is intentional for v1 — real CAD
exports almost always have axis-aligned walls, and supporting rotated
rectangles adds complexity. Rotated obstacles can still be drawn
manually.
"""
from __future__ import annotations

from dataclasses import dataclass

from anchorplan.cv.wall_detect import ProposedWall, _angle_diff
from anchorplan.schema import Point2D


@dataclass
class ProposedRectangle:
    """A 4-wall closed quadrilateral identified in the wall set."""

    # Corner points in TL, TR, BR, BL order (image-pixel coords).
    corners: list[Point2D]
    # Indices into the input walls list that form this rectangle.
    wall_indices: list[int]
    # (min_x, min_y, max_x, max_y) — convenience accessor for OCR cropping.
    bbox: tuple[float, float, float, float]

    @property
    def width_px(self) -> float:
        return self.bbox[2] - self.bbox[0]

    @property
    def height_px(self) -> float:
        return self.bbox[3] - self.bbox[1]

    @property
    def area_px(self) -> float:
        return self.width_px * self.height_px


def rect_contains(outer: ProposedRectangle, inner: ProposedRectangle,
                  margin_px: float = 2.0, max_dim_frac: float = 0.9) -> bool:
    """True if `outer`'s bbox encloses `inner`'s (with slack) and `inner`
    is genuinely smaller in BOTH dimensions — used to spot a subdivided
    cluster / a room that holds a machine, so the container isn't itself
    promoted to an obstacle.

    The both-dimensions shrink test (`max_dim_frac`) is what stops a
    long thin racking lane from "containing" a shorter partial detection
    of the SAME lane (same width) and being mistaken for a room.
    """
    ox0, oy0, ox1, oy1 = outer.bbox
    ix0, iy0, ix1, iy1 = inner.bbox
    return (
        outer is not inner
        and ox0 <= ix0 + margin_px
        and oy0 <= iy0 + margin_px
        and ox1 >= ix1 - margin_px
        and oy1 >= iy1 - margin_px
        and inner.width_px <= max_dim_frac * outer.width_px
        and inner.height_px <= max_dim_frac * outer.height_px
    )


def detect_rectangles_image(
    image_bytes: bytes,
    *,
    min_area_frac: float = 0.0004,
    max_area_ratio: float = 0.7,
    min_fill: float = 0.8,
    min_thickness_frac: float = 0.007,
) -> list[ProposedRectangle]:
    """Detect axis-aligned rectangular boxes directly from the drawing.

    The robust complement to `find_rectangles`, which can only close a
    rectangle when four *vectorized* wall segments happen to span its
    full edges — something a fragmented detector (the U-Net mask, a
    noisy scan) rarely produces, so it silently returns zero and the
    whole obstacle-vs-room classifier never runs. This works on the
    pixels instead: closed SOLID-line boxes (machines, racks, rooms) are
    contours, found regardless of how the walls vectorized.

    Returns deduped `ProposedRectangle`s (TL,TR,BR,BL corners; bbox).
    `wall_indices` is left empty — the caller associates boundary walls
    geometrically. Dashed boxes don't form a closed contour, so they
    drop out naturally (matching the solid-line annotation rule).

    Rectangularity is judged by how completely a contour fills its
    axis-aligned bounding box (`min_fill`), NOT by a 4-vertex
    approxPolyDP test: a long thin box (a pallet-racking lane) collapses
    to a 2-point polygon under any perimeter-relative epsilon and would
    be missed. `min_thickness_frac` keeps lone wall strokes — also thin
    high-fill rectangles — out, so only boxes with real width survive.
    """
    import cv2
    import numpy as np

    from anchorplan.cv.autocrop import _binarize_lines

    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    gray = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    if gray is None:
        return []
    h, w = gray.shape
    img_area = float(h * w)
    min_thickness = min_thickness_frac * max(h, w)
    binary = _binarize_lines(gray)
    contours, _ = cv2.findContours(
        binary, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE
    )

    cands: list[tuple[float, float, float, float]] = []  # (x, y, w, h)
    for c in contours:
        rx, ry, rw, rh = cv2.boundingRect(c)
        if rw <= 0 or rh <= 0:
            continue
        bbox_area = rw * rh
        if bbox_area < min_area_frac * img_area:
            continue
        if bbox_area > max_area_ratio * img_area:  # skip the sheet perimeter
            continue
        if min(rw, rh) < min_thickness:  # a lone wall stroke, not a box
            continue
        # Rectangularity: the contour hugs its bounding box. An L-shape,
        # a door arc, or the gap-spanning outer contour of two parallel
        # lines all fall well below this; a real box (incl. a thin lane)
        # sits ~0.95+.
        if cv2.contourArea(c) < min_fill * bbox_area:
            continue
        cands.append((float(rx), float(ry), float(rw), float(rh)))

    # Dedupe overlapping detections of the same box — the outer/inner
    # contour of a stroke, or partial re-detections of one long lane —
    # via IoU suppression (largest kept first). Union-based on purpose:
    # it collapses near-equal overlaps but leaves a small box sitting
    # INSIDE a larger one alone (a machine within a room must survive).
    def _iou(a, b):
        ax, ay, aw, ah = a
        bx, by, bw, bh = b
        ix0, iy0 = max(ax, bx), max(ay, by)
        ix1, iy1 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
        inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
        if inter <= 0:
            return 0.0
        return inter / (aw * ah + bw * bh - inter)

    cands.sort(key=lambda r: -r[2] * r[3])
    kept: list[tuple[float, float, float, float]] = []
    for cand in cands:
        if any(_iou(cand, k) > 0.5 for k in kept):
            continue
        kept.append(cand)

    rects: list[ProposedRectangle] = []
    for x, y, ww, hh in kept:
        rects.append(
            ProposedRectangle(
                corners=[
                    Point2D(x=x, y=y),
                    Point2D(x=x + ww, y=y),
                    Point2D(x=x + ww, y=y + hh),
                    Point2D(x=x, y=y + hh),
                ],
                wall_indices=[],
                bbox=(x, y, x + ww, y + hh),
            )
        )
    return rects


def _is_axis_aligned(w: ProposedWall, angle_tol: float) -> tuple[bool, str | None]:
    """Return (is_axis_aligned, "h"|"v"|None). Treat near-0° and near-180°
    as horizontal; near-90° as vertical."""
    if _angle_diff(w.angle_deg, 0.0) <= angle_tol:
        return True, "h"
    if _angle_diff(w.angle_deg, 90.0) <= angle_tol:
        return True, "v"
    return False, None


def _wall_extent_h(w: ProposedWall) -> tuple[float, float, float]:
    """For a horizontal wall: (x_min, x_max, y)."""
    return (min(w.p1.x, w.p2.x), max(w.p1.x, w.p2.x), (w.p1.y + w.p2.y) / 2.0)


def _wall_extent_v(w: ProposedWall) -> tuple[float, float, float]:
    """For a vertical wall: (y_min, y_max, x)."""
    return (min(w.p1.y, w.p2.y), max(w.p1.y, w.p2.y), (w.p1.x + w.p2.x) / 2.0)


def find_rectangles(
    walls: list[ProposedWall],
    *,
    angle_tol_deg: float = 4.0,
    corner_tolerance_px: float = 12.0,
    min_area_px: float = 1000.0,
    max_area_ratio: float = 0.7,
) -> list[ProposedRectangle]:
    """Detect axis-aligned rectangular obstacles in `walls`.

    Parameters
    ----------
    angle_tol_deg
        How far from 0°/90° a wall can be and still be considered axis-aligned.
    corner_tolerance_px
        Maximum gap between two walls' endpoints to count them as forming a corner.
    min_area_px
        Skip rectangles smaller than this (filters spurious matches).
    max_area_ratio
        If `walls` contains a clear bounding box (the perimeter), skip
        rectangles whose area is > `max_area_ratio` × the bounding-box
        area. The perimeter itself is therefore NOT promoted to an
        obstacle.
    """
    # Tag walls by orientation
    horizontals: list[tuple[int, float, float, float]] = []  # (idx, x_min, x_max, y)
    verticals: list[tuple[int, float, float, float]] = []  # (idx, y_min, y_max, x)
    for i, w in enumerate(walls):
        ok, kind = _is_axis_aligned(w, angle_tol_deg)
        if not ok:
            continue
        if kind == "h":
            x_min, x_max, y = _wall_extent_h(w)
            horizontals.append((i, x_min, x_max, y))
        else:
            y_min, y_max, x = _wall_extent_v(w)
            verticals.append((i, y_min, y_max, x))

    if len(horizontals) < 2 or len(verticals) < 2:
        return []

    # Estimate perimeter area for the max-area filter.
    if horizontals and verticals:
        bbox_min_x = min(v[3] for v in verticals)
        bbox_max_x = max(v[3] for v in verticals)
        bbox_min_y = min(h[3] for h in horizontals)
        bbox_max_y = max(h[3] for h in horizontals)
        perimeter_area = max(
            1.0, (bbox_max_x - bbox_min_x) * (bbox_max_y - bbox_min_y)
        )
    else:
        perimeter_area = float("inf")

    used: set[int] = set()
    rectangles: list[ProposedRectangle] = []

    # Sort horizontal pairs by their gap (smallest gap first → tightest
    # rectangles are found first; this prevents the outer perimeter from
    # eating the inner rectangles).
    h_pairs = []
    for i in range(len(horizontals)):
        for j in range(i + 1, len(horizontals)):
            top, bot = sorted(
                (horizontals[i], horizontals[j]), key=lambda h: h[3]
            )
            h_pairs.append((bot[3] - top[3], top, bot))
    h_pairs.sort(key=lambda p: p[0])

    for _gap, top_h, bot_h in h_pairs:
        if top_h[0] in used or bot_h[0] in used:
            continue
        top_idx, top_x_min, top_x_max, top_y = top_h
        bot_idx, bot_x_min, bot_x_max, bot_y = bot_h

        # The two horizontals' x-extents should overlap; the "rectangle"
        # x-extent is approximately their common range.
        rect_x_min = max(top_x_min, bot_x_min)
        rect_x_max = min(top_x_max, bot_x_max)
        if rect_x_max - rect_x_min < 5:
            continue  # no meaningful overlap

        # Find a vertical wall near rect_x_min and one near rect_x_max
        # whose y-extents cover [top_y, bot_y] within tolerance.
        def _matching_vertical(
            target_x: float, near_top: float, near_bot: float
        ) -> int | None:
            best_idx, best_dist = None, corner_tolerance_px + 1
            for v_idx, y_min, y_max, x in verticals:
                if v_idx in used:
                    continue
                if abs(x - target_x) > corner_tolerance_px:
                    continue
                # vertical must extend across both horizontals (within
                # corner_tolerance at each end)
                if (
                    abs(y_min - near_top) <= corner_tolerance_px
                    and abs(y_max - near_bot) <= corner_tolerance_px
                ):
                    d = abs(x - target_x)
                    if d < best_dist:
                        best_dist = d
                        best_idx = v_idx
            return best_idx

        left_v = _matching_vertical(rect_x_min, top_y, bot_y)
        right_v = _matching_vertical(rect_x_max, top_y, bot_y)
        if left_v is None or right_v is None or left_v == right_v:
            continue

        # Use the vertical walls' actual x to refine the corner positions
        left_x = next(v[3] for v in verticals if v[0] == left_v)
        right_x = next(v[3] for v in verticals if v[0] == right_v)
        if right_x - left_x < 5:
            continue

        rect_area = (right_x - left_x) * (bot_y - top_y)
        if rect_area < min_area_px:
            continue
        if rect_area > max_area_ratio * perimeter_area:
            continue

        corners = [
            Point2D(x=left_x, y=top_y),  # TL
            Point2D(x=right_x, y=top_y),  # TR
            Point2D(x=right_x, y=bot_y),  # BR
            Point2D(x=left_x, y=bot_y),  # BL
        ]
        rectangles.append(
            ProposedRectangle(
                corners=corners,
                wall_indices=sorted([top_idx, bot_idx, left_v, right_v]),
                bbox=(left_x, top_y, right_x, bot_y),
            )
        )
        used.update({top_idx, bot_idx, left_v, right_v})

    return rectangles
