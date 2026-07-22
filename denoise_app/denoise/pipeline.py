"""End-to-end: raw scan bytes → a cleaned cloud + everything the viewer needs."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .core import ceiling_mask as _ceiling_mask
from .core import denoise as _denoise
from .core import floor_mask as _floor_mask
from .io import read_cloud


@dataclass(frozen=True)
class DenoiseParams:
    """Knobs for noise reduction. Defaults match MATLAB ``pcdenoise`` semantics.

    Lower ``std_ratio`` removes more; higher removes less. The optional radius
    pass (when both ``radius`` and ``min_neighbors`` are set) additionally drops
    small floating clusters that global statistics can miss.
    """

    k: int = 6
    """Neighbours per point for statistical outlier removal (pcdenoise's
    ``NumNeighbors``)."""

    std_ratio: float = 1.5
    """Std-dev multiplier (pcdenoise's ``Threshold``): lower = more aggressive."""

    radius: float | None = None
    """Optional radius (m) for a follow-up radius-outlier pass."""

    min_neighbors: int = 0
    """Minimum neighbours within ``radius`` to survive the radius pass."""

    protect_floor: bool = True
    """Detect the dominant floor plane and exempt it from removal, so a large,
    grazing-angle floor isn't stripped as noise just for being sparse."""

    floor_tol: float = 0.08
    """Thickness (m) of the floor slab that is protected — points within this
    distance of the detected floor plane are kept."""

    protect_ceiling: bool = True
    """Detect the dominant ceiling plane and exempt it from removal — the mirror
    of ``protect_floor`` for a sparse, grazing-angle ceiling."""

    ceiling_tol: float = 0.08
    """Thickness (m) of the ceiling slab that is protected — points within this
    distance of the detected ceiling plane are kept."""

    preview_max_points: int = 120_000
    """Cap on points embedded in the HTML viewer (per layer) so it stays
    responsive. The exported .las is always full resolution."""


@dataclass
class DenoiseResult:
    """The cleaned cloud plus provenance and downsampled clouds for the viewer."""

    clean_xyz: np.ndarray  # (C, 3) — survivors, exact scanned coordinates
    removed_xyz: np.ndarray  # (R, 3) — the noise that was dropped
    clean_intensity: np.ndarray | None  # (C,) aligned to clean_xyz, or None
    params: DenoiseParams
    floor_xyz: np.ndarray = field(default_factory=lambda: np.empty((0, 3)))
    # ^ (F, 3) — the detected-and-protected floor (a subset of clean_xyz)
    ceiling_xyz: np.ndarray = field(default_factory=lambda: np.empty((0, 3)))
    # ^ (E, 3) — the detected-and-protected ceiling (a subset of clean_xyz)
    # Downsampled clouds for the embedded preview (full-res lives in *_xyz):
    preview_clean: np.ndarray = field(default_factory=lambda: np.empty((0, 3)))
    preview_removed: np.ndarray = field(default_factory=lambda: np.empty((0, 3)))
    preview_floor: np.ndarray = field(default_factory=lambda: np.empty((0, 3)))
    preview_ceiling: np.ndarray = field(default_factory=lambda: np.empty((0, 3)))

    @property
    def n_clean(self) -> int:
        return int(self.clean_xyz.shape[0])

    @property
    def n_removed(self) -> int:
        return int(self.removed_xyz.shape[0])

    @property
    def n_floor(self) -> int:
        return int(self.floor_xyz.shape[0])

    @property
    def n_ceiling(self) -> int:
        return int(self.ceiling_xyz.shape[0])

    @property
    def n_raw(self) -> int:
        return self.n_clean + self.n_removed

    @property
    def removed_pct(self) -> float:
        return 100.0 * self.n_removed / self.n_raw if self.n_raw else 0.0


def run(data: bytes, params: DenoiseParams | None = None) -> DenoiseResult:
    """Decode ``data``, remove noise, and package the result for export + viewer."""
    params = params or DenoiseParams()
    cloud = read_cloud(data)

    # Detect the floor and ceiling first so they can be exempted from removal
    # (kept even where they're too sparse for the global outlier test). The two
    # masks are OR-ed into one protection mask handed to the denoiser.
    floor = _floor_mask(cloud.xyz, tol=params.floor_tol) if params.protect_floor else None
    ceiling = _ceiling_mask(cloud.xyz, tol=params.ceiling_tol) if params.protect_ceiling else None
    protect = _combine(floor, ceiling)

    clean_xyz, keep = _denoise(
        cloud.xyz,
        k=params.k,
        std_ratio=params.std_ratio,
        radius=params.radius,
        min_neighbors=params.min_neighbors,
        protect=protect,
    )
    removed_xyz = cloud.xyz[~keep]
    clean_intensity = cloud.intensity[keep] if cloud.intensity is not None else None
    floor_xyz = clean_xyz[floor[keep]] if floor is not None else np.empty((0, 3))
    ceiling_xyz = clean_xyz[ceiling[keep]] if ceiling is not None else np.empty((0, 3))

    return DenoiseResult(
        clean_xyz=clean_xyz,
        removed_xyz=removed_xyz,
        clean_intensity=clean_intensity,
        params=params,
        floor_xyz=floor_xyz,
        ceiling_xyz=ceiling_xyz,
        preview_clean=_downsample(clean_xyz, params.preview_max_points),
        preview_removed=_downsample(removed_xyz, params.preview_max_points),
        preview_floor=_downsample(floor_xyz, params.preview_max_points),
        preview_ceiling=_downsample(ceiling_xyz, params.preview_max_points),
    )


def _combine(*masks: np.ndarray | None) -> np.ndarray | None:
    """OR together the non-None boolean masks, or None if there are none."""
    present = [m for m in masks if m is not None]
    if not present:
        return None
    out = present[0].copy()
    for m in present[1:]:
        out |= m
    return out


def _downsample(xyz: np.ndarray, max_points: int) -> np.ndarray:
    """Deterministic uniform subsample for the embedded preview."""
    n = len(xyz)
    if n <= max_points:
        return xyz
    idx = np.random.default_rng(0).choice(n, size=max_points, replace=False)
    return xyz[np.sort(idx)]
