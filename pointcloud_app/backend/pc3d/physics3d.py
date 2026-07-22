"""Build a PhysicsTable from 3D voxel line-of-sight — DWM3000 RF model.

This is the one piece that differs from the blueprint physics. The blueprint
calls ``compute_link_state`` per (anchor, grid-point), which runs a 2D
``traverse_path`` over walls and converts material crossings into NLOS excess
loss. Here we vectorize the identical link budget over all grid points for one
anchor at a time, and derive the NLOS excess loss from the *metres of solid* the
3D ray crosses through the voxel grid:

    nlos_excess_db = obstruction_m * atten_db_per_m
    hard_blocked   = obstruction_m >= hard_block_m
    los_clear      = (no occupied voxel on the ray at all)

The FSPL→SNR→σ link budget and the detectability rule are copied verbatim from
``anchorplan.physics``. Two things make this a *detailed DWM3000* model rather
than the earlier omni placeholder, grounded in the official Qorvo DWM3000 Data
Sheet (Rev B, May 2021):

  - **Antenna pattern.** The DWM3000 integrates a vertically-polarised ceramic
    monopole (datasheet §5 / block diagram). Its pattern is a toroid:
    omnidirectional in azimuth, peak gain at the horizon, deep nulls straight
    up/down the antenna axis. We model the co-polarised case (anchor + tag both
    upright) as a relative gain that depends only on the link's elevation angle —
    so a ceiling anchor hung axis-vertical points its null at the floor directly
    below it, and wall/horizon geometry is favoured.
  - **Material attenuation + NLOS bias.** A raw occupancy grid has no material
    labels, so instead of per-voxel materials we let the caller pick one
    representative wall material from the shared DB; every metre of solid behaves
    like it (attenuation *and* the range bias the blueprint accumulates per wall).

The produced table is consumed by the unmodified ``evaluate_layout``/greedy/
refine/redundancy stack.
"""
from __future__ import annotations

from typing import Callable

import numpy as np

from anchorplan.optimize.candidates import Candidate
from anchorplan.optimize.grid import GridPoint
from anchorplan.optimize.physics_table import PhysicsTable
from anchorplan.physics.link import C_M_S, free_space_path_loss_db  # noqa: F401
from anchorplan.physics.sigma import K_TOA
from anchorplan.schema.hardware import HardwareProfile
from anchorplan.schema.material import MaterialProfile

from .voxel import VoxelGrid

# Interior attenuation per metre of solid the ray crosses, and the cumulative
# obstruction beyond which a link is hard-blocked. Geometry-derived analogue of
# the blueprint's per-material nlos_excess_loss_db / blocks_los flags. Tunable,
# and overridden when a representative material is supplied (see
# ``rf_params_for_material``).
DEFAULT_ATTEN_DB_PER_M = 16.0
DEFAULT_HARD_BLOCK_M = 0.45

# Antenna null floor (dB). The DWM3000 monopole's true nadir/zenith is a deep
# null; real plots bottom out ~-25..-30 dB from the ~0-2 dBi peak (ground-plane
# scattering keeps it finite). We floor the relative pattern here so a near-nadir
# link is heavily penalised but not infinitely dead.
DEFAULT_NULL_FLOOR_DB = -20.0

# DWM3000 UWB channels (datasheet Rev B, Table 6): centre frequencies in Hz.
# tx_power_dbm in the profile is the EIRP at the -41.3 dBm/MHz regulatory PSD mask
# integrated over 500 MHz (= -14.3 dBm), measured over the air — it ALREADY
# includes the antenna's peak gain, so the pattern is applied as a RELATIVE
# rolloff (<= 0 dB); adding absolute gain on top would double-count.
CHANNEL_CENTER_HZ: dict[int, float] = {5: 6489.6e6, 9: 7987.2e6}

# The material DB stores per-CROSSING values sized to a single thin wall. Voxels
# measure metres of solid, so we convert via this nominal wall thickness: one such
# wall ≈ one DB "crossing".
DEFAULT_NOMINAL_WALL_M = 0.15


def monopole_gain_rel_db(
    horiz_m: np.ndarray,
    dz_m: np.ndarray,
    *,
    null_floor_db: float = DEFAULT_NULL_FLOOR_DB,
) -> np.ndarray:
    """Relative gain (<= 0 dB) of a vertical monopole toward (horiz, dz).

    Azimuth-omnidirectional; depends only on elevation. cos(elev) = horiz/slant,
    and the canonical short-monopole power pattern is cos²(elev) → 20·log10(cos)
    in dB, floored at ``null_floor_db``. 0 dB at the horizon (elev=0), falling to
    the floor toward straight up/down. Relative to the peak, because the EIRP in
    ``tx_power_dbm`` already includes the peak gain.
    """
    horiz = np.asarray(horiz_m, dtype=np.float64)
    dz = np.asarray(dz_m, dtype=np.float64)
    slant = np.hypot(horiz, dz)
    cos_el = np.where(slant > 1e-9, horiz / slant, 1.0)
    g = 20.0 * np.log10(np.maximum(cos_el, 1e-12))
    return np.maximum(g, null_floor_db)


def rf_params_for_material(
    material: MaterialProfile | None,
    *,
    nominal_wall_m: float = DEFAULT_NOMINAL_WALL_M,
) -> dict:
    """Translate a representative wall material into voxel per-metre RF params.

    Returns ``build_physics_table_3d`` kwargs: ``atten_db_per_m`` (excess loss per
    metre of solid), ``hard_block_m`` (cumulative solid past which the link dies),
    and the NLOS range-bias coefficients ``bias_mean_per_m`` / ``bias_var_per_m``
    (the 2D model accumulates these per wall; we accumulate per metre of solid).
    ``None`` → empty dict: keep the generic geometric defaults, no NLOS bias.
    """
    if material is None:
        return {}
    t = max(float(nominal_wall_m), 1e-3)
    out: dict = {
        "atten_db_per_m": material.nlos_excess_loss_db / t,
        "bias_mean_per_m": material.nlos_bias_mean_m / t,
        "bias_var_per_m": (material.nlos_bias_sigma_m**2) / t,
    }
    if material.blocks_los:
        # A hard blocker (concrete/metal) kills the link at ~one wall of solid.
        out["hard_block_m"] = nominal_wall_m * 1.5
    return out


def build_physics_table_3d(
    vg: VoxelGrid,
    candidates: list[Candidate],
    grid_points: list[GridPoint],
    hardware: HardwareProfile,
    *,
    atten_db_per_m: float = DEFAULT_ATTEN_DB_PER_M,
    hard_block_m: float = DEFAULT_HARD_BLOCK_M,
    skin_m: float = 0.25,
    antenna_model: str = "monopole",
    null_floor_db: float = DEFAULT_NULL_FLOOR_DB,
    bias_mean_per_m: float = 0.0,
    bias_var_per_m: float = 0.0,
    progress_cb: Callable[[float], None] | None = None,
) -> PhysicsTable:
    """Compute the (C, P) link-state arrays via 3D ray-march LOS.

    ``antenna_model="monopole"`` (default) applies the DWM3000 vertical-monopole
    elevation pattern on the anchor side; ``"omni"`` reverts to the earlier 0 dB
    isotropic simplification. Tags are treated as co-polarised / omnidirectional.
    """
    c = len(candidates)
    p = len(grid_points)

    detectable = np.zeros((c, p), dtype=bool)
    los_clear = np.zeros((c, p), dtype=bool)
    sigma_m = np.full((c, p), np.inf, dtype=float)
    bias_mean = np.zeros((c, p), dtype=float)
    bias_sigma = np.zeros((c, p), dtype=float)
    snr = np.full((c, p), -np.inf, dtype=float)

    if c == 0 or p == 0:
        return PhysicsTable(
            candidates=candidates,
            grid_points=grid_points,
            detectable=detectable,
            los_clear=los_clear,
            sigma_m=sigma_m,
            bias_mean_m=bias_mean,
            bias_sigma_m=bias_sigma,
            snr_db=snr,
            _candidate_index={cd.id: i for i, cd in enumerate(candidates)},
            _grid_point_index={gp.id: j for j, gp in enumerate(grid_points)},
        )

    tags = np.array([(g.x, g.y, g.z) for g in grid_points], dtype=np.float64)

    f = hardware.center_frequency_hz
    b = hardware.bandwidth_hz
    tx = hardware.tx_power_dbm
    nf = hardware.noise_floor_dbm
    pg = hardware.processing_gain_db
    det_thr = hardware.detection_threshold_snr_db
    max_range = hardware.max_range_m
    cal = hardware.calibration_residual_m
    floor_sig = hardware.range_sigma_floor_m
    use_pattern = antenna_model == "monopole"

    report_every = max(1, c // 100)

    for i, cand in enumerate(candidates):
        if progress_cb is not None and (i % report_every == 0):
            progress_cb(i / c)
        anchor = np.array([cand.x, cand.y, cand.z], dtype=np.float64)
        diff = tags - anchor[None, :]
        d = np.linalg.norm(diff, axis=1)  # (P,) slant range

        obstruction_m, occ_count = vg.obstruction_batch(anchor, tags, skin_m=skin_m)
        hard = obstruction_m >= hard_block_m
        nlos_db = obstruction_m * atten_db_per_m

        # Anchor antenna gain (relative to peak; tag is co-pol/omni → 0 dB).
        if use_pattern:
            horiz = np.hypot(diff[:, 0], diff[:, 1])
            g_anchor_db = monopole_gain_rel_db(horiz, diff[:, 2], null_floor_db=null_floor_db)
        else:
            g_anchor_db = 0.0

        # Link budget — Friis + EIRP, identical to compute_link_state.
        pl_db = 20.0 * np.log10(np.maximum(d, 1e-3)) + 20.0 * np.log10(f) - 147.55
        pr_dbm = tx + g_anchor_db - pl_db - nlos_db
        snr_db = pr_dbm - nf + pg

        det = (~hard) & (d <= max_range) & (snr_db >= det_thr)

        # ToA Cramér-Rao σ, combined with calibration + floor in quadrature.
        snr_lin = np.maximum(10.0 ** (snr_db / 10.0), 1e-12)
        sigma_toa = K_TOA / (b * np.sqrt(snr_lin))
        sigma_thermal = sigma_toa * C_M_S
        sig = np.sqrt(sigma_thermal**2 + cal**2 + floor_sig**2)

        detectable[i] = det
        los_clear[i] = occ_count == 0
        snr[i] = snr_db
        sigma_m[i] = np.where(det, sig, np.inf)
        # NLOS range bias accrues with metres of solid (0 on a clear line of
        # sight). Mirrors the blueprint's per-wall bias accumulation.
        if bias_mean_per_m or bias_var_per_m:
            bias_mean[i] = obstruction_m * bias_mean_per_m
            bias_sigma[i] = np.sqrt(np.maximum(obstruction_m * bias_var_per_m, 0.0))

    if progress_cb is not None:
        progress_cb(1.0)

    return PhysicsTable(
        candidates=candidates,
        grid_points=grid_points,
        detectable=detectable,
        los_clear=los_clear,
        sigma_m=sigma_m,
        bias_mean_m=bias_mean,
        bias_sigma_m=bias_sigma,
        snr_db=snr,
        _candidate_index={cd.id: i for i, cd in enumerate(candidates)},
        _grid_point_index={gp.id: j for j, gp in enumerate(grid_points)},
    )
