"""Monte Carlo validation.

Runs the simulator's robust multilateration solver against many noisy-range
realizations per grid point to produce observed (not CRLB-derived) error
statistics. Output feeds the production heatmap + the PDF and lets the user
sanity-check the CRLB prediction against simulated reality.

Noise model (per measurement, per trial):
    range_obs = true_range
                + N(0, σ_m)              # σ_m from the precomputed PhysicsTable
                + max(0, N(bias_mean, bias_sigma))  if NLOS materials are crossed

σ_m already combines thermal CRLB + calibration residual + the hardware's
σ floor in quadrature. The NLOS bias is positive-skewed because real
first-path detectors pick a reflected ray that arrives late.

Robust LSQ comes from the simulator: `solve_multilateration_2d_huber`.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

# Force the simulator onto sys.path before we import its multilateration solver
from anchorplan.physics import _sim_bridge  # noqa: F401
from positioning.multilateration import solve_multilateration_2d_huber  # noqa: E402

from anchorplan.optimize.candidates import Candidate
from anchorplan.optimize.grid import GridPoint
from anchorplan.optimize.physics_table import PhysicsTable
from anchorplan.schema.site import AccuracyTarget, SiteModel


@dataclass
class PerPointMC:
    point_id: int
    x: float
    y: float
    n_trials: int
    n_solved: int
    n_outage_trials: int
    detectable_anchor_count: int
    mean_error_m: float
    p90_error_m: float
    p99_error_m: float
    worst_error_m: float
    per_target_pass: list[bool] = field(default_factory=list)


@dataclass
class TargetMC:
    percentile: float
    threshold_m: float
    required_area_pct: float
    area_pct_passing: float
    target_passes_site: bool


@dataclass
class MCValidationResult:
    """Output of monte_carlo_validate(). Drop-in companion to EvaluationResult.

    `per_point` is parallel to PhysicsTable.grid_points so the heatmap
    renderer can index by column.
    """

    n_trials: int
    n_grid_points: int
    n_anchors: int
    passes_site: bool
    per_point: list[PerPointMC]
    per_target: list[TargetMC]
    outage_pct: float

    # Dense arrays for the heatmap (shape = (n_grid_points,))
    p90_array: np.ndarray
    p99_array: np.ndarray
    worst_array: np.ndarray
    mean_array: np.ndarray


# ---------------------------------------------------------------- main entry


def monte_carlo_validate(
    table: PhysicsTable,
    selected_candidate_ids: list[str],
    site: SiteModel,
    n_trials: int = 200,
    rng: np.random.Generator | None = None,
) -> MCValidationResult:
    """Run Monte Carlo error simulation for the committed layout.

    Parameters
    ----------
    table
        Same PhysicsTable used by the optimizer; we read σ_m, bias_mean_m,
        bias_sigma_m, and detectability flags from it (no recomputation).
    selected_candidate_ids
        The anchors to validate. Unknown IDs raise KeyError.
    site
        Source of accuracy_targets, max_outage_area_pct, tag height.
    n_trials
        Number of noisy realizations per grid point. 200 is a reasonable
        default — tight CIs on p90 + p99, modest runtime.
    rng
        Optional seeded numpy Generator for reproducibility.
    """
    if rng is None:
        rng = np.random.default_rng()

    rows = np.array(
        [table.candidate_row(cid) for cid in selected_candidate_ids], dtype=int
    )
    selected_candidates: list[Candidate] = [table.candidates[r] for r in rows]

    if rows.size == 0:
        return _empty_result(table, site, n_trials)

    # Per-pair physics, sliced down to (|S|, P)
    det = table.detectable[rows]
    los = table.los_clear[rows] & det
    sigma = np.where(np.isfinite(table.sigma_m[rows]), table.sigma_m[rows], 0.0)
    bias_mean = table.bias_mean_m[rows]
    bias_sigma = table.bias_sigma_m[rows]

    # Anchor positions (parallel to rows)
    anchor_positions = np.array(
        [(c.x, c.y, c.z) for c in selected_candidates], dtype=float
    )

    per_point: list[PerPointMC] = []
    p90s = np.full(table.n_grid_points, np.nan)
    p99s = np.full(table.n_grid_points, np.nan)
    worsts = np.full(table.n_grid_points, np.nan)
    means = np.full(table.n_grid_points, np.nan)

    targets: list[AccuracyTarget] = list(site.settings.accuracy_targets)

    for j, gp in enumerate(table.grid_points):
        det_mask = det[:, j]
        detectable_count = int(det_mask.sum())

        # Outage: <3 anchors detectable from this point → cannot localize at all
        if detectable_count < 3:
            per_point.append(
                PerPointMC(
                    point_id=gp.id,
                    x=gp.x,
                    y=gp.y,
                    n_trials=n_trials,
                    n_solved=0,
                    n_outage_trials=n_trials,
                    detectable_anchor_count=detectable_count,
                    mean_error_m=float("inf"),
                    p90_error_m=float("inf"),
                    p99_error_m=float("inf"),
                    worst_error_m=float("inf"),
                    per_target_pass=[False] * len(targets),
                )
            )
            continue

        # Detectable anchors and their per-link physics for this grid point
        sel_idx = np.where(det_mask)[0]
        anchors = anchor_positions[sel_idx]
        sigmas = sigma[sel_idx, j]
        biases = bias_mean[sel_idx, j]
        biases_sigma = bias_sigma[sel_idx, j]
        is_nlos = ~los[sel_idx, j]

        true_xy = np.array((gp.x, gp.y))
        true_xyz = np.array((gp.x, gp.y, gp.z))
        true_ranges = np.linalg.norm(anchors - true_xyz, axis=1)

        n_anchors_here = len(true_ranges)
        # Pre-roll noise + NLOS biases for all trials in one go: shape (T, N)
        thermal_noise = rng.normal(0.0, sigmas, size=(n_trials, n_anchors_here))
        nlos_bias_samples = np.where(
            is_nlos[None, :],
            np.maximum(
                0.0,
                rng.normal(biases, biases_sigma, size=(n_trials, n_anchors_here)),
            ),
            0.0,
        )
        noisy_ranges = true_ranges[None, :] + thermal_noise + nlos_bias_samples

        errors = np.full(n_trials, np.nan)
        n_solved = 0
        for t in range(n_trials):
            try:
                est, _info = solve_multilateration_2d_huber(
                    anchors,
                    noisy_ranges[t],
                    sigmas,
                    tag_z=gp.z,
                )
                err = float(np.linalg.norm(est - true_xy))
                errors[t] = err
                n_solved += 1
            except (ValueError, RuntimeError):
                continue

        if n_solved == 0:
            mean_e = p90 = p99 = worst = float("inf")
        else:
            ok = errors[~np.isnan(errors)]
            mean_e = float(np.mean(ok))
            p90 = float(np.percentile(ok, 90))
            p99 = float(np.percentile(ok, 99))
            worst = float(np.max(ok))

        # Per-target check using observed percentile errors
        per_target_pass = []
        for t in targets:
            if not np.isfinite(p90) and not np.isfinite(p99):
                per_target_pass.append(False)
                continue
            # Pick the observed metric matching this target's percentile
            err_at_pct = float(np.percentile(ok, t.percentile)) if n_solved > 0 else float("inf")
            per_target_pass.append(err_at_pct <= t.threshold_m)

        p90s[j] = p90
        p99s[j] = p99
        worsts[j] = worst
        means[j] = mean_e

        per_point.append(
            PerPointMC(
                point_id=gp.id,
                x=gp.x,
                y=gp.y,
                n_trials=n_trials,
                n_solved=n_solved,
                n_outage_trials=n_trials - n_solved,
                detectable_anchor_count=detectable_count,
                mean_error_m=mean_e,
                p90_error_m=p90,
                p99_error_m=p99,
                worst_error_m=worst,
                per_target_pass=per_target_pass,
            )
        )

    n = table.n_grid_points
    n_outage = sum(1 for p in per_point if p.detectable_anchor_count < 3)
    outage_pct = 100.0 * n_outage / n if n else 0.0

    per_target = []
    site_passes = outage_pct <= site.settings.max_outage_area_pct
    for k, t in enumerate(targets):
        passing_count = sum(1 for p in per_point if p.per_target_pass[k])
        area_pct = 100.0 * passing_count / n if n else 0.0
        target_ok = area_pct >= t.required_area_pct
        site_passes = site_passes and target_ok
        per_target.append(
            TargetMC(
                percentile=t.percentile,
                threshold_m=t.threshold_m,
                required_area_pct=t.required_area_pct,
                area_pct_passing=area_pct,
                target_passes_site=target_ok,
            )
        )

    return MCValidationResult(
        n_trials=n_trials,
        n_grid_points=n,
        n_anchors=len(selected_candidates),
        passes_site=site_passes,
        per_point=per_point,
        per_target=per_target,
        outage_pct=outage_pct,
        p90_array=p90s,
        p99_array=p99s,
        worst_array=worsts,
        mean_array=means,
    )


def _empty_result(
    table: PhysicsTable, site: SiteModel, n_trials: int
) -> MCValidationResult:
    targets = list(site.settings.accuracy_targets)
    per_point = [
        PerPointMC(
            point_id=gp.id,
            x=gp.x,
            y=gp.y,
            n_trials=n_trials,
            n_solved=0,
            n_outage_trials=n_trials,
            detectable_anchor_count=0,
            mean_error_m=float("inf"),
            p90_error_m=float("inf"),
            p99_error_m=float("inf"),
            worst_error_m=float("inf"),
            per_target_pass=[False] * len(targets),
        )
        for gp in table.grid_points
    ]
    per_target = [
        TargetMC(
            percentile=t.percentile,
            threshold_m=t.threshold_m,
            required_area_pct=t.required_area_pct,
            area_pct_passing=0.0,
            target_passes_site=False,
        )
        for t in targets
    ]
    return MCValidationResult(
        n_trials=n_trials,
        n_grid_points=table.n_grid_points,
        n_anchors=0,
        passes_site=False,
        per_point=per_point,
        per_target=per_target,
        outage_pct=100.0,
        p90_array=np.full(table.n_grid_points, np.inf),
        p99_array=np.full(table.n_grid_points, np.inf),
        worst_array=np.full(table.n_grid_points, np.inf),
        mean_array=np.full(table.n_grid_points, np.inf),
    )
