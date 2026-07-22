"""PhysicsTable — precomputed link state for every (candidate, grid_point).

Built once at the start of an optimization run; consumed read-only by
evaluate_layout() and any inner-loop solver. All per-pair physics
(distance, LOS state, SNR, σ_range, NLOS bias) goes into dense numpy
arrays of shape (C, P) so the inner loop can do fast boolean masks and
vector ops instead of object lookups.

Memory cost is ~50 bytes per (candidate, grid-point) pair. A site with
500 candidates × 5000 grid points is ~120 MB — still well in budget.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np

from anchorplan.optimize.candidates import Candidate
from anchorplan.optimize.grid import GridPoint
from anchorplan.physics import compute_link_state, sigma_range
from anchorplan.schema.hardware import HardwareProfile
from anchorplan.schema.material import MaterialLibrary
from anchorplan.schema.site import SiteModel


@dataclass
class PhysicsTable:
    """Per-(candidate, grid_point) precomputed link state.

    Array shapes are all (n_candidates, n_grid_points). Use `candidates`
    and `grid_points` to map indices back to objects; `_candidate_index`
    and `_grid_point_index` are id→row/col maps for fast O(1) lookup.
    """

    candidates: list[Candidate]
    grid_points: list[GridPoint]

    detectable: np.ndarray  # bool (C, P)
    los_clear: np.ndarray  # bool (C, P)
    sigma_m: np.ndarray  # float (C, P) — ∞ for undetectable
    bias_mean_m: np.ndarray  # float (C, P)
    bias_sigma_m: np.ndarray  # float (C, P)
    snr_db: np.ndarray  # float (C, P) — −∞ would be NaN-friendly; we use raw

    _candidate_index: dict[str, int]
    _grid_point_index: dict[int, int]

    @property
    def n_candidates(self) -> int:
        return len(self.candidates)

    @property
    def n_grid_points(self) -> int:
        return len(self.grid_points)

    def candidate_row(self, candidate_id: str) -> int:
        return self._candidate_index[candidate_id]

    def grid_point_col(self, point_id: int) -> int:
        return self._grid_point_index[point_id]


def build_physics_table(
    site: SiteModel,
    candidates: list[Candidate],
    grid_points: list[GridPoint],
    hardware: HardwareProfile,
    materials_lib: MaterialLibrary,
    progress_cb: Callable[[float], None] | None = None,
) -> PhysicsTable:
    """Compute link state for every (candidate, grid_point).

    Body shadow follows site.settings.body_shadow_enabled. Tag orientation
    is unknown at planning time, so the orientation-averaged variant is used
    when body shadow is on.

    `progress_cb`, if given, is called with the fraction of candidates
    processed (0.0 → 1.0) roughly 100 times over the build — used to drive a
    live progress bar. It must be cheap and must not raise.
    """
    c = len(candidates)
    p = len(grid_points)
    # Report ~100 times across the build (every candidate if there are few).
    report_every = max(1, c // 100)

    detectable = np.zeros((c, p), dtype=bool)
    los_clear = np.zeros((c, p), dtype=bool)
    sigma_m = np.full((c, p), np.inf, dtype=float)
    bias_mean = np.zeros((c, p), dtype=float)
    bias_sigma = np.zeros((c, p), dtype=float)
    snr = np.full((c, p), -np.inf, dtype=float)

    body_on = site.settings.body_shadow_enabled
    default_mat = site.default_material_id
    tag_antenna_id = site.tag.antenna_id

    # Precompute candidate orientation_rad once per candidate. Wall-mounted
    # anchors face into the room — without per-wall orientation logic, use 0
    # (the antenna pattern is omnidirectional in v1, so this is moot).
    candidate_orientations = [0.0] * c

    for i, cand in enumerate(candidates):
        if progress_cb is not None and (i % report_every == 0):
            progress_cb(i / c if c else 1.0)
        anchor_pos = np.array([cand.x, cand.y, cand.z], dtype=float)
        anchor_orient = candidate_orientations[i]
        for j, gp in enumerate(grid_points):
            tag_pos = np.array([gp.x, gp.y, gp.z], dtype=float)
            link = compute_link_state(
                anchor_pos_3d=anchor_pos,
                anchor_orientation_rad=anchor_orient,
                anchor_antenna_id="dwm3000",
                tag_pos_3d=tag_pos,
                tag_orientation_rad=None,  # orientation-averaged in body shadow
                tag_antenna_id=tag_antenna_id,
                walls=site.walls,
                obstacles=site.obstacles,
                materials_lib=materials_lib,
                default_material_id=default_mat,
                hardware=hardware,
                body_shadow_enabled=body_on,
            )
            rn = sigma_range(link, hardware, materials_lib)

            detectable[i, j] = link.detectable
            los_clear[i, j] = link.los_clear
            sigma_m[i, j] = rn.sigma_m
            bias_mean[i, j] = rn.bias_mean_m
            bias_sigma[i, j] = rn.bias_sigma_m
            snr[i, j] = link.snr_db

    return PhysicsTable(
        candidates=candidates,
        grid_points=grid_points,
        detectable=detectable,
        los_clear=los_clear,
        sigma_m=sigma_m,
        bias_mean_m=bias_mean,
        bias_sigma_m=bias_sigma,
        snr_db=snr,
        _candidate_index={c.id: i for i, c in enumerate(candidates)},
        _grid_point_index={gp.id: j for j, gp in enumerate(grid_points)},
    )
