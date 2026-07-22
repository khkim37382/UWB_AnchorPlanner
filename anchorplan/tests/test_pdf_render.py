"""Tests for PDF blueprint rasterization (cv/pdf_render.py)."""
from __future__ import annotations

import io

import fitz
import pytest
from PIL import Image

from anchorplan.cv import detect_walls, pdf_page_count, render_pdf_to_png


def _make_pdf(n_pages: int = 1, *, width: float = 600, height: float = 400) -> bytes:
    """A minimal vector PDF with a rectangle drawn on the first page."""
    doc = fitz.open()
    for i in range(n_pages):
        page = doc.new_page(width=width, height=height)
        if i == 0:
            # A clean rectangle → four wall edges once rasterized.
            page.draw_rect(
                fitz.Rect(80, 80, width - 80, height - 80),
                color=(0, 0, 0),
                width=3,
            )
    data = doc.tobytes()
    doc.close()
    return data


def test_render_produces_valid_png():
    png = render_pdf_to_png(_make_pdf(), dpi=150)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    with Image.open(io.BytesIO(png)) as img:
        assert img.format == "PNG"
        # 600x400 pt at 150 dpi ≈ 1250x833 px (72 pt/in).
        assert img.size[0] > 1000 and img.size[1] > 700


def test_dpi_scales_output():
    small = render_pdf_to_png(_make_pdf(), dpi=72)
    big = render_pdf_to_png(_make_pdf(), dpi=200)
    with Image.open(io.BytesIO(small)) as a, Image.open(io.BytesIO(big)) as b:
        assert b.size[0] > a.size[0]


def test_page_count():
    assert pdf_page_count(_make_pdf(n_pages=1)) == 1
    assert pdf_page_count(_make_pdf(n_pages=3)) == 3


def test_page_index_out_of_range():
    with pytest.raises(ValueError, match="out of range"):
        render_pdf_to_png(_make_pdf(n_pages=1), page_index=5)


def test_invalid_bytes_raises_value_error():
    with pytest.raises(ValueError, match="Could not open PDF"):
        render_pdf_to_png(b"not a pdf at all")
    with pytest.raises(ValueError, match="Could not open PDF"):
        pdf_page_count(b"not a pdf at all")


def test_rendered_png_flows_into_wall_detection():
    """The rasterized output is consumable by the CV pipeline."""
    png = render_pdf_to_png(_make_pdf(), dpi=150)
    walls = detect_walls(png, params=None)
    # The drawn rectangle's edges should yield at least a couple of segments.
    assert len(walls) >= 2
