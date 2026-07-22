"""Vision-LLM client: config resolution, response parsing, transport
errors. No live API calls — transport is monkeypatched."""
from __future__ import annotations

import json

import pytest

from anchorplan.cv import vision_detect as V
from anchorplan.cv.vision_detect import (
    VisionConfig,
    VisionUnavailable,
    parse_vision_response,
)
from anchorplan.cv.wall_detect import render_synthetic_blueprint

# ---------------------------------------------------------------- config


def test_preset_resolution_openai(monkeypatch) -> None:
    monkeypatch.delenv("ANCHORPLAN_VISION_BASE_URL", raising=False)
    monkeypatch.delenv("ANCHORPLAN_VISION_MODEL", raising=False)
    monkeypatch.delenv("ANCHORPLAN_VISION_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    cfg = VisionConfig(provider="openai").resolved()
    assert cfg.base_url == "https://api.openai.com/v1"
    assert cfg.model == "gpt-4o"
    assert cfg.api_key == "sk-test"
    assert cfg.is_ready


def test_preset_resolution_xai(monkeypatch) -> None:
    monkeypatch.delenv("ANCHORPLAN_VISION_API_KEY", raising=False)
    monkeypatch.setenv("XAI_API_KEY", "xai-test")
    cfg = VisionConfig(provider="xai").resolved()
    assert cfg.base_url == "https://api.x.ai/v1"
    assert cfg.model == "grok-4"
    assert cfg.api_key == "xai-test"


def test_explicit_args_beat_env(monkeypatch) -> None:
    monkeypatch.setenv("ANCHORPLAN_VISION_MODEL", "env-model")
    cfg = VisionConfig(provider="openai", model="arg-model", api_key="k").resolved()
    assert cfg.model == "arg-model"


def test_config_from_env_picks_provider(monkeypatch) -> None:
    monkeypatch.delenv("ANCHORPLAN_VISION_PROVIDER", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANCHORPLAN_VISION_API_KEY", raising=False)
    monkeypatch.setenv("XAI_API_KEY", "xai-test")
    cfg = V.config_from_env()
    assert cfg.provider == "xai"


def test_detect_without_key_raises(monkeypatch) -> None:
    for var in (
        "OPENAI_API_KEY",
        "XAI_API_KEY",
        "ANCHORPLAN_VISION_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)
    img = render_synthetic_blueprint([((10, 10), (100, 10))])
    with pytest.raises(VisionUnavailable, match="No vision API key"):
        V.detect_with_vision(img, VisionConfig(provider="openai"))


# ---------------------------------------------------------------- parsing


_GOOD = {
    "walls": [
        {"x1": 10, "y1": 10, "x2": 200, "y2": 10, "confidence": 0.95},
        {"x1": 10, "y1": 10, "x2": 10, "y2": 150, "confidence": 0.9},
    ],
    "obstacles": [
        {
            "polygon": [[50, 50], [80, 50], [80, 90], [50, 90]],
            "type": "machine",
            "label": "CNC-3",
            "confidence": 0.8,
        }
    ],
    "tracking_zone": [[12, 12], [198, 12], [198, 148], [12, 148]],
    "dimensions": [{"text": "10 m", "x1": 10, "y1": 5, "x2": 210, "y2": 5}],
    "notes": "clear drawing",
}


def test_parse_plain_json() -> None:
    det = parse_vision_response(json.dumps(_GOOD), 400, 300, upscale=1.0)
    assert len(det.walls) == 2
    assert det.walls[0].confidence == 0.95
    assert len(det.obstacles) == 1
    assert det.obstacles[0].object_type == "machine"
    assert det.obstacles[0].label == "CNC-3"
    assert det.tracking_zone is not None and len(det.tracking_zone) == 4
    assert len(det.dimensions) == 1
    assert det.notes == "clear drawing"


def test_parse_fenced_json_with_prose() -> None:
    content = "Here is the analysis:\n```json\n" + json.dumps(_GOOD) + "\n```\nDone."
    det = parse_vision_response(content, 400, 300, upscale=1.0)
    assert len(det.walls) == 2


def test_parse_applies_upscale_and_clamps() -> None:
    # Image was sent at half size: upscale=2 maps coords back to source.
    det = parse_vision_response(json.dumps(_GOOD), 800, 600, upscale=2.0)
    assert det.walls[0].p2.x == pytest.approx(400)
    # Out-of-bounds coords clamp to the source frame.
    over = {"walls": [{"x1": -50, "y1": 0, "x2": 9999, "y2": 0, "confidence": 1}]}
    det2 = parse_vision_response(json.dumps(over), 400, 300, upscale=1.0)
    assert det2.walls[0].p1.x == 0.0
    assert det2.walls[0].p2.x == 399.0


def test_parse_drops_malformed_entries_keeps_rest() -> None:
    data = {
        "walls": [
            {"x1": "bad", "y1": 0, "x2": 100, "y2": 0},  # non-numeric
            {"x1": 5, "y1": 5, "x2": 5.5, "y2": 5.5},  # degenerate
            {"x1": 0, "y1": 0, "x2": 100, "y2": 0, "confidence": 0.7},  # good
            "not-a-dict",
        ],
        "obstacles": [
            {"polygon": [[0, 0], [1, 1]], "type": "machine"},  # < 3 corners
            {"polygon": [[0, 0], [9, 0], [9, 9]], "type": "weird-type"},
        ],
    }
    det = parse_vision_response(json.dumps(data), 400, 300, upscale=1.0)
    assert len(det.walls) == 1
    assert len(det.obstacles) == 1
    assert det.obstacles[0].object_type == "obstacle"  # unknown type coerced


def test_parse_no_json_raises() -> None:
    with pytest.raises(ValueError):
        parse_vision_response("I cannot analyze this image.", 400, 300, 1.0)


# ---------------------------------------------------------------- transport


class _FakeResponse:
    def __init__(self, status_code: int, payload=None, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text or json.dumps(payload or {})

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


def _chat_payload(content: str) -> dict:
    return {"choices": [{"message": {"content": content}}]}


def _cfg() -> VisionConfig:
    return VisionConfig(
        provider="openai", api_key="sk-test", base_url="https://api.openai.com/v1",
        model="gpt-4o",
    )


def test_post_chat_success(monkeypatch) -> None:
    import requests

    monkeypatch.setattr(
        requests, "post", lambda *a, **k: _FakeResponse(200, _chat_payload("hi"))
    )
    assert V._post_chat(_cfg(), [{"role": "user", "content": "x"}]) == "hi"


def test_post_chat_retries_then_succeeds(monkeypatch) -> None:
    import requests

    calls = []

    def fake_post(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            return _FakeResponse(503, {"error": {"message": "busy"}})
        return _FakeResponse(200, _chat_payload("ok"))

    monkeypatch.setattr(requests, "post", fake_post)
    assert V._post_chat(_cfg(), []) == "ok"
    assert len(calls) == 2


def test_post_chat_auth_error_surfaces_message(monkeypatch) -> None:
    import requests

    monkeypatch.setattr(
        requests,
        "post",
        lambda *a, **k: _FakeResponse(
            401, {"error": {"message": "Incorrect API key provided"}}
        ),
    )
    with pytest.raises(VisionUnavailable, match="Incorrect API key"):
        V._post_chat(_cfg(), [])


def test_detect_with_vision_end_to_end_mocked(monkeypatch) -> None:
    """Full path: image prep → mocked chat → parsed detection."""
    import requests

    monkeypatch.setattr(
        requests,
        "post",
        lambda *a, **k: _FakeResponse(200, _chat_payload(json.dumps(_GOOD))),
    )
    img = render_synthetic_blueprint(
        [((10, 10), (200, 10)), ((10, 10), (10, 150))], width=400, height=300
    )
    det = V.detect_with_vision(img, _cfg())
    assert len(det.walls) == 2
    assert det.dimensions[0].text == "10 m"


def test_test_connection_reports_failure(monkeypatch) -> None:
    import requests

    monkeypatch.setattr(
        requests,
        "post",
        lambda *a, **k: _FakeResponse(401, {"error": {"message": "bad key"}}),
    )
    ok, msg = V.test_connection(_cfg())
    assert not ok and "bad key" in msg


# ---------------------------------------------------------------- tiling


def test_tiles_for_thresholds() -> None:
    assert V.tiles_for(1500, "auto") == 1
    assert V.tiles_for(3000, "auto") == 2
    assert V.tiles_for(5000, "auto") == 3
    assert V.tiles_for(5000, "fast") == 1
    assert V.tiles_for(1500, "thorough") == 2


def test_tile_boxes_cover_image_with_overlap() -> None:
    boxes = V._tile_boxes(1000, 800, 2)
    assert len(boxes) == 4
    # Full coverage: union of boxes spans the frame.
    assert min(b[0] for b in boxes) == 0
    assert min(b[1] for b in boxes) == 0
    assert max(b[0] + b[2] for b in boxes) == 1000
    assert max(b[1] + b[3] for b in boxes) == 800
    # Neighbors overlap (left tile extends past the midpoint).
    left = next(b for b in boxes if b[0] == 0 and b[1] == 0)
    assert left[0] + left[2] > 500


def _rect_obs(x0, y0, x1, y1, label="", obj_type="room", conf=0.9, origin=""):
    from anchorplan.schema import Point2D

    return V.VisionObstacle(
        polygon=[
            Point2D(x=x0, y=y0), Point2D(x=x1, y=y0),
            Point2D(x=x1, y=y1), Point2D(x=x0, y=y1),
        ],
        object_type=obj_type, label=label, confidence=conf, origin=origin,
    )


def test_merge_obstacle_pool_drops_contained_fragments() -> None:
    whole = _rect_obs(100, 100, 500, 400, "OFFICE")  # full room, whole pass
    fragment = _rect_obs(100, 100, 300, 400, "OFFICE")  # tile-clipped half
    elsewhere = _rect_obs(600, 100, 700, 200, "CNC")
    kept = V.merge_obstacle_pool([fragment, whole, elsewhere])
    labels = sorted(o.label for o in kept)
    assert labels == ["CNC", "OFFICE"]
    # The kept OFFICE is the big one.
    office = next(o for o in kept if o.label == "OFFICE")
    assert max(p.x for p in office.polygon) == 500


def test_merge_obstacle_pool_joins_shifted_same_label_copies() -> None:
    """Regression for the duplicate QC LAB / CNC-01 boxes: the whole-image
    pass localizes sloppily, so its copy lands shifted with little
    overlap — the label is the join key."""
    tile_copy = _rect_obs(400, 900, 620, 1030, "QC LAB")
    whole_copy = _rect_obs(430, 1010, 650, 1120, "QC LAB")  # shifted down
    kept = V.merge_obstacle_pool([tile_copy, whole_copy])
    assert len(kept) == 1


def test_merge_obstacle_pool_keeps_distinct_same_label_rooms() -> None:
    """Two genuinely distinct RESTROOMS far apart must both survive."""
    a = _rect_obs(100, 100, 200, 180, "RESTROOMS")
    b = _rect_obs(1500, 1200, 1600, 1280, "RESTROOMS")
    kept = V.merge_obstacle_pool([a, b])
    assert len(kept) == 2


def test_merge_obstacle_pool_never_eats_different_types() -> None:
    """A column standing inside a room's bbox is NOT a duplicate."""
    room = _rect_obs(100, 100, 800, 600, "PRODUCTION", obj_type="room")
    column = _rect_obs(400, 300, 430, 330, "", obj_type="column")
    machine = _rect_obs(500, 400, 650, 500, "CNC-01", obj_type="machine")
    kept = V.merge_obstacle_pool([room, column, machine])
    assert len(kept) == 3


def test_merge_obstacle_pool_boosts_cross_origin_duplicates() -> None:
    a = _rect_obs(100, 100, 300, 250, "QC LAB", conf=0.7, origin="openai")
    b = _rect_obs(120, 110, 320, 260, "QC LAB", conf=0.7, origin="xai")
    kept = V.merge_obstacle_pool([a, b])
    assert len(kept) == 1
    assert kept[0].confidence > 0.8  # two independent models agreed


def test_detect_with_vision_tiled_mocked(monkeypatch) -> None:
    """Thorough mode: 1 whole call + 4 tile calls, walls from tiles only,
    coordinates offset back to the full frame."""
    import requests

    calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append(json)
        return _FakeResponse(
            200,
            _chat_payload(
                '{"walls": [{"x1": 10, "y1": 10, "x2": 80, "y2": 10, '
                '"confidence": 0.9}], "obstacles": [], "tracking_zone": [], '
                '"dimensions": [], "notes": ""}'
            ),
        )

    monkeypatch.setattr(requests, "post", fake_post)
    img = render_synthetic_blueprint(
        [((10, 10), (380, 10))], width=400, height=300
    )
    det = V.detect_with_vision(img, _cfg(), detail="thorough")
    assert det.n_calls == 5  # whole + 2×2 tiles
    assert len(calls) == 5
    # Tile walls superseded the whole-pass wall: 4 tiles × 1 wall.
    assert len(det.walls) == 4
    # Tiles right of / below the origin offset their coords into full frame.
    assert any(w.p1.x > 100 for w in det.walls)
    assert any(w.p1.y > 100 for w in det.walls)


def test_tile_failures_degrade_gracefully(monkeypatch) -> None:
    """One bad tile must not sink the detection."""
    import threading

    import requests

    calls = []
    lock = threading.Lock()

    def fake_post(url, json=None, headers=None, timeout=None):
        with lock:
            calls.append(1)
            n = len(calls)
        if n == 3:  # exactly one tile call fails (401 = no retry)
            return _FakeResponse(401, {"error": {"message": "boom"}})
        return _FakeResponse(
            200,
            _chat_payload(
                '{"walls": [{"x1": 10, "y1": 10, "x2": 80, "y2": 10, '
                '"confidence": 0.9}], "obstacles": [], "tracking_zone": [], '
                '"dimensions": [], "notes": ""}'
            ),
        )

    monkeypatch.setattr(requests, "post", fake_post)
    img = render_synthetic_blueprint(
        [((10, 10), (380, 10))], width=400, height=300
    )
    det = V.detect_with_vision(img, _cfg(), detail="thorough")
    assert len(det.walls) == 3  # 3 surviving tiles
    assert "tile calls failed" in det.notes


def test_ruler_grid_drawn_on_sent_image() -> None:
    import cv2
    import numpy as np

    img = np.full((600, 900, 3), 255, dtype=np.uint8)
    out, grid = V._draw_ruler(img)
    assert grid >= 100
    # Pure-red pixels exist (the grid) — BGR (0, 0, 255).
    red = (out[:, :, 2] == 255) & (out[:, :, 1] == 0) & (out[:, :, 0] == 0)
    assert red.sum() > 600  # at least a few full grid lines
    assert cv2 is not None
