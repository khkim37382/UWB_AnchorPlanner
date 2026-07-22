"""Train the wall-segmentation U-Net on the corrected-example dataset.

Run as a module (the Teach panel launches this in a subprocess so the
app stays responsive):

    .venv/bin/python -m anchorplan.learn.train [--steps 600] [--tile 384]

Strategy for a small dataset: random tile crops biased toward tiles
that contain wall pixels, with heavy augmentation (flips, 90° rotations,
brightness/contrast jitter, polarity inversion, Gaussian noise) so a
handful of sheets behaves like thousands of tiles. Loss = BCE + Dice
(wall pixels are ~1% of the image; BCE alone collapses to all-
background). Checkpoint + progress log land in the dataset dir.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np

from anchorplan.learn.dataset import dataset_dir, list_examples, load_example
from anchorplan.learn.rasterize import obstacle_outline_mask, wall_mask


def checkpoint_file() -> Path:
    return dataset_dir() / "wall_unet.pt"


def log_file() -> Path:
    return dataset_dir() / "train_log.txt"


def _log(msg: str) -> None:
    line = f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with log_file().open("a") as f:
        f.write(line + "\n")


def _load_pairs() -> list[tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """(grayscale image, wall mask, negative mask) per example.

    The negative mask marks obstacle OUTLINES — ink that looks exactly
    like a wall but isn't one. Those pixels get extra background weight
    in the loss so the model learns the wall/obstacle distinction the
    corrections encode, instead of painting every box on the sheet.
    Pixels that are both wall and obstacle edge (a machine against a
    wall) stay wall.
    """
    pairs = []
    for ex in list_examples():
        if ex.n_walls == 0:
            continue
        img_bytes, ann = load_example(ex.example_id)
        arr = np.frombuffer(img_bytes, dtype=np.uint8)
        gray = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
        if gray is None:
            continue
        mask = wall_mask(ann["walls"], ann["width"], ann["height"])
        neg = obstacle_outline_mask(
            ann.get("obstacles") or [], ann["width"], ann["height"]
        )
        neg[mask > 0] = 0
        pairs.append((gray, mask, neg))
    return pairs


def _sample_tile(
    gray: np.ndarray,
    mask: np.ndarray,
    neg: np.ndarray,
    tile: int,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Random tile crop, retrying a few times for one that contains
    walls (most of a sheet is background)."""
    h, w = gray.shape
    pad_h, pad_w = max(0, tile - h), max(0, tile - w)
    if pad_h or pad_w:
        gray = cv2.copyMakeBorder(
            gray, 0, pad_h, 0, pad_w, cv2.BORDER_CONSTANT, value=255
        )
        mask = cv2.copyMakeBorder(
            mask, 0, pad_h, 0, pad_w, cv2.BORDER_CONSTANT, value=0
        )
        neg = cv2.copyMakeBorder(
            neg, 0, pad_h, 0, pad_w, cv2.BORDER_CONSTANT, value=0
        )
        h, w = gray.shape
    for _ in range(8):
        x = int(rng.integers(0, w - tile + 1))
        y = int(rng.integers(0, h - tile + 1))
        m = mask[y : y + tile, x : x + tile]
        if m.any():
            break
    return (
        gray[y : y + tile, x : x + tile],
        m,
        neg[y : y + tile, x : x + tile],
    )


def _augment(
    img: np.ndarray,
    msk: np.ndarray,
    neg: np.ndarray,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    k = int(rng.integers(0, 4))
    if k:
        img, msk, neg = np.rot90(img, k), np.rot90(msk, k), np.rot90(neg, k)
    if rng.random() < 0.5:
        img, msk, neg = np.fliplr(img), np.fliplr(msk), np.fliplr(neg)
    img = img.astype(np.float32) / 255.0
    if rng.random() < 0.15:
        img = 1.0 - img  # dark "blueprint" polarity
    img = img * float(rng.uniform(0.85, 1.15)) + float(rng.uniform(-0.08, 0.08))
    img = img + rng.normal(0, 0.02, img.shape).astype(np.float32)
    return (
        img.clip(0, 1),
        (msk > 0).astype(np.float32),
        (neg > 0).astype(np.float32),
    )


def _make_batch(pairs, tile: int, batch: int, rng: np.random.Generator):
    import torch

    xs, ys, ns = [], [], []
    for _ in range(batch):
        gray, mask, neg = pairs[int(rng.integers(0, len(pairs)))]
        timg, tmsk, tneg = _sample_tile(gray, mask, neg, tile, rng)
        aimg, amsk, aneg = _augment(timg, tmsk, tneg, rng)
        xs.append(aimg.copy())
        ys.append(amsk.copy())
        ns.append(aneg.copy())
    x = torch.from_numpy(np.stack(xs)[:, None, :, :])
    y = torch.from_numpy(np.stack(ys)[:, None, :, :])
    n = torch.from_numpy(np.stack(ns)[:, None, :, :])
    return x, y, n


def _dice_loss(logits, target, eps: float = 1.0):
    import torch

    prob = torch.sigmoid(logits)
    num = 2 * (prob * target).sum() + eps
    den = prob.sum() + target.sum() + eps
    return 1 - num / den


def train(steps: int = 600, tile: int = 384, batch: int = 8, seed: int = 0) -> Path:
    """Train and write the checkpoint. Returns the checkpoint path."""
    import torch

    from anchorplan.learn.model import build_unet, pick_device

    pairs = _load_pairs()
    if not pairs:
        raise SystemExit(
            "No training examples with walls — save corrected sheets from "
            "the Annotate tab's Teach panel first."
        )
    device = pick_device()
    _log(
        f"training on {len(pairs)} example sheet(s), {steps} steps, "
        f"tile {tile}px, device {device.type}"
    )

    rng = np.random.default_rng(seed)
    torch.manual_seed(seed)
    model = build_unet().to(device)
    opt = torch.optim.Adam(model.parameters(), lr=1e-3)

    model.train()
    t0 = time.time()
    ema = None
    for step in range(1, steps + 1):
        x, y, n = _make_batch(pairs, tile, batch, rng)
        x, y, n = x.to(device), y.to(device), n.to(device)
        opt.zero_grad()
        logits = model(x)
        # Obstacle outlines are wall-lookalike ink labeled background —
        # the pixels that teach the wall/obstacle distinction. Weight
        # them 5× so the model can't cheaply paint every box as wall.
        weights = 1.0 + 4.0 * n
        loss = (
            torch.nn.functional.binary_cross_entropy_with_logits(
                logits, y, weight=weights
            )
            + _dice_loss(logits, y)
        )
        loss.backward()
        opt.step()
        val = float(loss.detach())
        ema = val if ema is None else 0.95 * ema + 0.05 * val
        if step % 25 == 0 or step == steps:
            _log(f"step {step}/{steps}  loss {ema:.4f}  ({time.time()-t0:.0f}s)")

    ckpt = checkpoint_file()
    torch.save(
        {
            "state_dict": model.state_dict(),
            "meta": {
                "n_examples": len(pairs),
                "steps": steps,
                "tile": tile,
                "final_loss": ema,
                "trained_at": datetime.now(timezone.utc).isoformat(),
            },
        },
        ckpt,
    )
    _log(f"saved checkpoint → {ckpt}")
    return ckpt


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--steps", type=int, default=600)
    ap.add_argument("--tile", type=int, default=384)
    ap.add_argument("--batch", type=int, default=8)
    args = ap.parse_args()
    try:
        train(steps=args.steps, tile=args.tile, batch=args.batch)
    except Exception as e:  # log to the file the UI tails, then re-raise
        _log(f"TRAINING FAILED: {e}")
        raise


if __name__ == "__main__":
    sys.exit(main())
