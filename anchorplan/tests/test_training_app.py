"""Tests for the training workbench's pure logic (training/logic.py)
and the room-vs-machine label classifier (cv/label_llm.py)."""
from __future__ import annotations

import json

import cv2
import numpy as np
import pytest

from anchorplan.cv.rect_detect import ProposedRectangle
from anchorplan.schema import Point2D
from anchorplan.training.logic import (
    auto_detect,
    site_from_detection,
    site_to_annotations,
    split_rooms_and_obstacles,
)


@pytest.fixture(autouse=True)
def _isolated_dataset(tmp_path, monkeypatch):
    # Empty dataset dir → no checkpoint → the cascade must pick CV; and
    # no API keys → the LLM classifier must be skipped, not called.
    monkeypatch.setenv("ANCHORPLAN_DATASET_DIR", str(tmp_path / "ds"))
    for var in ("OPENAI_API_KEY", "XAI_API_KEY", "ANCHORPLAN_VISION_API_KEY"):
        monkeypatch.delenv(var, raising=False)


def _sheet() -> bytes:
    """Building outline + one interior machine-sized rectangle."""
    img = np.full((600, 900), 255, np.uint8)
    cv2.rectangle(img, (60, 60), (840, 540), 0, 7)  # perimeter
    cv2.rectangle(img, (200, 200), (400, 350), 0, 5)  # machine
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def _rect(x0, y0, x1, y1, indices) -> ProposedRectangle:
    return ProposedRectangle(
        corners=[Point2D(x=x0, y=y0), Point2D(x=x1, y=y0),
                 Point2D(x=x1, y=y1), Point2D(x=x0, y=y1)],
        wall_indices=indices,
        bbox=(x0, y0, x1, y1),
    )


def test_split_room_keeps_walls_machine_consumes_them():
    walls = ["w0", "w1", "w2", "w3", "w4"]  # opaque to the splitter
    rects = [_rect(0, 0, 10, 10, [0, 1]), _rect(20, 20, 40, 40, [2, 3])]
    kept, obstacles = split_rooms_and_obstacles(
        walls, rects, [("room", "QC LAB"), ("machine", "CNC-04")]
    )
    # Room walls (0,1) stay; machine walls (2,3) are consumed.
    assert kept == ["w0", "w1", "w4"]
    assert len(obstacles) == 1
    assert obstacles[0]["type"] == "machine"
    assert obstacles[0]["label"] == "CNC-04"
    assert obstacles[0]["polygon"][0] == (20, 20)


def test_auto_detect_cv_cascade_turns_unlabeled_rect_into_obstacle():
    walls, obstacles, source = auto_detect(_sheet())
    assert source == "cv"
    # The interior rectangle has no readable text → keyword fallback says
    # obstacle → its boundary lines leave the wall list.
    assert len(obstacles) == 1
    assert obstacles[0]["type"] == "obstacle"
    # The perimeter survives as walls.
    assert len(walls) >= 4


def test_site_from_detection_mounts_walls_and_obstacles():
    walls, obstacles, _ = auto_detect(_sheet())
    ds = 0.5
    site = site_from_detection(walls, obstacles, "Sheet A", ds)
    assert site.project_name == "Sheet A"
    assert len(site.walls) == len(walls)
    assert len(site.obstacles) == 1
    assert site.obstacles[0].object_type == "obstacle"
    # Canvas px = source × ds.
    assert site.obstacles[0].polygon[0].x == pytest.approx(
        obstacles[0]["polygon"][0][0] * ds
    )
    # Round trip back to source px for the dataset.
    out_walls, out_obs, zone = site_to_annotations(
        site, ds, placeholder_zone=True
    )
    assert out_walls[0]["x1"] == pytest.approx(walls[0].p1.x)
    assert out_obs[0]["type"] == "obstacle"
    assert zone is None


def test_classify_labels_llm_parses_and_filters(monkeypatch):
    from anchorplan.cv import label_llm

    def fake_post(cfg, messages, max_tokens=1024):
        assert "QC LAB" in messages[0]["content"]
        return json.dumps(
            {"QC LAB": "room", "CNC-04": "Machine", "junk": "spaceship"}
        )

    monkeypatch.setattr(label_llm, "_post_chat", fake_post)
    cfg = label_llm.VisionConfig(
        provider="custom", api_key="k", model="m", base_url="https://x"
    )
    out = label_llm.classify_labels_llm(["QC LAB", "CNC-04", "junk"], cfg)
    assert out == {"QC LAB": "room", "CNC-04": "machine"}  # bad cat dropped


def test_classify_labels_llm_degrades_without_key():
    from anchorplan.cv.label_llm import classify_labels_llm

    # No key configured → no network call, just {}.
    assert classify_labels_llm(["QC LAB"]) == {}
    assert classify_labels_llm([]) == {}


def test_dedupe_walls_collapses_stacked_duplicates():
    """CAD double-line symbology: two parallel faces ~18 px apart on a
    4800 px sheet must collapse to one wall; distinct walls must not."""
    from anchorplan.cv import dedupe_walls
    from anchorplan.cv.wall_detect import ProposedWall, _angle_of, _length

    def wall(x1, y1, x2, y2):
        p1, p2 = Point2D(x=x1, y=y1), Point2D(x=x2, y=y2)
        return ProposedWall(
            p1=p1, p2=p2, length_px=_length(p1, p2),
            confidence=0.8, angle_deg=_angle_of(p1, p2),
        )

    walls = [
        wall(100, 500, 2000, 500),   # wall face A
        wall(100, 518, 2000, 518),   # face B, 18 px away → same wall
        wall(100, 900, 2000, 900),   # genuinely distinct wall
    ]
    out = dedupe_walls(walls, 4800, 3200)
    assert len(out) == 2


def test_filter_solid_walls_rejects_dashed_lines():
    from anchorplan.cv import filter_solid_walls
    from anchorplan.cv.wall_detect import ProposedWall, _angle_of, _length

    img = np.full((600, 900), 255, np.uint8)
    cv2.line(img, (50, 100), (850, 100), 0, 3)  # solid wall
    for x in range(50, 850, 30):  # dashed line: 15 px dash, 15 px gap
        cv2.line(img, (x, 300), (x + 15, 300), 0, 3)
    ok, buf = cv2.imencode(".png", img)
    assert ok

    def wall(y):
        p1, p2 = Point2D(x=50, y=y), Point2D(x=850, y=y)
        return ProposedWall(
            p1=p1, p2=p2, length_px=_length(p1, p2),
            confidence=0.8, angle_deg=_angle_of(p1, p2),
        )

    kept = filter_solid_walls([wall(100), wall(300)], buf.tobytes())
    assert len(kept) == 1
    assert kept[0].p1.y == 100  # the solid one


def test_repeated_shape_groups_become_obstacles():
    from anchorplan.training.logic import _group_repeated_rects

    # Five racking lanes: same tall-thin shape, side by side.
    lanes = [_rect(1000 + i * 70, 100, 1040 + i * 70, 1200, []) for i in range(5)]
    lonely = _rect(200, 200, 500, 400, [])  # one big distinct rect
    grouped = _group_repeated_rects(lanes + [lonely])
    assert grouped == {0, 1, 2, 3, 4}


def test_repeated_groups_returns_explicit_clusters():
    from anchorplan.training.logic import _repeated_groups

    lanes = [_rect(1000 + i * 70, 100, 1040 + i * 70, 1200, []) for i in range(5)]
    lonely = _rect(200, 200, 500, 400, [])
    groups = _repeated_groups(lanes + [lonely])
    assert len(groups) == 1
    assert groups[0] == {0, 1, 2, 3, 4}
