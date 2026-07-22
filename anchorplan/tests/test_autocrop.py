"""Tests for floor-plan auto-crop (cv/autocrop.py)."""
from __future__ import annotations

import io

import cv2
import numpy as np
import pytest
from PIL import Image

from anchorplan.cv import CropBox, crop_to_png, detect_plan_region


def _sheet(*, dark: bool = False) -> bytes:
    """A synthetic CAD sheet: thick-walled building block + a thin-stroke
    text panel in a corner, inside a thin page frame.

    Mirrors the real discriminator — the building uses heavy strokes, the
    panel and frame are thin — so detection should land on the building.
    """
    W, H = 1600, 1100
    bg, ink = (255, 0) if not dark else (15, 240)
    img = np.full((H, W), bg, np.uint8)

    # Thin page frame near the edges.
    cv2.rectangle(img, (20, 20), (W - 20, H - 20), ink, 1)

    # Building footprint — thick exterior walls + a couple of partitions.
    cv2.rectangle(img, (120, 120), (980, 760), ink, 9)
    cv2.line(img, (550, 120), (550, 760), ink, 9)
    cv2.rectangle(img, (220, 230), (460, 470), ink, 9)

    # Right-side legend/notes panel: thin box + thin "text" rules.
    cv2.rectangle(img, (1120, 120), (1500, 760), ink, 1)
    for i in range(14):
        y = 170 + i * 40
        cv2.line(img, (1150, y), (1470, y), ink, 1)

    # Bottom title-block strip: thin rules.
    for i in range(6):
        x = 120 + i * 230
        cv2.rectangle(img, (x, 860), (x + 210, 1010), ink, 1)

    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def _png_size(b: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(b)) as im:
        return im.size


@pytest.mark.parametrize("dark", [False, True])
def test_detects_building_excludes_panels(dark: bool):
    box = detect_plan_region(_sheet(dark=dark))
    assert box is not None
    # Building drawn at x∈[120,980], y∈[120,760] (+ small margin). The crop
    # must cover it and must stop well left of the right panel (x≥1120) and
    # above the bottom strip (y≥860).
    assert box.x <= 130 and box.y <= 130
    assert 980 <= box.x + box.w <= 1100
    assert 760 <= box.y + box.h <= 850


def test_crop_to_png_roundtrips():
    sheet = _sheet()
    box = detect_plan_region(sheet)
    cropped = crop_to_png(sheet, box)
    assert cropped[:8] == b"\x89PNG\r\n\x1a\n"
    cw, ch = _png_size(cropped)
    assert (cw, ch) == (box.w, box.h)


def test_blank_sheet_returns_none():
    blank = np.full((800, 1000), 255, np.uint8)
    ok, buf = cv2.imencode(".png", blank)
    assert ok
    assert detect_plan_region(buf.tobytes()) is None


def test_crop_clamps_out_of_bounds_box():
    sheet = _sheet()
    w, h = _png_size(sheet)
    # A box overhanging the right/bottom edges should clamp, not error.
    cropped = crop_to_png(sheet, CropBox(x=w - 50, y=h - 50, w=500, h=500))
    assert _png_size(cropped) == (50, 50)


def test_degenerate_box_raises():
    sheet = _sheet()
    with pytest.raises(ValueError, match="Degenerate"):
        crop_to_png(sheet, CropBox(x=10, y=10, w=0, h=0))


def test_bad_bytes_raise():
    with pytest.raises(ValueError, match="decode"):
        detect_plan_region(b"not an image")
    with pytest.raises(ValueError, match="decode"):
        crop_to_png(b"not an image", CropBox(0, 0, 10, 10))
