"""Human-in-the-loop learning from corrected annotations.

The Annotate tab's editor doubles as a correction UI: the user runs
detection, fixes the result, and saves the corrected sheet as a
training example. Every example feeds two learners:

  - **Few-shot exemplars** (`dataset.find_exemplar`) — the most similar
    prior corrected sheet is injected into the vision-LLM prompt as a
    worked example. Pays off from the first correction; no training.
  - **Local wall-segmentation model** (`train` / `infer`) — a small
    U-Net trained on tile crops of the corrected sheets (PyTorch, MPS
    on Apple silicon). Free and offline; needs a handful of corrected
    sheets before it beats the classical CV pipeline. torch is an
    optional dependency — everything else in this package works
    without it.
"""

from anchorplan.learn.dataset import (
    TrainingExample,
    dataset_dir,
    delete_example,
    find_exemplar,
    list_examples,
    load_example,
    save_example,
)
from anchorplan.learn.infer import checkpoint_path, detect_walls_ml
from anchorplan.learn.rasterize import wall_mask

__all__ = [
    "TrainingExample",
    "checkpoint_path",
    "dataset_dir",
    "delete_example",
    "detect_walls_ml",
    "find_exemplar",
    "list_examples",
    "load_example",
    "save_example",
    "wall_mask",
]
