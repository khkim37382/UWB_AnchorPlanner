"""Re-render a noisy blueprint as clean structural linework.

A real CAD sheet is mostly *not* structure: dimension strings, leader
arrows, hatching, centerlines, grid bubbles, and text annotations share
the frame with the walls. That noise hurts both detection paths — Hough
fires on every dimension line, and the vision LLM splits its attention
between geometry and decoration. This module rebuilds the drawing with
the noise removed, so detection runs on a synthetic clean print instead
of the raw sheet.

Structure is whatever passes EITHER of two morphological discriminators
(v1 used thickness alone and failed on real sheets, where only the
exterior wall is heavy and interior partitions are drawn at text
weight — thickness separates exterior from interior, not structure
from annotation):

  - **thickness** — open with a t×t ellipse keeps strokes ≥ t px thick:
    heavy 'cut' walls and columns, at any orientation.
  - **long straight runs** — open with 1×L / L×1 line kernels (plus
    optional 45° diagonals) keeps any stroke that runs straight for
    ≥ L px *regardless of weight*: thin interior partitions survive,
    while text strokes are short and die, and dashed linework (grid
    lines, centerlines, leaders) dies automatically because the gaps
    break the run.

Both are openings (erode+dilate), so survivors sit at their exact
original pixel positions — this is denoising by re-rendering, never by
redrawing (a generative-AI re-render was considered and rejected:
geometrically unfaithful, resolution-capped, nondeterministic). A
connected-component pass then drops surviving small blobs (bold
arrowheads, north roses, scale-bar dashes) that pass a stroke test but
are too small to be structure.

Known survivor: long *solid* dimension lines — straight runs are
indistinguishable from partitions without arrowhead analysis. They are
few (autocrop removes most), and downstream fusion copes with clean
straight extras far better than with text/hatching noise.

Two renders come back, because the two consumers need different things:

  - **strict** — pure black structure on white. For the classical CV
    path: Hough on a clean binary is dramatically more reliable.
  - **softened** — structure pure black, everything else faded to light
    gray. For the vision LLM: geometry pops, but dimension text and
    equipment labels stay legible — erasing them entirely would kill
    auto-scale (`scale_estimate` parses dimensions the model *reads*)
    and obstacle labelling.

Both renders keep the source dimensions, so detected coordinates map
1:1 back onto the original blueprint.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from anchorplan.cv.autocrop import _decode_gray, _odd


@dataclass
class SimplifyParams:
    """Tunable knobs for the structural re-render.

    Fractions are of the smaller image dimension so the same defaults
    work across render resolutions (mirrors AutoCropParams).
    """

    # Thickness pass: stroke-keep threshold as a fraction of min(H, W).
    # The default (~0.0016 ≈ 8 px at a 200-dpi ARCH-D render) matches
    # autocrop's base sweep value — it targets heavy 'cut' walls.
    thick_frac: float = 0.0016
    # Absolute floor for the thickness kernel (below this, thickness
    # carries no signal on small uploads).
    thick_min_px: int = 4
    # Long-run pass: minimum straight-run length as a fraction of
    # min(H, W). ~0.02 ≈ 60 px at 200 dpi — longer than any text stroke
    # or dash, shorter than the shortest partition worth keeping.
    run_frac: float = 0.02
    # Absolute floor for the run kernel.
    run_min_px: int = 20
    # Also test 45° diagonal runs. Slower (non-separable kernels) and
    # rarely needed on factory plans; near-but-not-exact 45° still fails.
    include_diagonals: bool = True
    # A surviving component whose bbox long side is shorter than this
    # fraction of min(H, W) is a speck (bold arrowhead, symbol, scale-bar
    # dash), not structure — drop it.
    min_blob_frac: float = 0.012
    # Softened render: how far non-structural ink fades toward white.
    # 0 keeps it as-is, 1 erases it. 0.85 leaves text legible to a
    # vision model while clearly subordinate to the black structure.
    fade: float = 0.85


@dataclass
class SimplifyResult:
    """The two clean renders plus stats for the review UI."""

    strict_png: bytes  # black structure on white — feed to CV/Hough
    softened_png: bytes  # structure black, annotation faded — feed to AI
    width: int
    height: int
    stroke_px: int  # thickness-pass kernel size actually used
    run_px: int  # long-run-pass kernel length actually used
    n_components: int  # structural blobs kept
    ink_kept_frac: float  # structure ink / total ink (0 → too aggressive)


def _binarize(gray: np.ndarray) -> tuple[np.ndarray, bool]:
    """Otsu binarize with strokes as 255 foreground.

    Same polarity-agnostic rule as autocrop (strokes are the minority
    class), but also reports whether the source was light-on-dark so the
    softened render can be normalized to dark-on-light.
    """
    _, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    # Majority foreground after thresholding = the background was light,
    # i.e. a normal dark-on-light sheet; flip so strokes become 255. A
    # light-on-dark "blueprint" export needs no flip — and is the
    # inverted-source case.
    flipped = float((otsu > 0).mean()) > 0.5
    if flipped:
        otsu = cv2.bitwise_not(otsu)
    return otsu, not flipped


def _long_runs(binary: np.ndarray, length: int, diagonals: bool) -> np.ndarray:
    """Strokes that run straight for ≥ `length` px, any weight.

    Dashed lines die here by construction: each dash is shorter than
    `length`, so the opening erases it.
    """
    k_h = cv2.getStructuringElement(cv2.MORPH_RECT, (length, 1))
    k_v = cv2.getStructuringElement(cv2.MORPH_RECT, (1, length))
    runs = cv2.bitwise_or(
        cv2.morphologyEx(binary, cv2.MORPH_OPEN, k_h),
        cv2.morphologyEx(binary, cv2.MORPH_OPEN, k_v),
    )
    if diagonals:
        eye = np.eye(length, dtype=np.uint8)
        runs = cv2.bitwise_or(
            runs,
            cv2.bitwise_or(
                cv2.morphologyEx(binary, cv2.MORPH_OPEN, eye),
                cv2.morphologyEx(binary, cv2.MORPH_OPEN, np.flipud(eye)),
            ),
        )
    return runs


def simplify_drawing(
    image_bytes: bytes, params: SimplifyParams | None = None
) -> SimplifyResult:
    """Re-render the blueprint with only structural strokes emphasized.

    Never fails on a structureless image — it returns a blank render
    with n_components == 0 / ink_kept_frac == 0 so the UI can warn and
    the user can lower the threshold. Raises ValueError only on
    undecodable bytes.
    """
    p = params or SimplifyParams()
    gray = _decode_gray(image_bytes)
    h_img, w_img = gray.shape[:2]
    short = min(h_img, w_img)

    binary, inverted = _binarize(gray)
    total_ink = int(binary.sum() // 255)

    # Pass 1 — thickness: heavy strokes at any orientation.
    t = max(p.thick_min_px, int(round(short * p.thick_frac)))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (_odd(t), _odd(t)))
    heavy = cv2.morphologyEx(binary, cv2.MORPH_OPEN, kernel)

    # Pass 2 — long straight runs: thin partitions at any weight.
    run = max(p.run_min_px, int(round(short * p.run_frac)))
    candidates = cv2.bitwise_or(
        heavy, _long_runs(binary, run, p.include_diagonals)
    )

    # Drop bold-but-small specks: structure is long (walls, columns in
    # context), specks are not.
    min_side = p.min_blob_frac * short
    structure = np.zeros_like(candidates)
    n_labels, labels, stats, _ = cv2.connectedComponentsWithStats(
        candidates, connectivity=8
    )
    n_kept = 0
    for i in range(1, n_labels):  # 0 is background
        _x, _y, w, h, _area = stats[i]
        if max(w, h) < min_side:
            continue
        structure[labels == i] = 255
        n_kept += 1

    kept_ink = int(structure.sum() // 255)

    # Strict: pure black structure on white.
    strict = np.full((h_img, w_img), 255, np.uint8)
    strict[structure > 0] = 0

    # Softened: dark-on-light normalized source with non-structural ink
    # faded toward white, structure forced pure black.
    norm = cv2.bitwise_not(gray) if inverted else gray
    faded = 255 - ((255 - norm.astype(np.float32)) * (1.0 - p.fade))
    softened = faded.clip(0, 255).astype(np.uint8)
    softened[structure > 0] = 0

    ok_s, buf_s = cv2.imencode(".png", strict)
    ok_f, buf_f = cv2.imencode(".png", softened)
    if not (ok_s and ok_f):
        raise ValueError("Failed to encode simplified render as PNG.")

    return SimplifyResult(
        strict_png=buf_s.tobytes(),
        softened_png=buf_f.tobytes(),
        width=w_img,
        height=h_img,
        stroke_px=t,
        run_px=run,
        n_components=n_kept,
        ink_kept_frac=(kept_ink / total_ink) if total_ink else 0.0,
    )
