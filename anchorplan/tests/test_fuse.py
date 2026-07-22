"""Vision + CV fusion: snapping, junk demotion, junction welding, zone
sanity, obstacle-edge snapping."""
from __future__ import annotations

import math

from anchorplan.cv.fuse import (
    FusedWall,
    _rectify_obstacle,
    fuse,
    merge_visions,
    offset_fusion,
    snap_junctions,
)
from anchorplan.cv.vision_detect import (
    VisionDetection,
    VisionDimension,
    VisionObstacle,
    VisionWall,
)
from anchorplan.cv.wall_detect import ProposedWall, _angle_of, _length
from anchorplan.schema import Point2D


def _pw(x1, y1, x2, y2, conf=0.9) -> ProposedWall:
    p1, p2 = Point2D(x=x1, y=y1), Point2D(x=x2, y=y2)
    return ProposedWall(
        p1=p1, p2=p2, length_px=_length(p1, p2), confidence=conf,
        angle_deg=_angle_of(p1, p2),
    )


def _vw(x1, y1, x2, y2, conf=0.9) -> VisionWall:
    return VisionWall(
        p1=Point2D(x=x1, y=y1), p2=Point2D(x=x2, y=y2), confidence=conf
    )


def test_vision_wall_snaps_to_cv_line() -> None:
    # Vision is ~8 px sloppy; CV has the precise line at y=100.
    vision = VisionDetection(walls=[_vw(12, 108, 488, 106)])
    cv = [_pw(10, 100, 490, 100)]
    result = fuse(vision, cv, 1000, 800)
    assert len(result.walls) == 1
    w = result.walls[0]
    assert w.source == "both"
    assert abs(w.p1.y - 100.0) < 1.0 and abs(w.p2.y - 100.0) < 1.0
    assert not result.cv_only_walls  # the CV line was claimed


def test_vision_only_wall_kept_and_axis_snapped() -> None:
    vision = VisionDetection(walls=[_vw(10, 101, 490, 99, conf=0.8)])
    result = fuse(vision, [], 1000, 800)
    assert len(result.walls) == 1
    w = result.walls[0]
    assert w.source == "vision"
    assert w.confidence < 0.8  # demoted: no CV confirmation
    assert w.p1.y == w.p2.y  # snapped to exact horizontal


def test_unclaimed_cv_lines_are_demoted_junk() -> None:
    # Vision found one wall; CV also reports a dimension line elsewhere.
    vision = VisionDetection(walls=[_vw(10, 100, 490, 100)])
    cv = [
        _pw(10, 100, 490, 100),  # the real wall
        _pw(10, 300, 490, 300, conf=0.9),  # a dimension line vision rejected
    ]
    result = fuse(vision, cv, 1000, 800)
    assert len(result.walls) == 1
    assert len(result.cv_only_walls) == 1
    junk = result.cv_only_walls[0]
    assert junk.source == "cv"
    assert junk.confidence < 0.5  # demoted hard


def test_wall_on_obstacle_outline_dropped() -> None:
    # A wall segment that is really a machine's outline edge.
    machine = VisionObstacle(
        polygon=[
            Point2D(x=100, y=100), Point2D(x=200, y=100),
            Point2D(x=200, y=180), Point2D(x=100, y=180),
        ],
        object_type="machine", label="CNC", confidence=0.9,
    )
    vision = VisionDetection(
        walls=[_vw(100, 100, 200, 100), _vw(300, 50, 800, 50)],
        obstacles=[machine],
    )
    result = fuse(vision, [], 1000, 800)
    # Only the wall outside the machine survives.
    assert len(result.walls) == 1
    assert result.walls[0].p1.y == result.walls[0].p2.y == 50


def test_interior_wall_crossing_room_is_kept() -> None:
    """Regression: bbox containment used to delete legitimate partition
    walls inside large 'room' obstacles."""
    room = VisionObstacle(
        polygon=[
            Point2D(x=100, y=100), Point2D(x=600, y=100),
            Point2D(x=600, y=500), Point2D(x=100, y=500),
        ],
        object_type="room", label="PRODUCTION", confidence=0.9,
    )
    vision = VisionDetection(
        walls=[_vw(300, 150, 300, 450)],  # partition inside the room
        obstacles=[room],
    )
    result = fuse(vision, [], 1000, 800)
    assert len(result.walls) == 1  # NOT eaten by the room


def test_sheet_sized_zone_rejected_and_rebuilt_from_walls() -> None:
    """A tracking zone covering ~the whole frame is the sheet border."""
    vision = VisionDetection(
        walls=[
            _vw(100, 100, 900, 100), _vw(900, 100, 900, 700),
            _vw(900, 700, 100, 700), _vw(100, 700, 100, 100),
        ],
        tracking_zone=[
            Point2D(x=2, y=2), Point2D(x=998, y=2),
            Point2D(x=998, y=798), Point2D(x=2, y=798),
        ],
    )
    result = fuse(vision, [], 1000, 800)
    assert result.tracking_zone is not None
    xs = [p.x for p in result.tracking_zone]
    ys = [p.y for p in result.tracking_zone]
    # Rebuilt from the walls' extent (inset), not the sheet border.
    assert min(xs) > 100 and max(xs) < 900
    assert min(ys) > 100 and max(ys) < 700
    assert "rejected" in result.notes


def test_obstacle_edges_snap_to_cv_lines() -> None:
    # Vision puts the rack ~8 px off; CV has its true outline lines.
    rack = VisionObstacle(
        polygon=[
            Point2D(x=108, y=106), Point2D(x=206, y=106),
            Point2D(x=206, y=188), Point2D(x=108, y=188),
        ],
        object_type="rack", label="", confidence=0.8,
    )
    cv = [
        _pw(100, 100, 200, 100),  # top
        _pw(100, 180, 200, 180),  # bottom
        _pw(100, 100, 100, 180),  # left
        _pw(200, 100, 200, 180),  # right
    ]
    result = fuse(VisionDetection(obstacles=[rack]), cv, 1000, 800)
    poly = result.obstacles[0].polygon
    xs = sorted({p.x for p in poly})
    ys = sorted({p.y for p in poly})
    assert xs == [100.0, 200.0]
    assert ys == [100.0, 180.0]


def test_fuse_carries_zone_and_scale() -> None:
    vision = VisionDetection(
        walls=[_vw(0, 0, 500, 0)],
        tracking_zone=[
            Point2D(x=10, y=10), Point2D(x=490, y=10), Point2D(x=490, y=290),
            Point2D(x=10, y=290),
        ],
        dimensions=[
            VisionDimension(
                text="25 m", p1=Point2D(x=0, y=5), p2=Point2D(x=500, y=5)
            )
        ],
    )
    result = fuse(vision, [], 1000, 800)
    assert result.tracking_zone is not None
    assert result.scale_estimate is not None
    assert math.isclose(result.scale_estimate.real_per_px, 0.05, rel_tol=1e-9)


def test_overlapping_vision_duplicates_merge() -> None:
    # The model reported the same physical wall twice with slight offsets
    # (guaranteed at tile seams).
    vision = VisionDetection(
        walls=[_vw(10, 100, 300, 100), _vw(290, 101, 490, 101)]
    )
    result = fuse(vision, [], 1000, 800)
    assert len(result.walls) == 1
    w = result.walls[0]
    assert w.length_px > 450  # spans the union


def test_offset_fusion_translates_everything() -> None:
    vision = VisionDetection(
        walls=[_vw(10, 10, 100, 10)],
        obstacles=[
            VisionObstacle(
                polygon=[
                    Point2D(x=20, y=20), Point2D(x=40, y=20),
                    Point2D(x=40, y=40), Point2D(x=20, y=40),
                ],
                object_type="machine", label="", confidence=0.9,
            )
        ],
        dimensions=[
            VisionDimension(
                text="10 m", p1=Point2D(x=0, y=5), p2=Point2D(x=200, y=5)
            )
        ],
    )
    result = fuse(vision, [], 500, 400)
    offset_fusion(result, 300, 150)
    assert result.walls[0].p1.x == 310 and result.walls[0].p1.y == 160
    assert result.obstacles[0].polygon[0].x == 320
    assert result.scale_estimate.candidates[0].p1.x == 300
    if result.tracking_zone:
        assert all(p.x >= 300 for p in result.tracking_zone)


def test_snap_junctions_welds_corners() -> None:
    walls = [
        FusedWall(
            p1=Point2D(x=0, y=0), p2=Point2D(x=100, y=2), length_px=100,
            confidence=0.9, angle_deg=0.0, source="both",
        ),
        FusedWall(
            p1=Point2D(x=102, y=-1), p2=Point2D(x=102, y=80), length_px=81,
            confidence=0.9, angle_deg=90.0, source="both",
        ),
    ]
    out = snap_junctions(walls, tol_px=6.0)
    # The horizontal's end and the vertical's start now share one corner.
    assert out[0].p2.x == out[1].p1.x
    assert out[0].p2.y == out[1].p1.y


def test_rectify_obstacle_snaps_near_axis_quad() -> None:
    obs = VisionObstacle(
        polygon=[
            Point2D(x=100, y=101), Point2D(x=201, y=99),
            Point2D(x=199, y=180), Point2D(x=101, y=181),
        ],
        object_type="rack", label="", confidence=0.8,
    )
    out = _rectify_obstacle(obs)
    xs = sorted({p.x for p in out.polygon})
    ys = sorted({p.y for p in out.polygon})
    assert len(xs) == 2 and len(ys) == 2  # exact bbox corners


def _obs(x0, y0, x1, y1, obj_type="room", label="", conf=0.8, origin="") -> VisionObstacle:
    return VisionObstacle(
        polygon=[
            Point2D(x=x0, y=y0), Point2D(x=x1, y=y0),
            Point2D(x=x1, y=y1), Point2D(x=x0, y=y1),
        ],
        object_type=obj_type, label=label, confidence=conf, origin=origin,
    )


def test_merge_visions_boosts_agreeing_walls() -> None:
    a = VisionDetection(walls=[_vw(10, 100, 490, 100, conf=0.8)])
    b = VisionDetection(walls=[_vw(15, 104, 500, 104, conf=0.8)])
    merged = merge_visions([a, b], 1000, 800)
    assert len(merged.walls) == 1
    w = merged.walls[0]
    assert w.confidence > 0.9  # agreement boost
    # Union span: extends to the farther endpoint from either model.
    assert max(w.p1.x, w.p2.x) >= 499


def test_merge_visions_keeps_union_of_singles() -> None:
    a = VisionDetection(walls=[_vw(10, 100, 490, 100, conf=0.8)])
    b = VisionDetection(walls=[_vw(200, 400, 200, 700, conf=0.8)])
    merged = merge_visions([a, b], 1000, 800)
    assert len(merged.walls) == 2  # each model caught one the other missed
    assert all(w.confidence <= 0.8 for w in merged.walls)  # mild demotion


def test_merge_visions_cross_model_obstacle_boost() -> None:
    a = VisionDetection(obstacles=[_obs(100, 100, 300, 250, label="QC LAB", conf=0.7)])
    # Second model sees the same lab shifted (sloppy localization).
    b = VisionDetection(obstacles=[_obs(130, 120, 330, 270, label="QC LAB", conf=0.7)])
    merged = merge_visions([a, b], 1000, 800)
    assert len(merged.obstacles) == 1
    assert merged.obstacles[0].confidence > 0.8  # cross-confirmation


def test_merge_visions_zone_prefers_plausible() -> None:
    sheet_zone = [  # ~whole frame — the sheet border, implausible
        Point2D(x=2, y=2), Point2D(x=998, y=2),
        Point2D(x=998, y=798), Point2D(x=2, y=798),
    ]
    floor_zone = [
        Point2D(x=100, y=100), Point2D(x=900, y=100),
        Point2D(x=900, y=700), Point2D(x=100, y=700),
    ]
    a = VisionDetection(tracking_zone=sheet_zone)
    b = VisionDetection(tracking_zone=floor_zone)
    merged = merge_visions([a, b], 1000, 800)
    assert merged.tracking_zone is not None
    assert max(p.x for p in merged.tracking_zone) == 900


def test_merge_visions_single_passthrough() -> None:
    a = VisionDetection(walls=[_vw(10, 100, 490, 100)])
    assert merge_visions([a], 1000, 800) is a


def test_rectify_leaves_rotated_polygons_alone() -> None:
    obs = VisionObstacle(
        polygon=[
            Point2D(x=0, y=0), Point2D(x=100, y=50),
            Point2D(x=80, y=140), Point2D(x=-20, y=90),
        ],
        object_type="machine", label="", confidence=0.8,
    )
    before = [(p.x, p.y) for p in obs.polygon]
    out = _rectify_obstacle(obs)
    assert [(p.x, p.y) for p in out.polygon] == before
