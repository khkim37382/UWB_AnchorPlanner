"""PhysicsTable precompute tests."""
from __future__ import annotations

import numpy as np
import pytest

from anchorplan.optimize import (
    build_physics_table,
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
    Wall,
    load_hardware_profile,
    load_material_library,
)


@pytest.fixture
def hardware():
    return load_hardware_profile()


@pytest.fixture
def materials():
    return load_material_library()


@pytest.fixture
def site() -> SiteModel:
    """Small open warehouse — easy to reason about by hand."""
    return SiteModel(
        project_name="tbl",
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
                    Point2D(x=15, y=0),
                    Point2D(x=15, y=10),
                    Point2D(x=0, y=10),
                ],
                mount_height_default_m=3.0,
            )
        ],
        walls=[
            Wall(id="south", p1=Point2D(x=0, y=0), p2=Point2D(x=15, y=0)),
            Wall(id="north", p1=Point2D(x=0, y=10), p2=Point2D(x=15, y=10)),
        ],
        manual_candidates=[
            ManualCandidate(
                id="far",
                x=200.0,
                y=200.0,
                mount_type="wall",
                mount_height_m=3.0,
            )
        ],
        reference_point=ReferencePoint(x=0, y=0, label="SW"),
        settings={"grid_spacing_m": 2.0},
    )


def test_table_shape(site, hardware, materials):
    candidates = generate_candidates(site, hardware)
    grid_points = sample_grid_points(site)
    tbl = build_physics_table(site, candidates, grid_points, hardware, materials)

    assert tbl.n_candidates == len(candidates) > 0
    assert tbl.n_grid_points == len(grid_points) > 0
    shape = (tbl.n_candidates, tbl.n_grid_points)
    assert tbl.detectable.shape == shape
    assert tbl.los_clear.shape == shape
    assert tbl.sigma_m.shape == shape
    assert tbl.bias_mean_m.shape == shape
    assert tbl.bias_sigma_m.shape == shape
    assert tbl.snr_db.shape == shape


def test_undetectable_candidates_get_inf_sigma(site, hardware, materials):
    """The 'far' manual candidate at (200, 200) is well outside max_range
    from every grid point — its entire row should be undetectable / ∞ σ."""
    candidates = generate_candidates(site, hardware)
    grid_points = sample_grid_points(site)
    tbl = build_physics_table(site, candidates, grid_points, hardware, materials)
    row = tbl.candidate_row("manual_far")
    assert not tbl.detectable[row].any()
    assert np.isinf(tbl.sigma_m[row]).all()


def test_detectable_candidates_have_finite_sigma(site, hardware, materials):
    candidates = generate_candidates(site, hardware)
    grid_points = sample_grid_points(site)
    tbl = build_physics_table(site, candidates, grid_points, hardware, materials)
    finite_mask = tbl.detectable
    assert finite_mask.any()
    assert np.isfinite(tbl.sigma_m[finite_mask]).all()
    # Sanity: SNR for detected links is above the hardware detection threshold.
    assert (tbl.snr_db[finite_mask] >= hardware.detection_threshold_snr_db - 1e-6).all()


def test_los_clear_implies_no_materials_crossed(site, hardware, materials):
    """If LOS is clear, bias_mean_m must be zero (no NLOS materials added)."""
    candidates = generate_candidates(site, hardware)
    grid_points = sample_grid_points(site)
    tbl = build_physics_table(site, candidates, grid_points, hardware, materials)
    los_mask = tbl.los_clear & tbl.detectable
    assert tbl.bias_mean_m[los_mask].max(initial=0.0) == 0.0


def test_index_helpers_round_trip(site, hardware, materials):
    candidates = generate_candidates(site, hardware)
    grid_points = sample_grid_points(site)
    tbl = build_physics_table(site, candidates, grid_points, hardware, materials)

    for cand in candidates:
        i = tbl.candidate_row(cand.id)
        assert tbl.candidates[i].id == cand.id
    for gp in grid_points:
        j = tbl.grid_point_col(gp.id)
        assert tbl.grid_points[j].id == gp.id
