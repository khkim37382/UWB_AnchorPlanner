"""Wall detection on clean CAD-exported blueprints.

Pipeline:
  1. decode bytes → grayscale numpy array
  2. Canny edge detection
  3. probabilistic Hough Lines (`cv2.HoughLinesP`) → raw segments
  4. merge near-collinear segments that share endpoints (within tolerance)
  5. drop segments shorter than min_length_px

The output is a list of ProposedWall objects in *image-pixel coordinates*.
The editor converts these to Wall objects via `Blueprint.scale.real_per_px`
at acceptance time.

Confidence is a 0..1 heuristic that mixes:
  - segment length (longer = more confident)
  - alignment to the dominant grid (axis-aligned segments score higher)

This is intentionally a starter pipeline; v1.5 can replace it with a
trained line-detector model. The point for now is to bootstrap an editing
session — the user accepts/rejects/edits each proposed wall before it
becomes canonical.
"""
from __future__ import annotations

import io
from dataclasses import dataclass

import cv2
import numpy as np

from anchorplan.schema.site import Point2D


@dataclass
class ProposedWall:
    """A detected wall segment, in image-pixel coordinates."""

    p1: Point2D
    p2: Point2D
    length_px: float
    confidence: float  # 0..1
    angle_deg: float  # absolute orientation in [0, 180)


@dataclass
class WallDetectParams:
    """Tunable knobs for the detection pipeline.

    Defaults target clean CAD-exported drawings rendered at ~150 dpi (the
    PyMuPDF default in this project). Lower `min_length_px` for small
    blueprints; raise `merge_perpendicular_px` for noisier scans (a thick
    line drawn at e.g. 4 px stroke can produce two Hough lines 4 px apart;
    merging them here means the user sees one wall, not two).
    """

    # Preprocessing
    blur_kernel: int = 3
    canny_lo: int = 50
    canny_hi: int = 150

    # Hough
    hough_rho: float = 1.0
    hough_theta: float = np.pi / 180.0  # 1 degree
    hough_threshold: int = 80
    hough_min_line_length: int = 40
    hough_max_line_gap: int = 8

    # Post-process merge
    #
    # Two segments merge if BOTH:
    #   (a) their angles are within `merge_angle_tol_deg`
    #   (b) at least one of:
    #       - any endpoint pair is within `merge_distance_px` (covers
    #         end-to-end fragments)
    #       - both endpoints of one segment lie within
    #         `merge_perpendicular_px` of the other segment's infinite
    #         line AND their longitudinal extents overlap (covers
    #         side-by-side parallel duplicates from a thick stroke)
    #       - both endpoints of one segment lie within
    #         `merge_perpendicular_px` of the other's infinite line AND
    #         the longitudinal GAP between them is ≤
    #         `merge_collinear_gap_px` (covers fragments on one physical
    #         wall separated by a door opening — the "longest straight
    #         line, don't fragment" annotation rule). Default 0 = off, so
    #         detect_walls stays conservative; the cascade turns it on
    #         AFTER the solid-ink filter via `merge_collinear_runs`.
    merge_distance_px: float = 6.0
    merge_angle_tol_deg: float = 3.0
    merge_perpendicular_px: float = 10.0
    merge_collinear_gap_px: float = 0.0

    # Filter
    min_length_px: float = 30.0


# ---------------------------------------------------------------- helpers


def _decode_image(image_bytes: bytes) -> np.ndarray:
    """Decode PNG/JPEG bytes into a 2D grayscale uint8 array."""
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise ValueError(
            "Could not decode image bytes — supported formats are PNG/JPEG"
        )
    return img


def _angle_of(p1: Point2D, p2: Point2D) -> float:
    """Absolute angle of segment in [0, 180), in degrees."""
    dx, dy = p2.x - p1.x, p2.y - p1.y
    return float(np.degrees(np.arctan2(dy, dx)) % 180.0)


def _length(p1: Point2D, p2: Point2D) -> float:
    return float(np.hypot(p2.x - p1.x, p2.y - p1.y))


def _angle_diff(a: float, b: float) -> float:
    """Smallest absolute difference between two undirected angles in [0, 180)."""
    d = abs(a - b) % 180.0
    return min(d, 180.0 - d)


def _point_distance(a: Point2D, b: Point2D) -> float:
    return float(np.hypot(a.x - b.x, a.y - b.y))


def _perpendicular_distance(point: Point2D, line_p1: Point2D, line_p2: Point2D) -> float:
    """Distance from `point` to the infinite line through line_p1→line_p2."""
    dx = line_p2.x - line_p1.x
    dy = line_p2.y - line_p1.y
    length = (dx * dx + dy * dy) ** 0.5
    if length < 1e-9:
        return _point_distance(point, line_p1)
    # |cross product of (p − p1) and (p2 − p1)| / |p2 − p1|
    return abs(
        dy * point.x - dx * point.y + line_p2.x * line_p1.y - line_p2.y * line_p1.x
    ) / length


def _projections_overlap(s1: ProposedWall, s2: ProposedWall, margin: float = 4.0) -> bool:
    """True iff projecting both segments onto s1's longitudinal axis
    yields overlapping 1D intervals (allowing `margin` slack).

    For two near-parallel walls, this answers 'do they cover the same
    stretch of the line they share?' which is the right test for
    side-by-side duplicate detection.
    """
    dx = s1.p2.x - s1.p1.x
    dy = s1.p2.y - s1.p1.y
    length = (dx * dx + dy * dy) ** 0.5
    if length < 1e-9:
        return False
    ux, uy = dx / length, dy / length

    def project(p: Point2D) -> float:
        return (p.x - s1.p1.x) * ux + (p.y - s1.p1.y) * uy

    s1_t1, s1_t2 = project(s1.p1), project(s1.p2)  # = 0, length
    s2_t1, s2_t2 = project(s2.p1), project(s2.p2)
    s1_lo, s1_hi = sorted((s1_t1, s1_t2))
    s2_lo, s2_hi = sorted((s2_t1, s2_t2))
    return not (s1_hi < s2_lo - margin or s2_hi < s1_lo - margin)


def _projection_gap(s1: ProposedWall, s2: ProposedWall) -> float:
    """Longitudinal gap between the two segments along s1's axis.

    Projects both onto the line through s1 and returns the distance
    between their 1D intervals — 0.0 if they touch or overlap, positive
    if there's a clear gap (the inkless stretch of a doorway). The
    companion to `_projections_overlap`: that one says 'do they cover
    the same stretch?', this one says 'how far apart are they on it?'.
    """
    dx = s1.p2.x - s1.p1.x
    dy = s1.p2.y - s1.p1.y
    length = (dx * dx + dy * dy) ** 0.5
    if length < 1e-9:
        return float("inf")
    ux, uy = dx / length, dy / length

    def project(p: Point2D) -> float:
        return (p.x - s1.p1.x) * ux + (p.y - s1.p1.y) * uy

    s1_lo, s1_hi = 0.0, length
    s2_lo, s2_hi = sorted((project(s2.p1), project(s2.p2)))
    if s2_lo > s1_hi:
        return s2_lo - s1_hi
    if s1_lo > s2_hi:
        return s1_lo - s2_hi
    return 0.0


def _segments_mergeable(
    s1: ProposedWall, s2: ProposedWall, params: WallDetectParams
) -> bool:
    """True if two segments belong to the same physical wall.

    Two cases:
      (a) End-to-end fragments — any endpoint pair within
          `merge_distance_px`.
      (b) Side-by-side parallel duplicates — both endpoints of one
          segment lie within `merge_perpendicular_px` of the other's
          infinite line AND the bounding boxes overlap. This is the
          case for thick CAD strokes where Canny detects both edges.
    """
    if _angle_diff(s1.angle_deg, s2.angle_deg) > params.merge_angle_tol_deg:
        return False

    # (a) End-to-end: any of the 4 endpoint pairs within merge_distance_px
    pairings = [
        (s1.p1, s2.p1),
        (s1.p1, s2.p2),
        (s1.p2, s2.p1),
        (s1.p2, s2.p2),
    ]
    if any(_point_distance(a, b) <= params.merge_distance_px for a, b in pairings):
        return True

    # (b) Side-by-side: both endpoints of s2 are perpendicular-close to s1's
    # line, and the longitudinal extents overlap.
    perp_threshold = params.merge_perpendicular_px
    both_close_s2_to_s1 = (
        _perpendicular_distance(s2.p1, s1.p1, s1.p2) <= perp_threshold
        and _perpendicular_distance(s2.p2, s1.p1, s1.p2) <= perp_threshold
    )
    both_close_s1_to_s2 = (
        _perpendicular_distance(s1.p1, s2.p1, s2.p2) <= perp_threshold
        and _perpendicular_distance(s1.p2, s2.p1, s2.p2) <= perp_threshold
    )
    collinear = both_close_s2_to_s1 or both_close_s1_to_s2
    if collinear and _projections_overlap(s1, s2):
        return True

    # (c) Collinear bridge across a door opening: same line, but a clear
    # longitudinal gap up to `merge_collinear_gap_px`. Off by default
    # (gap = 0); the cascade enables it post solid-filter so fragments of
    # one physical wall fuse into a single longest line.
    if (
        collinear
        and params.merge_collinear_gap_px > 0
        and _projection_gap(s1, s2) <= params.merge_collinear_gap_px
    ):
        return True

    return False


def _merge_two(a: ProposedWall, b: ProposedWall) -> ProposedWall:
    """Return the segment spanning the farthest-apart endpoints of two
    mergeable segments. Confidence is the max of the inputs (we picked
    the stronger of the two as the parent)."""
    pts = [a.p1, a.p2, b.p1, b.p2]
    best = (0.0, pts[0], pts[1])
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            d = _point_distance(pts[i], pts[j])
            if d > best[0]:
                best = (d, pts[i], pts[j])
    p1, p2 = best[1], best[2]
    return ProposedWall(
        p1=p1,
        p2=p2,
        length_px=best[0],
        confidence=max(a.confidence, b.confidence),
        angle_deg=_angle_of(p1, p2),
    )


def _merge_collinear(
    segments: list[ProposedWall], params: WallDetectParams
) -> list[ProposedWall]:
    """Iteratively merge segments that are collinear within tolerance."""
    merged = list(segments)
    while True:
        changed = False
        out: list[ProposedWall] = []
        used = [False] * len(merged)
        for i, s in enumerate(merged):
            if used[i]:
                continue
            current = s
            for j in range(i + 1, len(merged)):
                if used[j]:
                    continue
                if _segments_mergeable(current, merged[j], params):
                    current = _merge_two(current, merged[j])
                    used[j] = True
                    changed = True
            used[i] = True
            out.append(current)
        merged = out
        if not changed:
            return merged


def dedupe_walls(
    walls: list[ProposedWall], image_w: int, image_h: int
) -> list[ProposedWall]:
    """Second-pass duplicate collapse at resolution-scaled tolerance.

    detect_walls' built-in merge uses fixed pixel tolerances tuned for
    ~1500 px uploads. On a full-resolution sheet (4–7k px) the two faces
    of CAD double-line wall symbology — and the two Canny edges of one
    thick stroke — sit 10–25 px apart, sail through the 10 px built-in
    threshold, and reach the editor as stacked near-duplicates: the user
    deletes a wall and an identical one is still underneath. This pass
    re-merges with tolerances scaled to the image (~0.4% of the long
    side), which is still far tighter than any real corridor.
    """
    tol = max(10.0, 0.004 * max(image_w, image_h))
    params = WallDetectParams(
        merge_perpendicular_px=tol,
        merge_distance_px=max(6.0, 0.6 * tol),
        merge_angle_tol_deg=3.0,
    )
    return _merge_collinear(walls, params)


def merge_collinear_runs(
    walls: list[ProposedWall], image_w: int, image_h: int
) -> list[ProposedWall]:
    """Fuse collinear fragments into the longest straight line possible.

    The "don't fragment walls" annotation rule (user-confirmed): every
    eligible wall is drawn as ONE continuous line, bridging the small
    inkless gaps at door openings rather than breaking into a fragment
    per bay. Run this AFTER `filter_solid_walls` — bridged walls span
    gaps that would (correctly) fail a solid-ink coverage check, so the
    dashed-line rejection has to happen on the un-bridged fragments
    first.

    The bridge gap is capped at ~10% of the long side: wide enough for a
    double-door opening on a full-resolution sheet, tight enough that two
    genuinely separate walls across a corridor stay separate.
    """
    long_side = max(image_w, image_h)
    params = WallDetectParams(
        merge_perpendicular_px=max(10.0, 0.004 * long_side),
        merge_distance_px=max(6.0, 0.004 * long_side),
        merge_angle_tol_deg=3.0,
        merge_collinear_gap_px=max(40.0, 0.10 * long_side),
    )
    return _merge_collinear(walls, params)


def drop_short_walls(
    walls: list[ProposedWall], image_w: int, image_h: int,
    min_frac: float = 0.03,
) -> list[ProposedWall]:
    """Drop fragments shorter than `min_frac` of the sheet diagonal.

    Annotation rule (user-confirmed): an "incredibly small" wall piece is
    almost always a detection mistake — real walls are never that short.
    On a clean CAD sheet the lengths split cleanly: noise fragments sit
    well under ~3% of the diagonal, real walls well above ~5%. Run LAST,
    after `merge_collinear_runs` — a short piece that's actually part of a
    longer wall has already been bridged in, so whatever remains this
    short is genuinely stray.
    """
    min_len = min_frac * ((image_w ** 2 + image_h ** 2) ** 0.5)
    return [w for w in walls if w.length_px >= min_len]


def filter_solid_walls(
    walls: list[ProposedWall],
    image_bytes: bytes,
    min_coverage: float = 0.9,
    probe_radius_frac: float = 0.0015,
) -> list[ProposedWall]:
    """Keep only walls that trace SOLID ink on the source drawing.

    Drafting convention (user-confirmed annotation rule): walls are
    solid lines; dashed/dotted linework is centerlines, grid lines,
    crane envelopes — never walls. Detectors (especially the ML mask)
    can emit candidates along dashed lines; this filter samples points
    along each candidate against the binarized source and rejects any
    whose ink coverage is gappy. A solid stroke scores ~1.0; a dash
    pattern ~0.7–0.8 even with the probe window flattering the gaps —
    hence the 0.9 bar.
    """
    from anchorplan.cv.autocrop import _binarize_lines

    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    gray = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    if gray is None:
        return walls
    binary = _binarize_lines(gray)
    h, w = binary.shape
    r = max(2, int(round(probe_radius_frac * max(h, w))))

    kept = []
    for wall in walls:
        n = max(12, int(wall.length_px / (2 * r)))
        hits = 0
        for i in range(n + 1):
            t = i / n
            x = int(round(wall.p1.x + t * (wall.p2.x - wall.p1.x)))
            y = int(round(wall.p1.y + t * (wall.p2.y - wall.p1.y)))
            x0, x1 = max(0, x - r), min(w, x + r + 1)
            y0, y1 = max(0, y - r), min(h, y + r + 1)
            if x1 > x0 and y1 > y0 and binary[y0:y1, x0:x1].any():
                hits += 1
        if hits / (n + 1) >= min_coverage:
            kept.append(wall)
    return kept


def _score_confidence(
    p1: Point2D, p2: Point2D, length_px: float, image_max_dim: int
) -> float:
    """0..1 confidence heuristic.

    Mixes two signals:
      - log-scaled length (longer segment = stronger evidence)
      - axis-alignment bonus (Manhattan-aligned walls are typical in
        architectural drawings)
    """
    # length: linear up to image_max_dim/3, then plateaus
    cap = max(1.0, image_max_dim / 3.0)
    length_score = float(min(1.0, length_px / cap))

    # axis alignment: bonus if within 3° of horizontal or vertical
    angle = _angle_of(p1, p2)
    axis_bonus = 0.15 if (angle < 3.0 or abs(angle - 90.0) < 3.0) else 0.0

    return float(min(1.0, 0.85 * length_score + axis_bonus))


# ---------------------------------------------------------------- main entry


def detect_walls(
    image_bytes: bytes,
    params: WallDetectParams | None = None,
) -> list[ProposedWall]:
    """Detect wall segments in a clean blueprint image.

    Parameters
    ----------
    image_bytes
        Raw PNG/JPEG bytes (the editor's blueprint upload).
    params
        Tuning knobs; defaults work for ~150 dpi CAD exports.

    Returns
    -------
    A list of ProposedWall in image-pixel coordinates, sorted by
    descending confidence.
    """
    p = params or WallDetectParams()

    # 1. Decode + preprocess
    img = _decode_image(image_bytes)
    h, w = img.shape
    max_dim = max(h, w)
    if p.blur_kernel and p.blur_kernel > 1:
        img = cv2.GaussianBlur(img, (p.blur_kernel, p.blur_kernel), 0)

    # 2. Canny
    edges = cv2.Canny(img, p.canny_lo, p.canny_hi)

    # 3. Probabilistic Hough
    raw = cv2.HoughLinesP(
        edges,
        rho=p.hough_rho,
        theta=p.hough_theta,
        threshold=p.hough_threshold,
        minLineLength=p.hough_min_line_length,
        maxLineGap=p.hough_max_line_gap,
    )
    if raw is None:
        return []

    # raw shape is (N, 1, 4): [x1, y1, x2, y2]
    raw_segments: list[ProposedWall] = []
    for entry in raw:
        x1, y1, x2, y2 = (float(v) for v in entry[0])
        p1, p2 = Point2D(x=x1, y=y1), Point2D(x=x2, y=y2)
        length = _length(p1, p2)
        if length < p.min_length_px:
            continue
        raw_segments.append(
            ProposedWall(
                p1=p1,
                p2=p2,
                length_px=length,
                confidence=0.0,  # filled in after merge
                angle_deg=_angle_of(p1, p2),
            )
        )

    # 4. Merge collinear-and-close pairs
    merged = _merge_collinear(raw_segments, p)

    # 5. Confidence scoring + final filter + sort
    out: list[ProposedWall] = []
    for s in merged:
        if s.length_px < p.min_length_px:
            continue
        s.confidence = _score_confidence(s.p1, s.p2, s.length_px, max_dim)
        out.append(s)
    out.sort(key=lambda w: w.confidence, reverse=True)
    return out


# ---------------------------------------------------------------- helpers for tests


def render_synthetic_blueprint(
    walls: list[tuple[tuple[float, float], tuple[float, float]]],
    width: int = 600,
    height: int = 400,
    line_thickness: int = 2,
) -> bytes:
    """Generate a clean synthetic blueprint as PNG bytes.

    Black walls on a white background. Used by tests; also useful as a
    smoke fixture for the editor's review dialog.
    """
    canvas = np.full((height, width), 255, dtype=np.uint8)
    for (x1, y1), (x2, y2) in walls:
        cv2.line(
            canvas,
            (int(x1), int(y1)),
            (int(x2), int(y2)),
            color=0,
            thickness=line_thickness,
        )
    ok, buf = cv2.imencode(".png", canvas)
    if not ok:
        raise RuntimeError("PNG encoding failed")
    return bytes(buf.tobytes())
