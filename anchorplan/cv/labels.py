"""OCR-based classification of detected rectangles.

For each `ProposedRectangle` we crop its bounding box from the source
blueprint and pass it to pytesseract. The resulting text (often a single
label like "Machine" or "Office") gets mapped to an ObjectType via a
small keyword table.

The OCR call gracefully degrades:
  - pytesseract not installed → returns ("obstacle", "metal", "")
  - tesseract binary missing → same
  - empty/illegible label → ("obstacle", "metal", "")

Material defaults follow the keyword too — Machines and Racks are metal;
Offices/Storage are drywall rooms.
"""
from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Literal

import numpy as np

from anchorplan.cv.rect_detect import ProposedRectangle

ObjectType = Literal["wall", "machine", "rack", "column", "room", "obstacle", "unknown"]


@dataclass
class Classification:
    object_type: ObjectType
    material_id: str
    label_text: str  # raw OCR output, for debugging


# Keyword → (ObjectType, default material). Order matters: longer / more
# specific keywords first so "rack" doesn't match inside "racks", and so
# material-flow areas ("raw material storage") win over the bare "storage"
# → room rule. All matching is case-insensitive against the OCR output.
# Offline mirror of label_llm's prompt; the LLM verdict takes precedence
# when a key is configured, this is the no-network fallback.
_KEYWORDS: list[tuple[str, ObjectType, str]] = [
    # material-flow / racking areas → obstacle (rack)
    ("pallet", "rack", "metal"),
    ("raw material", "rack", "metal"),
    ("finished goods", "rack", "metal"),
    ("staging", "rack", "metal"),
    ("wip", "rack", "metal"),
    ("rack", "rack", "metal"),
    ("shelf", "rack", "metal"),
    # production equipment / process cells → obstacle (machine)
    ("assembly", "machine", "metal"),
    ("moulding", "machine", "metal"),
    ("molding", "machine", "metal"),
    ("conveyor", "machine", "metal"),
    ("press", "machine", "metal"),
    ("lathe", "machine", "metal"),
    ("machine", "machine", "metal"),
    # enclosed rooms → keep boundary as walls
    ("conference", "room", "drywall"),
    ("restroom", "room", "drywall"),
    ("reception", "room", "drywall"),
    ("lobby", "room", "drywall"),
    ("locker", "room", "drywall"),
    ("break", "room", "drywall"),
    ("storage", "room", "drywall"),
    ("office", "room", "drywall"),
    ("room", "room", "drywall"),
    # structure
    ("column", "column", "concrete"),
    ("pillar", "column", "concrete"),
]


def _decode_image(image_bytes: bytes) -> np.ndarray | None:
    try:
        import cv2

        arr = np.frombuffer(image_bytes, dtype=np.uint8)
        return cv2.imdecode(arr, cv2.IMREAD_COLOR)
    except Exception:
        return None


def _ocr_text(crop: np.ndarray) -> str:
    """Run pytesseract on a numpy image crop; return cleaned text. Empty
    string on any failure (missing dep, binary, illegible).

    Upscales small crops (≤ 200 px on the shorter side) by 3× — tesseract
    works much better on bigger glyphs, and CAD blueprint labels are
    typically small relative to the image.
    """
    try:
        import cv2
        import pytesseract
    except ImportError:
        return ""
    try:
        # Upscale small crops
        h, w = crop.shape[:2]
        if min(h, w) < 200:
            scale = 3
            crop = cv2.resize(
                crop, (w * scale, h * scale), interpolation=cv2.INTER_CUBIC
            )
        # Light denoise + threshold to improve OCR on stylized CAD fonts.
        gray = (
            cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
            if crop.ndim == 3
            else crop
        )
        # PSM 7: single line of text. Most blueprint labels are single words.
        text = pytesseract.image_to_string(gray, config="--psm 7")
        return text.strip()
    except Exception:
        return ""


def _classify_text(text: str) -> Classification:
    low = text.lower()
    for keyword, obj_type, material in _KEYWORDS:
        if keyword in low:
            return Classification(
                object_type=obj_type, material_id=material, label_text=text
            )
    # No keyword match — fall back to a generic metal obstacle (most CAD
    # rectangles on a factory floor ARE machines/racks).
    return Classification(
        object_type="obstacle", material_id="metal", label_text=text
    )


def classify_rectangle(
    image_bytes: bytes,
    rect: ProposedRectangle,
    *,
    crop_padding_px: int = 6,
) -> Classification:
    """Crop the rectangle from the blueprint and classify it via OCR.

    `crop_padding_px` shrinks the crop slightly from the bbox so the
    rectangle's outline strokes don't confuse OCR.
    """
    img = _decode_image(image_bytes)
    if img is None:
        return Classification(object_type="obstacle", material_id="metal", label_text="")

    h, w = img.shape[:2]
    x0 = max(0, int(rect.bbox[0]) + crop_padding_px)
    y0 = max(0, int(rect.bbox[1]) + crop_padding_px)
    x1 = min(w, int(rect.bbox[2]) - crop_padding_px)
    y1 = min(h, int(rect.bbox[3]) - crop_padding_px)
    if x1 <= x0 or y1 <= y0:
        return Classification(object_type="obstacle", material_id="metal", label_text="")
    crop = img[y0:y1, x0:x1]
    return _classify_text(_ocr_text(crop))
