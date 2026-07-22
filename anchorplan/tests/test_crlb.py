"""CRLB / position-bound tests.

Validates the closed-form bound against (a) hand-computed cases, (b) Monte
Carlo agreement on a well-conditioned 4-anchor square, and (c) degenerate
geometry handling.
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from anchorplan.physics import error_at_percentile, position_crlb_2d
from anchorplan.physics.crlb import _angular_spread_deg


def test_too_few_anchors_unsolvable():
    bound = position_crlb_2d(
        np.array([[0, 0], [10, 0]], dtype=float),
        np.array([0.1, 0.1]),
        np.array([5.0, 5.0]),
    )
    assert not bound.is_solvable()


def test_four_anchor_square_isotropic():
    """4-anchor square around tag with equal σ → isotropic covariance."""
    anchors = np.array([[0, 0], [20, 0], [20, 20], [0, 20]], dtype=float)
    sigmas = np.full(4, 0.10)
    tag = np.array([10.0, 10.0])

    bound = position_crlb_2d(anchors, sigmas, tag)
    assert bound.is_solvable()
    cov = bound.covariance
    # Symmetric and isotropic by symmetry
    assert cov[0, 1] == pytest.approx(0.0, abs=1e-9)
    assert cov[0, 0] == pytest.approx(cov[1, 1], abs=1e-9)
    # Variance per axis = σ² / (Σ u_x² over anchors) — for unit diagonals
    # u = (±1, ±1)/√2 so Σ u_x² = 2, w = 1/σ², J_xx = 2/σ², σ_x² = σ²/2
    assert cov[0, 0] == pytest.approx(0.10**2 / 2.0, rel=1e-6)


def test_four_anchor_square_rmse_and_percentile():
    anchors = np.array([[0, 0], [20, 0], [20, 20], [0, 20]], dtype=float)
    sigmas = np.full(4, 0.10)
    tag = np.array([10.0, 10.0])

    bound = position_crlb_2d(anchors, sigmas, tag)
    # trace = σ²; rmse = σ/√2 with our trace-over-2 convention → ~0.10/√2 = 0.0707
    assert bound.rmse_m == pytest.approx(0.10 / math.sqrt(2.0), rel=1e-3)

    p90 = error_at_percentile(bound, 90)
    p99 = error_at_percentile(bound, 99)
    assert p99 > p90 > 0


def test_crlb_agrees_with_monte_carlo():
    """Heuristic Monte Carlo: noisy ranges → LSQ → empirical p90 should
    track the CRLB-derived p90 within ~30%."""
    rng = np.random.default_rng(0)
    anchors = np.array([[0, 0, 3], [20, 0, 3], [20, 20, 3], [0, 20, 3]], dtype=float)
    true_tag = np.array([7.0, 12.0, 1.2])
    sigma = 0.10
    true_ranges = np.linalg.norm(anchors - true_tag, axis=1)

    from positioning.multilateration import solve_multilateration_2d  # noqa: I001

    errors = []
    for _ in range(2000):
        noisy = true_ranges + rng.normal(0.0, sigma, size=4)
        est, _ = solve_multilateration_2d(
            anchors, noisy, np.full(4, sigma), tag_z=1.2
        )
        errors.append(np.linalg.norm(est - true_tag[:2]))
    p90_mc = float(np.percentile(errors, 90))

    bound = position_crlb_2d(anchors[:, :2], np.full(4, sigma), true_tag[:2])
    p90_crlb = error_at_percentile(bound, 90)
    # CRLB is a *bound* — LSQ may exceed it slightly; loose tolerance.
    assert p90_crlb <= p90_mc * 1.1
    assert p90_crlb >= p90_mc * 0.5


def test_infinite_sigma_treated_as_missing_anchor():
    """If one anchor's σ is ∞, the CRLB should drop to the remaining N-1."""
    anchors = np.array([[0, 0], [20, 0], [20, 20], [0, 20]], dtype=float)
    sigmas = np.array([0.1, 0.1, 0.1, float("inf")])
    tag = np.array([10.0, 10.0])

    bound = position_crlb_2d(anchors, sigmas, tag)
    bound_ref = position_crlb_2d(anchors[:3], sigmas[:3], tag)
    assert bound.is_solvable()
    assert bound.rmse_m == pytest.approx(bound_ref.rmse_m, rel=1e-9)


def test_one_anchor_drops_below_three_unsolvable():
    anchors = np.array([[0, 0], [20, 0], [20, 20], [0, 20]], dtype=float)
    sigmas = np.array([0.1, 0.1, float("inf"), float("inf")])
    bound = position_crlb_2d(anchors, sigmas, np.array([10.0, 10.0]))
    assert not bound.is_solvable()


def test_angular_spread_full_square():
    """4 anchors around the tag → 270° spread (largest gap is 90°)."""
    anchors = np.array([[0, 0], [20, 0], [20, 20], [0, 20]], dtype=float)
    tag = np.array([10.0, 10.0])
    assert _angular_spread_deg(anchors, tag) == pytest.approx(270.0, abs=0.5)


def test_angular_spread_collinear_anchors():
    """3 collinear anchors with tag directly off the line — bearings are
    symmetric 225°/270°/315°, largest gap is 270° (the unoccupied side),
    so spread = 360° − 270° = 90°."""
    anchors = np.array([[0, 0], [10, 0], [20, 0]], dtype=float)
    tag = np.array([10.0, 10.0])
    assert _angular_spread_deg(anchors, tag) == pytest.approx(90.0, abs=0.5)


def test_angular_spread_empty_anchor_set():
    """0 anchors → 0° spread."""
    anchors = np.zeros((0, 2), dtype=float)
    tag = np.array([5.0, 5.0])
    assert _angular_spread_deg(anchors, tag) == 0.0


def test_angular_spread_single_anchor():
    """1 anchor → 0° spread (the formula reduces to 360 - 360 = 0)."""
    anchors = np.array([[10.0, 5.0]], dtype=float)
    tag = np.array([0.0, 0.0])
    assert _angular_spread_deg(anchors, tag) == 0.0


def test_angular_spread_two_anchors_opposite():
    """2 anchors at opposite bearings (0° and 180° from tag) → both gaps are
    180°, so spread = 360 − 180 = 180°."""
    anchors = np.array([[10.0, 0.0], [-10.0, 0.0]], dtype=float)
    tag = np.array([0.0, 0.0])
    assert _angular_spread_deg(anchors, tag) == pytest.approx(180.0, abs=0.5)


def test_angular_spread_two_anchors_quarter_apart():
    """Two anchors 90° apart in bearing → largest gap is 270°, spread = 90°."""
    anchors = np.array([[10.0, 0.0], [0.0, 10.0]], dtype=float)
    tag = np.array([0.0, 0.0])
    assert _angular_spread_deg(anchors, tag) == pytest.approx(90.0, abs=0.5)


def test_error_at_percentile_extremes():
    bound = position_crlb_2d(
        np.array([[0, 0], [20, 0], [20, 20], [0, 20]], dtype=float),
        np.full(4, 0.10),
        np.array([10.0, 10.0]),
    )
    assert error_at_percentile(bound, 50) > 0
    assert error_at_percentile(bound, 99.9) > error_at_percentile(bound, 90)
    assert math.isinf(error_at_percentile(bound, 100))


def test_bias_term_adds_to_percentile():
    bound = position_crlb_2d(
        np.array([[0, 0], [20, 0], [20, 20], [0, 20]], dtype=float),
        np.full(4, 0.10),
        np.array([10.0, 10.0]),
    )
    base = error_at_percentile(bound, 90)
    with_bias = error_at_percentile(bound, 90, bias_m=0.5)
    assert with_bias == pytest.approx(base + 0.5, rel=1e-6)
