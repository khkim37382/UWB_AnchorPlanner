"""Persistent store of corrected training examples.

One example = the blueprint image + the user's corrected annotations in
SOURCE-IMAGE pixel coordinates (walls as segments, obstacles as typed
polygons, the tracking zone). Examples are keyed by the image's sha1 so
re-saving an improved correction of the same sheet overwrites rather
than duplicates.

Layout (default `~/.anchorplan/dataset/`, override via
ANCHORPLAN_DATASET_DIR — user-level, not project-level, so corrections
accumulate across projects):

    <id>/image.png
    <id>/annotations.json

`find_exemplar` picks the most similar prior example by average-hash
distance — used to inject a worked example into the vision-LLM prompt.
The same sheet (identical hash) is a valid exemplar: re-detecting a
sheet you already corrected *should* reproduce the correction.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np


@dataclass
class TrainingExample:
    """Metadata for one saved example (image loaded separately)."""

    example_id: str
    width: int
    height: int
    n_walls: int
    n_obstacles: int
    saved_at: str
    name: str = ""


def dataset_dir() -> Path:
    root = os.environ.get("ANCHORPLAN_DATASET_DIR", "")
    path = Path(root) if root else Path.home() / ".anchorplan" / "dataset"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _image_id(image_bytes: bytes) -> str:
    return hashlib.sha1(image_bytes).hexdigest()[:12]


def _decode_size(image_bytes: bytes) -> tuple[int, int]:
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise ValueError("Could not decode image bytes — PNG/JPEG expected.")
    h, w = img.shape[:2]
    return w, h


def save_example(
    image_bytes: bytes,
    walls: list[dict],
    obstacles: list[dict],
    zone: list[list[float]] | None,
    name: str = "",
) -> str:
    """Persist a corrected sheet. Coordinates must be source-image px:
    walls [{x1,y1,x2,y2}], obstacles [{polygon: [[x,y],...], type,
    label}], zone [[x,y],...] or None. Returns the example id."""
    w, h = _decode_size(image_bytes)
    ex_id = _image_id(image_bytes)
    ex_dir = dataset_dir() / ex_id
    ex_dir.mkdir(parents=True, exist_ok=True)
    (ex_dir / "image.png").write_bytes(image_bytes)
    (ex_dir / "annotations.json").write_text(
        json.dumps(
            {
                "width": w,
                "height": h,
                "walls": walls,
                "obstacles": obstacles,
                "tracking_zone": zone,
                "name": name,
                "saved_at": datetime.now(timezone.utc).isoformat(),
            },
            indent=1,
        )
    )
    return ex_id


def load_example(example_id: str) -> tuple[bytes, dict]:
    ex_dir = dataset_dir() / example_id
    image = (ex_dir / "image.png").read_bytes()
    ann = json.loads((ex_dir / "annotations.json").read_text())
    return image, ann


def delete_example(example_id: str) -> None:
    ex_dir = dataset_dir() / example_id
    for f in ("image.png", "annotations.json"):
        (ex_dir / f).unlink(missing_ok=True)
    if ex_dir.is_dir() and not any(ex_dir.iterdir()):
        ex_dir.rmdir()


def list_examples() -> list[TrainingExample]:
    out: list[TrainingExample] = []
    for ex_dir in sorted(dataset_dir().iterdir()):
        ann_path = ex_dir / "annotations.json"
        if not (ex_dir.is_dir() and ann_path.exists()):
            continue
        try:
            ann = json.loads(ann_path.read_text())
        except (ValueError, OSError):
            continue
        out.append(
            TrainingExample(
                example_id=ex_dir.name,
                width=int(ann.get("width", 0)),
                height=int(ann.get("height", 0)),
                n_walls=len(ann.get("walls") or []),
                n_obstacles=len(ann.get("obstacles") or []),
                saved_at=str(ann.get("saved_at", "")),
                name=str(ann.get("name", "")),
            )
        )
    return out


# ---------------------------------------------------------------- similarity


def _ahash(image_bytes: bytes, size: int = 16) -> np.ndarray | None:
    """Average hash: downscale to size×size, threshold at the mean.
    Robust to resolution/compression, cheap, good enough to pick 'the
    most similar drawing style' among a handful of examples."""
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    if img is None:
        return None
    small = cv2.resize(img, (size, size), interpolation=cv2.INTER_AREA)
    return (small > small.mean()).flatten()


def find_exemplar(image_bytes: bytes) -> tuple[bytes, dict] | None:
    """The saved example most similar to `image_bytes`, as
    (example_image_bytes, annotations). None when the dataset is empty
    or nothing decodes."""
    target = _ahash(image_bytes)
    if target is None:
        return None
    best: tuple[int, str] | None = None
    for ex in list_examples():
        try:
            ex_img, _ = load_example(ex.example_id)
        except OSError:
            continue
        h = _ahash(ex_img)
        if h is None:
            continue
        dist = int((h != target).sum())
        if best is None or dist < best[0]:
            best = (dist, ex.example_id)
    if best is None:
        return None
    return load_example(best[1])
