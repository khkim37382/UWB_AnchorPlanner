"""Run the trained wall-segmentation model on a blueprint.

The model predicts a wall-probability mask over the full sheet (tiled
with overlap, stitched by max). The mask is rendered black-on-white and
handed to the EXISTING Hough vectorizer (`cv/wall_detect.detect_walls`)
— the model's job is to produce a clean image where Hough can't miss,
not to invent a new vectorization path. Coordinates therefore map 1:1
to source pixels, same as every other detector.
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from anchorplan.learn.model import torch_available


def checkpoint_path() -> Path | None:
    """The trained checkpoint, or None if training hasn't happened."""
    from anchorplan.learn.train import checkpoint_file

    ckpt = checkpoint_file()
    return ckpt if ckpt.exists() else None


def checkpoint_meta() -> dict | None:
    """Training metadata stored in the checkpoint (no model load)."""
    ckpt = checkpoint_path()
    if ckpt is None or not torch_available():
        return None
    import torch

    try:
        payload = torch.load(ckpt, map_location="cpu", weights_only=True)
        return dict(payload.get("meta", {}))
    except Exception:
        return None


def predict_wall_mask(
    image_bytes: bytes, tile: int = 512, overlap: int = 64, threshold: float = 0.5
) -> np.ndarray:
    """Wall-probability mask thresholded to uint8 {0,255}, full sheet.

    Raises RuntimeError when torch or the checkpoint is missing —
    callers gate on checkpoint_path() first.
    """
    if not torch_available():
        raise RuntimeError("PyTorch is not installed (.venv/bin/pip install torch).")
    ckpt = checkpoint_path()
    if ckpt is None:
        raise RuntimeError("No trained model — train from the Teach panel first.")

    import torch

    from anchorplan.learn.model import build_unet, pick_device

    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    gray = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    if gray is None:
        raise ValueError("Could not decode image bytes — PNG/JPEG expected.")
    h, w = gray.shape

    device = pick_device()
    payload = torch.load(ckpt, map_location=device, weights_only=True)
    model = build_unet().to(device)
    model.load_state_dict(payload["state_dict"])
    model.eval()

    prob = np.zeros((h, w), np.float32)
    step = tile - overlap
    img = gray.astype(np.float32) / 255.0
    with torch.no_grad():
        for y0 in range(0, max(1, h - overlap), step):
            for x0 in range(0, max(1, w - overlap), step):
                y1, x1 = min(h, y0 + tile), min(w, x0 + tile)
                patch = img[y0:y1, x0:x1]
                ph, pw = patch.shape
                # Pad edge tiles up to the model-friendly size.
                pad = np.full((tile, tile), 1.0, np.float32)
                pad[:ph, :pw] = patch
                x = torch.from_numpy(pad[None, None]).to(device)
                p = torch.sigmoid(model(x))[0, 0].cpu().numpy()
                prob[y0:y1, x0:x1] = np.maximum(
                    prob[y0:y1, x0:x1], p[:ph, :pw]
                )
    return ((prob >= threshold) * 255).astype(np.uint8)


def detect_walls_ml(image_bytes: bytes):
    """Walls from the trained model, as the same ProposedWall list the
    classical pipeline returns. Returns (walls, mask_png_bytes)."""
    from anchorplan.cv.wall_detect import detect_walls

    mask = predict_wall_mask(image_bytes)
    h, w = mask.shape
    # Two cleanups before vectorizing, both resolution-scaled:
    # 1. Close — the prediction thins at corners and junctions (tile
    #    seams, low confidence where strokes meet); those few-px gaps
    #    shatter Hough into fragments and stop rectangles from closing.
    k = max(5, int(round(0.005 * max(h, w))))
    k += 1 - k % 2  # odd
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (k, k))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    # (A long-run opening to kill painted dashed lines was tried here
    # and reverted: the predicted strokes are thin and slightly wobbly,
    # so 1×L kernels broke real edges and rectangle closure regressed.
    # Dashed-line suppression belongs in the model — it disappears as
    # corrected sheets accumulate.)
    render = np.full(mask.shape, 255, np.uint8)
    render[mask > 0] = 0
    ok, buf = cv2.imencode(".png", render)
    if not ok:
        raise RuntimeError("Failed to encode predicted mask as PNG.")
    mask_png = buf.tobytes()
    return detect_walls(mask_png), mask_png
