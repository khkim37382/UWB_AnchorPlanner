"""Rectangle obstacle detection tests."""
from __future__ import annotations

import pytest

from anchorplan.cv import (
    WallDetectParams,
    classify_rectangle,
    detect_rectangles_image,
    detect_walls,
    find_rectangles,
    infer_tracking_zone,
    rect_contains,
)
from anchorplan.cv.rect_detect import ProposedRectangle
from anchorplan.cv.wall_detect import render_synthetic_blueprint
from anchorplan.schema import Point2D


def _synthetic_room_with_obstacles() -> bytes:
    """A 600×400 blueprint with an outer perimeter and one inner rectangle."""
    walls = [
        # Perimeter
        ((50, 50), (550, 50)),
        ((550, 50), (550, 350)),
        ((550, 350), (50, 350)),
        ((50, 350), (50, 50)),
        # Inner rectangle (a machine)
        ((200, 150), (350, 150)),
        ((350, 150), (350, 250)),
        ((350, 250), (200, 250)),
        ((200, 250), (200, 150)),
    ]
    return render_synthetic_blueprint(walls, width=600, height=400, line_thickness=2)


def test_find_rectangles_recovers_inner_box():
    png = _synthetic_room_with_obstacles()
    walls = detect_walls(png)
    rects = find_rectangles(walls)
    # Should find the inner rectangle (perimeter is filtered by max_area_ratio).
    assert len(rects) >= 1
    inner = rects[0]
    # bbox roughly matches the synthetic box (200..350, 150..250)
    x0, y0, x1, y1 = inner.bbox
    assert 180 <= x0 <= 220, f"x0={x0}"
    assert 130 <= y0 <= 170, f"y0={y0}"
    assert 330 <= x1 <= 370, f"x1={x1}"
    assert 230 <= y1 <= 270, f"y1={y1}"


def test_rectangle_consumes_four_walls():
    png = _synthetic_room_with_obstacles()
    walls = detect_walls(png)
    rects = find_rectangles(walls)
    # The inner rectangle should consume exactly 4 walls.
    inner = rects[0]
    assert len(inner.wall_indices) == 4


def test_perimeter_not_promoted_to_rectangle():
    """A bare outer perimeter (no interior structure) shouldn't be reported
    as a rectangle obstacle — that would mark the whole site as an obstacle."""
    walls = [
        ((50, 50), (550, 50)),
        ((550, 50), (550, 350)),
        ((550, 350), (50, 350)),
        ((50, 350), (50, 50)),
    ]
    png = render_synthetic_blueprint(walls, width=600, height=400, line_thickness=2)
    detected = detect_walls(png)
    rects = find_rectangles(detected)
    assert rects == []


def test_infer_tracking_zone_finds_perimeter():
    png = _synthetic_room_with_obstacles()
    walls = detect_walls(png)
    zone = infer_tracking_zone(walls)
    assert zone is not None
    xs = [p.x for p in zone]
    ys = [p.y for p in zone]
    # Should approximate the perimeter (with the default 12 px inset)
    assert 50 <= min(xs) <= 80
    assert 520 <= max(xs) <= 560
    assert 50 <= min(ys) <= 80
    assert 320 <= max(ys) <= 360


def test_infer_tracking_zone_empty_walls_returns_none():
    assert infer_tracking_zone([]) is None


def test_classify_rectangle_unlabeled_falls_back():
    """An unlabeled rectangle (no text inside) classifies as generic
    obstacle/metal."""
    png = _synthetic_room_with_obstacles()
    walls = detect_walls(png)
    rects = find_rectangles(walls)
    assert rects
    classification = classify_rectangle(png, rects[0])
    assert classification.object_type in ("obstacle", "machine", "rack", "room", "unknown")
    assert classification.material_id in (
        "metal",
        "drywall",
        "concrete",
        "default",
    )


def _mk_rect(x0, y0, x1, y1) -> ProposedRectangle:
    return ProposedRectangle(
        corners=[
            Point2D(x=x0, y=y0), Point2D(x=x1, y=y0),
            Point2D(x=x1, y=y1), Point2D(x=x0, y=y1),
        ],
        wall_indices=[],
        bbox=(float(x0), float(y0), float(x1), float(y1)),
    )


def test_image_rectangles_found_when_walls_fragment():
    """Image-based detection finds a closed box even when its edges would
    never vectorize into four full-span walls — the case that left
    obstacles at zero before."""
    walls = [
        ((100, 100), (300, 100)),  # top
        ((300, 100), (300, 300)),  # right
        ((300, 300), (100, 300)),  # bottom
        ((100, 300), (100, 100)),  # left
    ]
    png = render_synthetic_blueprint(walls, width=400, height=400)
    rects = detect_rectangles_image(png)
    assert len(rects) == 1, f"expected one box, got {len(rects)}"
    x0, y0, x1, y1 = rects[0].bbox
    assert abs(x0 - 100) < 12 and abs(y0 - 100) < 12
    assert abs(x1 - 300) < 12 and abs(y1 - 300) < 12


def test_image_rectangles_skip_dashed_box():
    """A dashed outline never closes into a contour → not a rectangle
    (solid-lines-only annotation rule)."""
    dashes = []
    for x in range(100, 300, 30):  # dashed top + bottom
        dashes.append(((x, 100), (x + 15, 100)))
        dashes.append(((x, 300), (x + 15, 300)))
    for y in range(100, 300, 30):  # dashed sides
        dashes.append(((100, y), (100, y + 15)))
        dashes.append(((300, y), (300, y + 15)))
    png = render_synthetic_blueprint(dashes, width=400, height=400)
    assert detect_rectangles_image(png) == []


def test_image_detects_thin_lane():
    """A tall thin closed box (a pallet-racking lane) collapses under a
    4-vertex approxPolyDP test but fills its bbox — fill-based detection
    must still find it."""
    box = [
        ((100, 100), (140, 100)), ((140, 100), (140, 700)),
        ((140, 700), (100, 700)), ((100, 700), (100, 100)),
    ]
    png = render_synthetic_blueprint(box, width=400, height=800)
    assert len(detect_rectangles_image(png)) == 1
    # A higher thickness floor rejects it (it is genuinely thin) — this is
    # the guard that keeps lone wall strokes out.
    assert detect_rectangles_image(png, min_thickness_frac=0.2) == []


def test_rect_contains():
    outer = _mk_rect(0, 0, 100, 100)
    inner = _mk_rect(20, 20, 60, 60)
    assert rect_contains(outer, inner)
    assert not rect_contains(inner, outer)
    assert not rect_contains(outer, outer)


def test_rect_contains_rejects_same_width_nested():
    """A lane and a shorter partial detection of the SAME lane (same
    width) must not read as containment — else a racking lane would look
    like a room enclosing a child."""
    lane = _mk_rect(100, 100, 158, 2000)
    partial = _mk_rect(101, 120, 157, 900)  # ~same width, shorter
    assert not rect_contains(lane, partial)


def test_rectangle_count_on_sample_blueprint():
    """Smoke test on the real sample blueprint — should find 5 rectangles
    (3 machines + 2 racks). Office/Storage share walls with the perimeter
    and aren't detected by the strict 4-corner heuristic."""
    from pathlib import Path

    sample = Path(__file__).resolve().parents[2] / "legacy_mvp" / "sample_factory_blueprint.png"
    if not sample.exists():
        pytest.skip(f"sample blueprint missing at {sample}")
    walls = detect_walls(sample.read_bytes(), WallDetectParams())
    rects = find_rectangles(walls)
    assert 3 <= len(rects) <= 8, f"unexpected rectangle count {len(rects)}"
