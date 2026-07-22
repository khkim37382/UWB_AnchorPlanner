"""Turn corrected vector annotations into segmentation targets."""
from __future__ import annotations

import cv2
import numpy as np


def obstacle_outline_mask(
    obstacles: list[dict], width: int, height: int, thickness: int = 7
) -> np.ndarray:
    """Rasterize obstacle polygon OUTLINES into a uint8 {0,255} mask.

    Used as negative supervision: a machine's drawn outline looks
    exactly like a wall, and with walls-only targets the model happily
    paints it. Weighting these pixels as emphasized background in the
    loss teaches "this particular ink is NOT a wall" — the distinction
    the user's corrections encode.
    """
    mask = np.zeros((height, width), np.uint8)
    for o in obstacles:
        try:
            pts = np.array(
                [[int(round(float(x))), int(round(float(y)))]
                 for x, y in o["polygon"]],
                np.int32,
            )
        except (KeyError, TypeError, ValueError):
            continue
        if len(pts) >= 3:
            cv2.polylines(mask, [pts], True, 255, thickness)
    return mask


def wall_mask(
    walls: list[dict], width: int, height: int, thickness: int = 5
) -> np.ndarray:
    """Rasterize wall segments into a uint8 {0,255} mask.

    `thickness` widens the 1-px vector line so the target tolerates the
    ±1–2 px slop between where the user drew and where the ink is — a
    hairline target makes the loss punish near-perfect predictions.
    """
    mask = np.zeros((height, width), np.uint8)
    for w in walls:
        try:
            p1 = (int(round(float(w["x1"]))), int(round(float(w["y1"]))))
            p2 = (int(round(float(w["x2"]))), int(round(float(w["y2"]))))
        except (KeyError, TypeError, ValueError):
            continue
        cv2.line(mask, p1, p2, 255, thickness)
    return mask
