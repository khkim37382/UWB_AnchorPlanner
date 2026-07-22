"""Tests for the human-in-the-loop learning package (anchorplan/learn).

The dataset / exemplar / rasterize layers need no torch. The U-Net
train→infer round trip runs a deliberately tiny model config on CPU so
the suite stays fast; it is skipped when torch isn't installed.
"""
from __future__ import annotations

import json

import cv2
import numpy as np
import pytest

from anchorplan.learn import (
    dataset_dir,
    delete_example,
    find_exemplar,
    list_examples,
    load_example,
    save_example,
    wall_mask,
)


@pytest.fixture(autouse=True)
def _isolated_dataset(tmp_path, monkeypatch):
    monkeypatch.setenv("ANCHORPLAN_DATASET_DIR", str(tmp_path / "ds"))


def _png(w: int = 400, h: int = 300, seed: int = 0) -> bytes:
    rng = np.random.default_rng(seed)
    img = np.full((h, w), 255, np.uint8)
    # A few distinct lines so different seeds hash differently.
    for _ in range(4):
        x1, x2 = rng.integers(0, w, 2)
        y1, y2 = rng.integers(0, h, 2)
        cv2.line(img, (int(x1), int(y1)), (int(x2), int(y2)), 0, 3)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


_WALLS = [{"x1": 10.0, "y1": 10.0, "x2": 390.0, "y2": 10.0}]
_OBS = [{"polygon": [[50, 50], [100, 50], [100, 90], [50, 90]],
         "type": "machine", "label": "CNC-1"}]


def test_save_load_roundtrip():
    img = _png()
    ex_id = save_example(img, _WALLS, _OBS, [[0, 0], [399, 0], [399, 299]],
                         name="proj")
    loaded_img, ann = load_example(ex_id)
    assert loaded_img == img
    assert ann["width"] == 400 and ann["height"] == 300
    assert ann["walls"] == _WALLS
    assert ann["obstacles"][0]["label"] == "CNC-1"
    assert ann["name"] == "proj"


def test_resave_same_image_overwrites():
    img = _png()
    a = save_example(img, _WALLS, [], None)
    b = save_example(img, _WALLS * 2, [], None)
    assert a == b
    assert len(list_examples()) == 1
    assert list_examples()[0].n_walls == 2


def test_delete_example():
    ex_id = save_example(_png(), _WALLS, [], None)
    delete_example(ex_id)
    assert list_examples() == []
    assert not (dataset_dir() / ex_id).exists()


def test_find_exemplar_picks_most_similar():
    a, b = _png(seed=1), _png(seed=2)
    save_example(a, _WALLS, [], None)
    save_example(b, _WALLS, [], None)
    # Identical bytes → exact hash match wins.
    img, _ann = find_exemplar(a)
    assert img == a


def test_find_exemplar_empty_dataset():
    assert find_exemplar(_png()) is None


def test_wall_mask_rasterizes():
    mask = wall_mask(_WALLS, 400, 300, thickness=5)
    assert mask.shape == (300, 400)
    assert mask[10, 200] == 255  # on the wall
    assert mask[200, 200] == 0  # empty floor
    # Malformed entries are skipped, not fatal.
    assert wall_mask([{"x1": "bad"}], 50, 50).sum() == 0


def test_exemplar_messages_scale_to_sent_coords():
    """Coordinates in the few-shot answer must be in the exemplar's
    sent-image space (source ÷ upscale), or the model learns garbage."""
    from anchorplan.cv.vision_detect import _exemplar_messages

    img = _png(w=2048, h=1024)  # forces a downscale to 1024 → up = 2
    msgs = _exemplar_messages(
        img,
        {"walls": [{"x1": 200, "y1": 100, "x2": 400, "y2": 100}],
         "obstacles": _OBS, "tracking_zone": [[0, 0], [2047, 0], [0, 1023]]},
    )
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    answer = json.loads(msgs[1]["content"])
    assert answer["walls"][0]["x1"] == 100  # 200 / 2
    assert answer["walls"][0]["confidence"] == 1.0
    assert answer["obstacles"][0]["label"] == "CNC-1"
    assert answer["tracking_zone"][1] == [1024, 0]  # 2047/2 rounded


def test_detect_with_vision_survives_bad_exemplar(monkeypatch):
    """A corrupt exemplar must never sink detection."""
    from anchorplan.cv import vision_detect as vd

    captured = {}

    def fake_post(cfg, messages, max_tokens=8192):
        captured["messages"] = messages
        return json.dumps({"walls": [], "obstacles": [],
                           "tracking_zone": [], "dimensions": []})

    monkeypatch.setattr(vd, "_post_chat", fake_post)
    cfg = vd.VisionConfig(provider="openai", api_key="k", model="m",
                          base_url="https://x")
    det = vd.detect_with_vision(
        _png(), cfg, detail="fast", exemplar=(b"not an image", {})
    )
    assert det.n_calls == 1
    # Bad exemplar dropped: system + single user message only.
    assert len(captured["messages"]) == 2


def test_detect_with_vision_injects_exemplar(monkeypatch):
    from anchorplan.cv import vision_detect as vd

    captured = {}

    def fake_post(cfg, messages, max_tokens=8192):
        captured["messages"] = messages
        return json.dumps({"walls": [], "obstacles": [],
                           "tracking_zone": [], "dimensions": []})

    monkeypatch.setattr(vd, "_post_chat", fake_post)
    cfg = vd.VisionConfig(provider="openai", api_key="k", model="m",
                          base_url="https://x")
    vd.detect_with_vision(
        _png(), cfg, detail="fast",
        exemplar=(_png(seed=3), {"walls": _WALLS, "obstacles": [],
                                 "tracking_zone": None}),
    )
    roles = [m["role"] for m in captured["messages"]]
    assert roles == ["system", "user", "assistant", "user"]
    assert "WORKED EXAMPLE" in captured["messages"][1]["content"][0]["text"]


@pytest.mark.skipif(
    not pytest.importorskip("anchorplan.learn.model").torch_available(),
    reason="torch not installed",
)
def test_train_and_infer_roundtrip(monkeypatch):
    """Tiny end-to-end: save a synthetic example, train a few steps on
    CPU, run inference, and check the model finds the wall region."""
    import torch

    from anchorplan.learn import detect_walls_ml
    from anchorplan.learn import infer as infer_mod
    from anchorplan.learn import model as model_mod
    from anchorplan.learn.train import train

    # Keep it small: thin net, CPU, 64px tiles.
    monkeypatch.setattr(
        model_mod, "pick_device", lambda: torch.device("cpu")
    )

    w, h = 256, 256
    img = np.full((h, w), 255, np.uint8)
    cv2.line(img, (20, 128), (236, 128), 0, 4)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    walls = [{"x1": 20, "y1": 128, "x2": 236, "y2": 128}]
    save_example(buf.tobytes(), walls, [], None)

    ckpt = train(steps=40, tile=64, batch=4)
    assert ckpt.exists()

    mask = infer_mod.predict_wall_mask(buf.tobytes(), tile=64, overlap=8)
    on_wall = mask[126:131, 60:200].mean()
    off_wall = mask[20:60, 20:200].mean()
    assert on_wall > off_wall  # learned to prefer the wall band

    ml_walls, mask_png = detect_walls_ml(buf.tobytes())
    assert mask_png[:8] == b"\x89PNG\r\n\x1a\n"
