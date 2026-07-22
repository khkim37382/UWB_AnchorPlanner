"""ReportLab styles + palette for the PDF report.

Centralized so cover / body / table / heatmap captions all share the
same visual language. Matches the editor's color scheme where it makes
sense (blue tracking, red obstacle, gray walls).
"""
from __future__ import annotations

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch

# ---------- page setup ----------

PAGE_SIZE = letter
PAGE_W, PAGE_H = PAGE_SIZE
MARGIN_L = 0.7 * inch
MARGIN_R = 0.7 * inch
MARGIN_T = 0.8 * inch
MARGIN_B = 0.7 * inch
CONTENT_W = PAGE_W - MARGIN_L - MARGIN_R

# ---------- palette ----------

# Match the editor convention so the PDF and the live app are visually
# consistent.
COLOR_PRIMARY = colors.HexColor("#1a4f9c")  # selected/highlighted
COLOR_BODY = colors.HexColor("#222222")
COLOR_MUTED = colors.HexColor("#666666")
COLOR_PASS = colors.HexColor("#0a8a3b")
COLOR_FAIL = colors.HexColor("#d9534f")
COLOR_WARN = colors.HexColor("#d9a900")

COLOR_TRACKING = colors.HexColor("#2c7be5")
COLOR_OBSTACLE = colors.HexColor("#d9534f")
COLOR_WALL = colors.HexColor("#222222")
COLOR_WEAK_ZONE = colors.HexColor("#7a1b1b")


# ---------- paragraph styles ----------


def build_paragraph_styles() -> dict[str, ParagraphStyle]:
    """Construct and return the named paragraph styles used by pdf.py.

    Returns a dict keyed by short names (cover_title, h1, h2, body, ...).
    """
    base = getSampleStyleSheet()["BodyText"]
    return {
        "cover_title": ParagraphStyle(
            name="cover_title",
            parent=base,
            fontName="Helvetica-Bold",
            fontSize=28,
            leading=34,
            textColor=COLOR_PRIMARY,
            alignment=TA_CENTER,
            spaceAfter=12,
        ),
        "cover_subtitle": ParagraphStyle(
            name="cover_subtitle",
            parent=base,
            fontName="Helvetica",
            fontSize=14,
            leading=18,
            textColor=COLOR_MUTED,
            alignment=TA_CENTER,
            spaceAfter=24,
        ),
        "h1": ParagraphStyle(
            name="h1",
            parent=base,
            fontName="Helvetica-Bold",
            fontSize=18,
            leading=22,
            textColor=COLOR_PRIMARY,
            spaceBefore=12,
            spaceAfter=10,
            alignment=TA_LEFT,
        ),
        "h2": ParagraphStyle(
            name="h2",
            parent=base,
            fontName="Helvetica-Bold",
            fontSize=12,
            leading=15,
            textColor=COLOR_BODY,
            spaceBefore=10,
            spaceAfter=4,
        ),
        "body": ParagraphStyle(
            name="body",
            parent=base,
            fontName="Helvetica",
            fontSize=10,
            leading=13,
            textColor=COLOR_BODY,
            spaceAfter=4,
        ),
        "caption": ParagraphStyle(
            name="caption",
            parent=base,
            fontName="Helvetica-Oblique",
            fontSize=8.5,
            leading=11,
            textColor=COLOR_MUTED,
            spaceAfter=8,
        ),
        "mono": ParagraphStyle(
            name="mono",
            parent=base,
            fontName="Courier",
            fontSize=9,
            leading=12,
            textColor=COLOR_BODY,
        ),
        "pass": ParagraphStyle(
            name="pass",
            parent=base,
            fontName="Helvetica-Bold",
            fontSize=10,
            textColor=COLOR_PASS,
        ),
        "fail": ParagraphStyle(
            name="fail",
            parent=base,
            fontName="Helvetica-Bold",
            fontSize=10,
            textColor=COLOR_FAIL,
        ),
    }


# ---------- table cell styling helpers ----------


def header_row_style() -> list:
    """Return a partial TableStyle definition for header rows."""
    return [
        ("BACKGROUND", (0, 0), (-1, 0), COLOR_PRIMARY),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, 0), 9),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 6),
        ("TOPPADDING", (0, 0), (-1, 0), 6),
    ]


def body_row_style() -> list:
    return [
        ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 1), (-1, -1), 9),
        ("TEXTCOLOR", (0, 1), (-1, -1), COLOR_BODY),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f6f6f6")]),
        ("BOTTOMPADDING", (0, 1), (-1, -1), 4),
        ("TOPPADDING", (0, 1), (-1, -1), 4),
        ("LINEBELOW", (0, 1), (-1, -2), 0.5, colors.lightgrey),
    ]
