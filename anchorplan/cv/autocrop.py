"""Auto-crop a full CAD drawing sheet down to the floor-plan region.

A CAD-exported sheet (like an ARCH-D general arrangement) is mostly *not*
floor plan: a title block, legend/key, orientation rose, area schedule,
abbreviations, and a notes column wrap the plan on the right and bottom.
Fed whole to the wall/rect/OCR pipeline, those panels produce junk walls
and bogus labels. This module finds the bounding box of the actual plan
so the user can crop to it before detection.

The discriminating signal is **stroke thickness**. A floor plan's exterior
"cut" walls are drawn as heavy lines; panel text, table rules, and legend
box borders are thin. Connected-components on the raw drawing fails — the
plan, grid bubbles, dimension strings, and panels are geometrically
interleaved and all bridge into one sheet-spanning blob. Keeping only the
heavy strokes isolates the building footprint as its own component.

Heuristic (clean vector sheets only — the same class the CV stack targets):
  1. binarize (Otsu, polarity-agnostic so dark "blueprint" exports work)
  2. morphological-open with an N-px kernel → keep only strokes ≥ N thick
     (drops thin text / table rules / panel borders, keeps cut walls)
  3. close to coalesce the surviving wall strokes into a solid footprint
  4. connected components → drop the page frame (spans the whole sheet)
     and tiny specks; the largest remaining blob is the building footprint

The thickness N is swept across a few resolution-scaled values and the
largest *plausible* blob (area within [min_area_frac, max_area_frac] of the
sheet) is taken — so the same call adapts to different render DPIs. This is
a *proposal*: the annotate tab previews the crop and the user accepts or
skips it, mirroring the accept/reject flow for detected walls. Returns None
(→ use the full sheet) when nothing plausible is found, so the failure mode
is safe. Scanned / photographed sheets remain the deferred hard case.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass
class CropBox:
    """An axis-aligned crop region in image-pixel coordinates."""

    x: int
    y: int
    w: int
    h: int

    @property
    def area(self) -> int:
        return self.w * self.h

    def as_tuple(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.w, self.h)


@dataclass
class AutoCropParams:
    """Tunable knobs for plan-region detection.

    Fractions are of the smaller image dimension so the same defaults work
    across render resolutions.
    """

    # Stroke-thickness sweep, as fractions of min(H, W). Each value opens
    # the binary with an N-px kernel to keep only strokes that thick. The
    # base (~0.0016 ≈ 8 px at a 200-dpi ARCH-D render) targets cut walls;
    # the larger multiples fall back to heavier-only strokes if thinner
    # ones leave the plan bridged to the panels.
    thick_fracs: tuple[float, ...] = (0.0016, 0.0021, 0.0027, 0.0035)
    # Absolute floor for the open kernel so it still discriminates on small
    # uploads (below this, thickness carries no signal).
    thick_min_px: int = 5
    # Closing kernel as a fraction of min(H, W) — coalesces the surviving
    # wall strokes into one footprint blob.
    close_frac: float = 0.02
    # A component spanning ≥ this fraction of BOTH dimensions is the page
    # frame (or frame-bridged content) and is skipped.
    frame_frac: float = 0.95
    # A blob is a plausible plan only if its bbox area is within this
    # fraction range of the sheet (too small = a panel; too big = frame).
    min_area_frac: float = 0.1
    max_area_frac: float = 0.9
    # Padding added around the detected region, as a fraction of min(H, W).
    margin_frac: float = 0.01


def _decode_gray(image_bytes: bytes) -> np.ndarray:
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise ValueError("Could not decode image bytes — expected PNG/JPEG.")
    return img


def _odd(n: int) -> int:
    n = max(1, int(n))
    return n if n % 2 == 1 else n + 1


def _binarize_lines(gray: np.ndarray) -> np.ndarray:
    """Otsu binarize with the line strokes as 255 foreground.

    Polarity-agnostic: handles both dark-ink-on-white paper sheets and
    light-lines-on-dark "blueprint" exports. The drawing strokes are always
    the minority of pixels, so we pick whichever polarity makes foreground
    the minority class.
    """
    _, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    if float((otsu > 0).mean()) > 0.5:
        otsu = cv2.bitwise_not(otsu)
    return otsu


def detect_plan_region(
    image_bytes: bytes, params: AutoCropParams | None = None
) -> CropBox | None:
    """Find the floor-plan bounding box on a CAD sheet.

    Returns None if no plausible region is found (caller should fall back
    to the full image).
    """
    p = params or AutoCropParams()
    gray = _decode_gray(image_bytes)
    h_img, w_img = gray.shape[:2]
    short = min(h_img, w_img)
    page_area = float(w_img * h_img)

    # Line strokes → 255 foreground (polarity-agnostic).
    binary = _binarize_lines(gray)

    close_k = _odd(round(short * p.close_frac))
    close_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (close_k, close_k))

    # Sweep stroke thickness; keep the largest plausible footprint found.
    best: CropBox | None = None
    for frac in p.thick_fracs:
        t = max(p.thick_min_px, int(round(short * frac)))
        thick_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (t, t))
        # Open: keep only strokes ≥ t px thick (drops thin text / rules).
        thick = cv2.morphologyEx(binary, cv2.MORPH_OPEN, thick_kernel)
        closed = cv2.morphologyEx(thick, cv2.MORPH_CLOSE, close_kernel)

        n_labels, _, stats, _ = cv2.connectedComponentsWithStats(
            closed, connectivity=8
        )
        for i in range(1, n_labels):  # 0 is background
            x, y, w, h, _area = stats[i]
            # Skip the page frame (or any frame-bridged sheet-spanning blob).
            if w >= p.frame_frac * w_img and h >= p.frame_frac * h_img:
                continue
            bbox_area = w * h
            frac_area = bbox_area / page_area
            if not (p.min_area_frac <= frac_area <= p.max_area_frac):
                continue
            if best is None or bbox_area > best.area:
                best = CropBox(int(x), int(y), int(w), int(h))

    if best is None:
        return None

    # Pad and clamp to the image.
    margin = int(round(short * p.margin_frac))
    x0 = max(0, best.x - margin)
    y0 = max(0, best.y - margin)
    x1 = min(w_img, best.x + best.w + margin)
    y1 = min(h_img, best.y + best.h + margin)
    return CropBox(x0, y0, x1 - x0, y1 - y0)


def crop_to_png(image_bytes: bytes, box: CropBox) -> bytes:
    """Crop the image to `box` and re-encode as PNG bytes.

    Decodes in colour so a cropped colour blueprint stays colour. Raises
    ValueError on undecodable input or a degenerate / out-of-bounds box.
    """
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_UNCHANGED)
    if img is None:
        raise ValueError("Could not decode image bytes — expected PNG/JPEG.")
    h_img, w_img = img.shape[:2]
    x0 = max(0, box.x)
    y0 = max(0, box.y)
    x1 = min(w_img, box.x + box.w)
    y1 = min(h_img, box.y + box.h)
    if x1 <= x0 or y1 <= y0:
        raise ValueError(f"Degenerate crop box {box.as_tuple()} for {w_img}×{h_img} image.")
    cropped = img[y0:y1, x0:x1]
    ok, buf = cv2.imencode(".png", cropped)
    if not ok:
        raise ValueError("Failed to encode cropped image as PNG.")
    return buf.tobytes()
