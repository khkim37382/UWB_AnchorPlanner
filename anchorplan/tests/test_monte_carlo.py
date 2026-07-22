"""Monte Carlo validator tests."""
from __future__ import annotations

import numpy as np
import pytest

from anchorplan.optimize import (
    build_physics_table,
    evaluate_layout,
    generate_candidates,
    sample_grid_points,
)
from anchorplan.schema import (
    Blueprint,
    ManualCandidate,
    Point2D,
    ReferencePoint,
    Scale,
    ScaleLine,
    SiteModel,
    Tag,
    TrackingZone,
    load_hardware_profile,
    load_material_library,
)
from anchorplan.validate import monte_carlo_validate


@pytest.fixture
def hardware():
    return load_hardware_profile()


@pytest.fixture
def materials():
    return load_material_library()


def _square_with_corners(side: float = 20.0, grid: float = 4.0) -> SiteModel:
    return SiteModel(
        project_name="mc-test",
        blueprint=Blueprint(
            image_filename="b.png",
            scale=Scale(
                real_per_px=0.05,
                scale_line=ScaleLine(x1=0, y1=0, x2=100, y2=0, real_distance=5.0),
            ),
        ),
        tag=Tag(type="worker-worn", height_m=1.2),
        tracking_zones=[
            TrackingZone(
                id="tz",
                polygon=[
                    Point2D(x=0, y=0),
                    Point2D(x=side, y=0),
                    Point2D(x=side, y=side),
                    Point2D(x=0, y=side),
                ],
                mount_height_default_m=3.0,
            )
        ],
        manual_candidates=[
            ManualCandidate(id="c1", x=0, y=0, mount_type="wall", mount_height_m=3.0),
            ManualCandidate(id="c2", x=side, y=0, mount_type="wall", mount_height_m=3.0),
            ManualCandidate(id="c3", x=side, y=side, mount_type="wall", mount_height_m=3.0),
            ManualCandidate(id="c4", x=0, y=side, mount_type="wall", mount_height_m=3.0),
        ],
        reference_point=ReferencePoint(x=0, y=0, label="SW"),
        settings={"grid_spacing_m": grid},
    )


def _build_table(site, hw, mats):
    cands = generate_candidates(site, hw)
    pts = sample_grid_points(site)
    return cands, pts, build_physics_table(site, cands, pts, hw, mats)


def test_mc_passes_on_4_corner_square(hardware, materials):
    site = _square_with_corners(side=20.0, grid=4.0)
    _, _, table = _build_table(site, hardware, materials)
    ids = ["manual_c1", "manual_c2", "manual_c3", "manual_c4"]

    mc = monte_carlo_validate(
        table, ids, site, n_trials=100, rng=np.random.default_rng(0)
    )
    assert mc.passes_site
    assert mc.outage_pct == 0.0
    assert mc.n_anchors == 4
    assert all(t.target_passes_site for t in mc.per_target)


def test_mc_outage_when_too_few_anchors(hardware, materials):
    """2 anchors → every grid point is in outage."""
    site = _square_with_corners(side=20.0, grid=4.0)
    _, _, table = _build_table(site, hardware, materials)

    mc = monte_carlo_validate(
        table,
        ["manual_c1", "manual_c2"],
        site,
        n_trials=20,
        rng=np.random.default_rng(0),
    )
    assert not mc.passes_site
    assert mc.outage_pct == 100.0
    for p in mc.per_point:
        assert p.detectable_anchor_count <= 2
        assert p.n_solved == 0
        assert np.isinf(p.p90_error_m)


def test_mc_deterministic_with_seeded_rng(hardware, materials):
    site = _square_with_corners(side=20.0, grid=4.0)
    _, _, table = _build_table(site, hardware, materials)
    ids = ["manual_c1", "manual_c2", "manual_c3", "manual_c4"]

    a = monte_carlo_validate(
        table, ids, site, n_trials=50, rng=np.random.default_rng(42)
    )
    b = monte_carlo_validate(
        table, ids, site, n_trials=50, rng=np.random.default_rng(42)
    )
    # Per-point p90 arrays should match exactly
    assert np.array_equal(a.p90_array, b.p90_array, equal_nan=True)
    assert np.array_equal(a.p99_array, b.p99_array, equal_nan=True)


def test_mc_tracks_crlb_within_loose_band(hardware, materials):
    """Observed p90 on a clean 4-corner square should be within ~3× the
    CRLB prediction across most grid points. (Looseness accounts for the
    LSQ being a non-linear estimator that doesn't always achieve the bound,
    and for the calibration σ contributing measurement noise on top of the
    bound's σ_thermal term.)"""
    site = _square_with_corners(side=20.0, grid=4.0)
    _, _, table = _build_table(site, hardware, materials)
    ids = ["manual_c1", "manual_c2", "manual_c3", "manual_c4"]

    crlb_eval = evaluate_layout(ids, table, site)
    mc = monte_carlo_validate(
        table, ids, site, n_trials=400, rng=np.random.default_rng(0)
    )

    # Compare per-target p-th percentile errors
    target_index_p90 = next(
        i for i, t in enumerate(site.settings.accuracy_targets) if t.percentile == 90
    )

    # Across all solvable points: observed_p90 should be within [0.3×, 3×] CRLB-p90
    crlb_p90s = []
    obs_p90s = []
    for ev, mp in zip(crlb_eval.per_point, mc.per_point):
        if not ev.crlb_solvable or mp.n_solved == 0:
            continue
        crlb_p90s.append(ev.errors_at_targets_m[target_index_p90])
        obs_p90s.append(mp.p90_error_m)

    crlb_p90s = np.array(crlb_p90s)
    obs_p90s = np.array(obs_p90s)
    ratio = obs_p90s / np.maximum(crlb_p90s, 1e-6)

    # Most ratios should be in (0.3, 3.0); allow a few outliers (~5%)
    within = ((ratio > 0.3) & (ratio < 3.0)).sum()
    assert within / len(ratio) > 0.95


def test_mc_handles_empty_selection(hardware, materials):
    site = _square_with_corners()
    _, _, table = _build_table(site, hardware, materials)
    mc = monte_carlo_validate(table, [], site, n_trials=10)
    assert not mc.passes_site
    assert mc.outage_pct == 100.0
    assert mc.n_anchors == 0
    for p in mc.per_point:
        assert p.n_solved == 0


def test_mc_arrays_shape_matches_grid(hardware, materials):
    site = _square_with_corners()
    _, _, table = _build_table(site, hardware, materials)
    ids = ["manual_c1", "manual_c2", "manual_c3", "manual_c4"]
    mc = monte_carlo_validate(
        table, ids, site, n_trials=20, rng=np.random.default_rng(0)
    )
    assert mc.p90_array.shape == (table.n_grid_points,)
    assert mc.p99_array.shape == (table.n_grid_points,)
    assert mc.worst_array.shape == (table.n_grid_points,)
    assert mc.mean_array.shape == (table.n_grid_points,)
