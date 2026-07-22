"""2D position Cramér-Rao bound from a set of weighted range measurements.

For a tag at p ∈ ℝ² and anchors a_i ∈ ℝ² with range observations
r_i = ||p - a_i|| + n_i  where n_i ~ 𝒩(0, σ_i²), the Fisher information for p is

    J(p) = Σ_i (1/σ_i²) · u_i · u_iᵀ

where u_i = (p - a_i) / ||p - a_i|| is the line-of-sight unit vector. The
position covariance lower bound is then  C ≽ J(p)⁻¹.

We report a radial 2D error at a given percentile by approximating the error
as Rayleigh-distributed with scale σ_r = √(trace(C) / 2). The Rayleigh CDF
gives  p-th percentile = σ_r · √(-2 · ln(1 - p/100)).

That's a circular approximation; for highly eccentric covariances (one
narrow corridor of anchors), it underestimates the true elongated error. We
flag GDOP and angular-spread alongside so the optimizer can refuse those
geometries via the constraint suite rather than rely on the percentile alone.

For sites with bias-dominated NLOS, the inner loop combines:
    error_p = error_at_percentile(C, p) + bias_mean_along_path
The bias term is additive in worst-case; not in the percentile.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class PositionBound:
    """2D CRLB result.

    covariance:    2×2 matrix or None if rank-deficient
    rmse_m:        √trace / √2  (effective 1-σ circular)
    gdop:          √trace(C) / σ̄  (dimensionless)
    angular_spread_deg: max bearing-gap-closure of the anchor set
    """

    covariance: np.ndarray | None
    rmse_m: float
    gdop: float
    angular_spread_deg: float

    def is_solvable(self) -> bool:
        return self.covariance is not None and np.isfinite(self.rmse_m)


def _unit_los(
    anchor_positions_2d: np.ndarray, tag_pos_2d: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Returns (unit vectors p−a / ||p−a||, distances)."""
    diff = tag_pos_2d[None, :] - anchor_positions_2d  # (N, 2)
    dist = np.linalg.norm(diff, axis=1)
    # Guard against zero
    safe = np.maximum(dist, 1e-9)
    u = diff / safe[:, None]
    return u, dist


def position_crlb_2d(
    anchor_positions_2d: np.ndarray,
    sigmas_m: np.ndarray,
    tag_pos_2d: np.ndarray,
) -> PositionBound:
    """Compute the 2D position CRLB for a tag observed by ≥3 anchors.

    All inputs are numpy arrays in real-world units (m, m, m). Returns a
    PositionBound; covariance is None for fewer than 3 anchors or rank-
    deficient geometry.
    """
    anchor_positions_2d = np.asarray(anchor_positions_2d, dtype=float).reshape(-1, 2)
    sigmas_m = np.asarray(sigmas_m, dtype=float).reshape(-1)
    tag_pos_2d = np.asarray(tag_pos_2d, dtype=float).reshape(2)

    n = len(sigmas_m)
    if n < 3:
        return PositionBound(
            covariance=None,
            rmse_m=float("inf"),
            gdop=float("inf"),
            angular_spread_deg=_angular_spread_deg(anchor_positions_2d, tag_pos_2d),
        )

    finite_mask = np.isfinite(sigmas_m) & (sigmas_m > 0)
    if finite_mask.sum() < 3:
        return PositionBound(
            covariance=None,
            rmse_m=float("inf"),
            gdop=float("inf"),
            angular_spread_deg=_angular_spread_deg(anchor_positions_2d, tag_pos_2d),
        )

    a = anchor_positions_2d[finite_mask]
    s = sigmas_m[finite_mask]
    u, _ = _unit_los(a, tag_pos_2d)
    w = 1.0 / (s**2)

    # J = Σ w_i u_i u_iᵀ
    j = (u[:, :, None] * u[:, None, :] * w[:, None, None]).sum(axis=0)

    try:
        cov = np.linalg.inv(j)
    except np.linalg.LinAlgError:
        return PositionBound(
            covariance=None,
            rmse_m=float("inf"),
            gdop=float("inf"),
            angular_spread_deg=_angular_spread_deg(anchor_positions_2d, tag_pos_2d),
        )

    tr = float(np.trace(cov))
    if tr <= 0 or not np.isfinite(tr):
        return PositionBound(
            covariance=None,
            rmse_m=float("inf"),
            gdop=float("inf"),
            angular_spread_deg=_angular_spread_deg(anchor_positions_2d, tag_pos_2d),
        )

    rmse = float(np.sqrt(tr / 2.0))
    sigma_bar = float(np.mean(s))
    gdop = float(np.sqrt(tr)) / sigma_bar if sigma_bar > 0 else float("inf")

    return PositionBound(
        covariance=cov,
        rmse_m=rmse,
        gdop=gdop,
        angular_spread_deg=_angular_spread_deg(anchor_positions_2d, tag_pos_2d),
    )


def error_at_percentile(
    bound: PositionBound, percentile: float, bias_m: float = 0.0
) -> float:
    """Radial position error at the p-th percentile (Rayleigh approximation).

    σ_r is taken as √(trace(C)/2) which exactly matches the Rayleigh scale
    when the covariance is isotropic and approximates conservatively when
    anisotropic. `bias_m` is added on top (positive) — use it to roll the
    NLOS multipath bias into the worst-case metric.
    """
    if not bound.is_solvable() or percentile <= 0 or percentile >= 100:
        if percentile == 100:
            return float("inf")
        return float("inf") if not bound.is_solvable() else 0.0

    sigma_r = float(np.sqrt(float(np.trace(bound.covariance)) / 2.0))
    # Rayleigh inverse CDF
    factor = float(np.sqrt(-2.0 * np.log(1.0 - percentile / 100.0)))
    return sigma_r * factor + max(0.0, float(bias_m))


# ----- angular spread ----------------------------------------------------


def _angular_spread_deg(
    anchor_positions_2d: np.ndarray, tag_pos_2d: np.ndarray
) -> float:
    """How much of the compass the anchors span, as seen from the tag.

    Computed as `360° − largest_gap_between_adjacent_bearings`. **Larger =
    better** — anchors spread evenly cover more of the bearing circle, which
    means a position fix isn't dominated by one direction.

    Examples (with tag at the centre):
      - 4 anchors at the corners of a square → 270° (largest gap is 90°)
      - 3 collinear anchors with tag off the line → 90° (anchors span ~90°
        of bearings on the same side; the back-side gap is ~270°)
      - 1 anchor → 0° (no bearing spread; degenerate case)
      - 0 anchors → 0° (no anchors)

    The Settings constraint `angular_spread_min_deg` is the *minimum spread*
    the layout must achieve, i.e. anchors must cover ≥ that many degrees.
    """
    anchor_positions_2d = np.asarray(anchor_positions_2d, dtype=float).reshape(-1, 2)
    tag_pos_2d = np.asarray(tag_pos_2d, dtype=float).reshape(2)
    n = len(anchor_positions_2d)
    if n == 0 or n == 1:
        # Single bearing has no spread; the formula below also reduces to 0
        # for n=1, but be explicit to avoid relying on float arithmetic.
        return 0.0
    bearings = np.arctan2(
        anchor_positions_2d[:, 1] - tag_pos_2d[1],
        anchor_positions_2d[:, 0] - tag_pos_2d[0],
    )
    bearings = np.sort(np.degrees(bearings) % 360.0)
    gaps = np.diff(bearings)
    wrap_gap = (bearings[0] + 360.0) - bearings[-1]
    gaps = np.append(gaps, wrap_gap)
    return float(360.0 - float(np.max(gaps)))
