"""Rasterize a CAD-exported PDF blueprint into PNG bytes.

The rest of the stack — the editor background, `_editor_dims` (PIL), and
the CV pipeline (`cv2.imdecode`) — all expect raster bytes. A browser
`<img>` / Konva image can't render a PDF either. So we render page 1 of
an uploaded PDF to a PNG up front and store *that*; everything downstream
stays unchanged and never has to know the source was a PDF.

Targets clean, vector CAD exports (crisp lines, real text) — exactly the
input the CV module is tuned for. Scanned / photographed PDFs are still
the deferred hard case (they'd need de-skew + homography first).
"""
from __future__ import annotations

import fitz  # PyMuPDF

# 200 dpi gives enough line/label resolution for Hough + OCR on a typical
# ARCH-D sheet without producing an unwieldy bitmap. Matches the density
# the wall-detector defaults were tuned against.
DEFAULT_DPI = 200


def render_pdf_to_png(
    pdf_bytes: bytes, *, dpi: int = DEFAULT_DPI, page_index: int = 0
) -> bytes:
    """Render one page of a PDF to PNG bytes.

    Parameters
    ----------
    pdf_bytes
        Raw bytes of the uploaded PDF.
    dpi
        Render resolution. Higher = sharper lines/labels but larger image.
    page_index
        Zero-based page to render (blueprints are single-sheet; default 0).

    Raises
    ------
    ValueError
        If the bytes aren't a readable PDF or the page index is out of range.
    """
    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:  # PyMuPDF raises a variety of low-level errors
        raise ValueError(f"Could not open PDF: {exc}") from exc

    try:
        if doc.page_count == 0:
            raise ValueError("PDF has no pages.")
        if not 0 <= page_index < doc.page_count:
            raise ValueError(
                f"Page index {page_index} out of range "
                f"(PDF has {doc.page_count} page(s))."
            )
        page = doc.load_page(page_index)
        # `dpi=` on get_pixmap (PyMuPDF >=1.19) sets the render matrix for us.
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        return pix.tobytes("png")
    finally:
        doc.close()


def pdf_page_count(pdf_bytes: bytes) -> int:
    """Number of pages in the PDF (for surfacing multi-page sheets to the UI)."""
    try:
        with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
            return doc.page_count
    except Exception as exc:
        raise ValueError(f"Could not open PDF: {exc}") from exc
