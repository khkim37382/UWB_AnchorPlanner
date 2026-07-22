"""Tests for the structural re-render (cv/simplify.py).

v2 semantics: structure = heavy strokes OR long straight runs. The
critical case is a real sheet where only the exterior wall is heavy and
every interior partition is drawn at text weight — thickness alone kept
just the shell, so thin-but-long must survive while short strokes
(text) and dashed lines (grid/centerlines) must die.
"""
from __future__ import annotations

import hashlib

import cv2
import numpy as np
import pytest

from anchorplan.cv import SimplifyParams, simplify_drawing


def _sheet(*, dark: bool = False) -> bytes:
    """A synthetic noisy sheet mirroring the real failure case:

    - heavy exterior wall (9 px)
    - THIN interior partition (2 px) — v1 erased this; v2 must keep it
    - text noise: rows of short 12 px strokes
    - dashed line over the plan: 15 px dashes (grid/centerline stand-in)
    - thin 45° diagonal line
    - bold-but-small speck (arrowhead stand-in)
    """
    W, H = 1600, 1100
    bg, ink = (255, 0) if not dark else (15, 240)
    img = np.full((H, W), bg, np.uint8)

    cv2.rectangle(img, (120, 120), (980, 760), ink, 9)  # heavy exterior
    cv2.line(img, (550, 120), (550, 760), ink, 2)  # thin partition

    # "Text": rows of short strokes, each 12 px long with gaps.
    for row in range(14):
        y = 170 + row * 40
        for x in range(1150, 1450, 20):
            cv2.line(img, (x, y), (x + 12, y), ink, 1)

    # Dashed line spanning the plan: 15 px dashes, 10 px gaps.
    for x in range(120, 980, 25):
        cv2.line(img, (x, 60), (x + 15, 60), ink, 1)

    cv2.line(img, (1050, 800), (1300, 1050), ink, 2)  # thin 45° diagonal
    cv2.rectangle(img, (1050, 150), (1060, 160), ink, -1)  # bold speck

    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def _decode(png: bytes) -> np.ndarray:
    arr = np.frombuffer(png, dtype=np.uint8)
    return cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)


@pytest.mark.parametrize("dark", [False, True])
def test_strict_keeps_thin_partitions_drops_noise(dark: bool):
    result = simplify_drawing(_sheet(dark=dark))
    strict = _decode(result.strict_png)
    # Output is always black-on-white at source dimensions.
    assert strict.shape == (1100, 1600)
    assert strict[5, 5] == 255
    # Heavy exterior wall survives (thickness pass).
    assert strict[120, 500] == 0
    # THIN partition survives (long-run pass) — the v1 failure case.
    assert strict[400, 550] == 0
    # Text strokes and the dashed line are gone.
    assert (strict[165:735:40, 1150:1465] == 255).all()
    assert (strict[60, 120:995] == 255).all()


def test_diagonal_thin_line_survives():
    result = simplify_drawing(_sheet())
    strict = _decode(result.strict_png)
    assert strict[925, 1175] == 0  # midpoint of the 45° line
    # With diagonals disabled it dies (thin + not axis-aligned).
    no_diag = simplify_drawing(
        _sheet(), SimplifyParams(include_diagonals=False)
    )
    assert _decode(no_diag.strict_png)[925, 1175] == 255


def test_bold_speck_removed_by_size_filter():
    result = simplify_drawing(_sheet())
    strict = _decode(result.strict_png)
    assert strict[155, 1055] == 255
    # Exterior + partition weld into one component; the diagonal is a
    # second. The speck would have been a third.
    assert result.n_components == 2


def test_softened_fades_text_keeps_it_legible():
    result = simplify_drawing(_sheet())
    softened = _decode(result.softened_png)
    # Structure pure black; background pure white.
    assert softened[400, 550] == 0
    assert softened[5, 5] == 255
    # Text strokes are faded — present, but clearly lighter than ink.
    v = int(softened[170, 1155])
    assert 150 < v < 250


def test_softened_normalizes_dark_blueprints():
    result = simplify_drawing(_sheet(dark=True))
    softened = _decode(result.softened_png)
    assert softened[5, 5] > 200
    assert softened[400, 550] == 0


def test_run_threshold_controls_dash_survival():
    """15 px dashes die at the default run length but survive a short
    one — the knob the UI presets turn."""
    loose = simplify_drawing(
        _sheet(),
        SimplifyParams(run_frac=0.0, run_min_px=10, min_blob_frac=0.0),
    )
    assert (_decode(loose.strict_png)[60, 130:140] == 0).any()
    strictd = simplify_drawing(_sheet())  # default run ≥ 20 px
    assert (_decode(strictd.strict_png)[60, 120:995] == 255).all()


def test_stats_reflect_kept_ink():
    result = simplify_drawing(_sheet())
    assert 0.0 < result.ink_kept_frac < 1.0
    assert result.stroke_px >= 4
    assert result.run_px >= 20
    assert (result.width, result.height) == (1600, 1100)


def test_blank_sheet_returns_empty_render():
    blank = np.full((800, 1000), 255, np.uint8)
    ok, buf = cv2.imencode(".png", blank)
    assert ok
    result = simplify_drawing(buf.tobytes())
    assert result.n_components == 0
    assert result.ink_kept_frac == 0.0
    assert (_decode(result.strict_png) == 255).all()


def test_bad_bytes_raise():
    with pytest.raises(ValueError, match="decode"):
        simplify_drawing(b"not an image")


def test_active_simplify_validates_blueprint_hash(monkeypatch):
    """Annotate-tab helper: stale renders (blueprint changed) drop out."""
    from anchorplan.app.tabs import annotate

    sheet = _sheet()
    entry = {
        "image_hash": hashlib.sha1(sheet).hexdigest(),
        "strict": b"s",
        "softened": b"f",
        "n_components": 1,
        "ink_kept_frac": 0.5,
    }
    ss = {annotate._SIMPLIFY_ACTIVE: entry}
    monkeypatch.setattr(annotate.st, "session_state", ss, raising=False)
    assert annotate._active_simplify(sheet) is entry
    # Different blueprint bytes → stale → dropped from session.
    assert annotate._active_simplify(b"other image bytes") is None
    assert annotate._SIMPLIFY_ACTIVE not in ss
