"""Wall-detection tests on synthetic blueprints."""
from __future__ import annotations

import math

import pytest

from anchorplan.cv import (
    ProposedWall,
    WallDetectParams,
    detect_walls,
    drop_short_walls,
    merge_collinear_runs,
)
from anchorplan.cv.wall_detect import render_synthetic_blueprint
from anchorplan.schema.site import Point2D


def _segment_close(
    actual: ProposedWall,
    expected_p1: tuple[float, float],
    expected_p2: tuple[float, float],
    pos_tol_px: float = 8.0,
    angle_tol_deg: float = 5.0,
) -> bool:
    """True if `actual` matches the expected segment within tolerance.

    Matches in either direction (p1→p2 or p2→p1) since detection has no
    canonical orientation.
    """
    ep1 = Point2D(x=expected_p1[0], y=expected_p1[1])
    ep2 = Point2D(x=expected_p2[0], y=expected_p2[1])

    def _dist(a: Point2D, b: Point2D) -> float:
        return math.hypot(a.x - b.x, a.y - b.y)

    forward = (
        _dist(actual.p1, ep1) <= pos_tol_px and _dist(actual.p2, ep2) <= pos_tol_px
    )
    reverse = (
        _dist(actual.p1, ep2) <= pos_tol_px and _dist(actual.p2, ep1) <= pos_tol_px
    )
    if not (forward or reverse):
        return False

    expected_angle = math.degrees(
        math.atan2(ep2.y - ep1.y, ep2.x - ep1.x)
    ) % 180.0
    angle_diff = min(
        abs(actual.angle_deg - expected_angle),
        180.0 - abs(actual.angle_deg - expected_angle),
    )
    return angle_diff <= angle_tol_deg


def test_rectangular_room_detects_four_walls():
    """A clean rectangle should produce four detected wall segments."""
    walls = [
        ((50, 50), (550, 50)),  # top
        ((550, 50), (550, 350)),  # right
        ((550, 350), (50, 350)),  # bottom
        ((50, 350), (50, 50)),  # left
    ]
    png = render_synthetic_blueprint(walls, width=600, height=400, line_thickness=2)
    detected = detect_walls(png)

    assert len(detected) >= 4, f"expected ≥4 walls, got {len(detected)}"
    # Each expected wall must be matched by at least one detected segment.
    for expected in walls:
        match = any(
            _segment_close(d, expected[0], expected[1]) for d in detected
        )
        assert match, f"no detected wall matches expected {expected}"


def test_confidence_ordered_descending():
    walls = [
        ((50, 50), (550, 50)),
        ((100, 100), (100, 300)),
        ((200, 200), (300, 200)),
    ]
    png = render_synthetic_blueprint(walls, width=600, height=400)
    detected = detect_walls(png)
    confs = [w.confidence for w in detected]
    assert confs == sorted(confs, reverse=True)
    for c in confs:
        assert 0.0 <= c <= 1.0


def test_short_segments_filtered():
    """A tiny wall below min_length_px is excluded from results."""
    walls = [
        ((50, 50), (550, 50)),  # long horizontal
        ((300, 100), (310, 100)),  # 10-px nub
    ]
    png = render_synthetic_blueprint(walls, width=600, height=400)
    detected = detect_walls(png, WallDetectParams(min_length_px=50))
    # The 10-px nub should not appear
    for d in detected:
        assert d.length_px >= 50


def test_blank_image_returns_empty():
    png = render_synthetic_blueprint([], width=200, height=200)
    assert detect_walls(png) == []


def test_axis_aligned_walls_get_confidence_bonus():
    """Compare a horizontal and a diagonal wall of the same length —
    the horizontal should score higher because of the axis-alignment bonus."""
    horizontal = [((50, 100), (450, 100))]
    diagonal = [((50, 50), (450, 350))]
    png_h = render_synthetic_blueprint(horizontal, width=500, height=400)
    png_d = render_synthetic_blueprint(diagonal, width=500, height=400)
    det_h = detect_walls(png_h)
    det_d = detect_walls(png_d)
    assert det_h and det_d
    # Pick the longest match per image
    longest_h = max(det_h, key=lambda w: w.length_px)
    longest_d = max(det_d, key=lambda w: w.length_px)
    assert longest_h.confidence > longest_d.confidence


def test_invalid_image_raises():
    with pytest.raises(ValueError):
        detect_walls(b"not actually an image")


def test_collinear_segments_merge():
    """Two slightly-broken-up colinear segments should merge into one wall."""
    walls = [
        ((50, 100), (250, 100)),  # left half
        ((255, 100), (450, 100)),  # right half, 5-px gap
    ]
    png = render_synthetic_blueprint(walls, width=500, height=200)
    detected = detect_walls(png)
    # At least one detected wall should span most of the combined run.
    spans = [d.length_px for d in detected if d.angle_deg < 5.0]
    assert spans, "expected at least one near-horizontal segment"
    # The merged segment should be close to 400 px (the full span); allow
    # the merge to fall short by a few pixels.
    assert max(spans) >= 380


def _hwall(x1, x2, y):
    p1, p2 = Point2D(x=x1, y=y), Point2D(x=x2, y=y)
    return ProposedWall(p1=p1, p2=p2, length_px=abs(x2 - x1),
                        confidence=1.0, angle_deg=0.0)


def test_merge_collinear_runs_bridges_door_gap():
    """Longest-line rule: collinear solid fragments split by a door gap
    fuse into one continuous wall."""
    frags = [_hwall(0, 400, 100), _hwall(460, 900, 100)]  # 60-px gap
    out = merge_collinear_runs(frags, image_w=2000, image_h=1500)
    assert len(out) == 1
    assert out[0].length_px >= 880  # spans the full ~900-px run


def test_drop_short_walls_removes_fragments():
    """Tiny strays go; real walls stay. Threshold is a fraction of the
    sheet diagonal (~3% default), so it scales with resolution."""
    diag = (2000 ** 2 + 1500 ** 2) ** 0.5  # 2500
    walls = [
        _hwall(0, 30, 100),     # 30 px  ~1.2% — fragment
        _hwall(0, 60, 200),     # 60 px  ~2.4% — fragment
        _hwall(0, 400, 300),    # 400 px ~16%  — real wall
    ]
    out = drop_short_walls(walls, image_w=2000, image_h=1500)
    assert len(out) == 1
    assert out[0].length_px == 400
    # sanity: the 3% threshold sits between the fragments and the wall
    assert 60 < 0.03 * diag < 400


def test_merge_collinear_runs_keeps_far_walls_separate():
    """Two collinear walls separated by more than the bridge cap (~10%
    of the long side) must stay two walls — don't merge across a
    corridor."""
    far = [_hwall(0, 400, 100), _hwall(1600, 2000, 100)]  # 1200-px gap
    out = merge_collinear_runs(far, image_w=2000, image_h=1500)
    assert len(out) == 2
