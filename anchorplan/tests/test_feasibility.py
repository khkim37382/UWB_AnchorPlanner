"""Feasibility pre-flight tests."""
from __future__ import annotations

import pytest

from anchorplan.feasibility import run_preflight
from anchorplan.optimize import generate_candidates, optimize, sample_grid_points
from anchorplan.schema import (
    Blueprint,
    Constraints,
    ManualCandidate,
    Obstacle,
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


def _valid_site(**overrides) -> SiteModel:
    defaults = dict(
        project_name="t",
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
                    Point2D(x=20, y=0),
                    Point2D(x=20, y=15),
                    Point2D(x=0, y=15),
                ],
                mount_height_default_m=3.0,
            )
        ],
        walls=[Wall(id="w", p1=Point2D(x=0, y=0), p2=Point2D(x=20, y=0))],
        reference_point=ReferencePoint(x=0, y=0, label="SW"),
        settings={"grid_spacing_m": 2.0},
    )
    defaults.update(overrides)
    return SiteModel(**defaults)


def _codes(report) -> set[str]:
    return {w.code for w in report.warnings}


# ----- site-only checks -----------------------------------------------


def test_no_tracking_zone_is_blocker(hardware, materials):
    site = _valid_site(tracking_zones=[])
    report = run_preflight(site, hardware, materials)
    assert "no_tracking_zone" in _codes(report)
    assert report.has_blockers


def test_unknown_hardware_profile_is_blocker(hardware, materials):
    site = _valid_site(hardware_profile_id="nonexistent")
    report = run_preflight(site, hardware, materials)
    assert "unknown_hardware_profile" in _codes(report)
    assert report.has_blockers


def test_unknown_default_material_is_blocker(hardware, materials):
    site = _valid_site(default_material_id="not_a_material")
    report = run_preflight(site, hardware, materials)
    assert "unknown_default_material" in _codes(report)
    assert report.has_blockers


def test_referenced_material_missing_is_warning(hardware, materials):
    site = _valid_site(
        walls=[
            Wall(
                id="w",
                p1=Point2D(x=0, y=0),
                p2=Point2D(x=20, y=0),
                material_id="unobtainium",
            )
        ]
    )
    report = run_preflight(site, hardware, materials)
    assert "referenced_material_missing" in _codes(report)
    assert not report.has_blockers


def test_obstacle_dominating_tracking_zone_is_warning(hardware, materials):
    site = _valid_site(
        obstacles=[
            Obstacle(
                id="huge",
                polygon=[
                    Point2D(x=0, y=0),
                    Point2D(x=18, y=0),
                    Point2D(x=18, y=14),
                    Point2D(x=0, y=14),
                ],
                material_id="metal",
                object_type="machine",
            )
        ]
    )
    report = run_preflight(site, hardware, materials)
    assert "obstacle_dominates_tracking_zone" in _codes(report)


def test_valid_site_has_no_warnings(hardware, materials):
    site = _valid_site()
    report = run_preflight(site, hardware, materials)
    assert not report.has_blockers
    # No-op valid site should at most produce info-level warnings
    blockers_and_warnings = [w for w in report.warnings if w.severity != "info"]
    assert blockers_and_warnings == []


# ----- post-candidate checks ------------------------------------------


def test_forced_id_not_in_candidates_is_blocker(hardware, materials):
    site = _valid_site(
        constraints=Constraints(forced_candidate_ids=["definitely_not_a_candidate"])
    )
    cands = generate_candidates(site, hardware)
    pts = sample_grid_points(site)
    report = run_preflight(site, hardware, materials, cands, pts)
    assert "forced_id_not_in_candidates" in _codes(report)
    assert report.has_blockers


def test_banned_id_not_in_candidates_is_info(hardware, materials):
    site = _valid_site(
        constraints=Constraints(banned_candidate_ids=["ghost"])
    )
    cands = generate_candidates(site, hardware)
    pts = sample_grid_points(site)
    report = run_preflight(site, hardware, materials, cands, pts)
    codes = _codes(report)
    assert "banned_id_not_in_candidates" in codes
    # Info-only should not block
    info_warnings = [w for w in report.warnings if w.code == "banned_id_not_in_candidates"]
    assert info_warnings[0].severity == "info"


def test_no_candidates_generated_is_blocker(hardware, materials):
    """Ban every candidate → empty pool."""
    site = _valid_site()
    cands = generate_candidates(site, hardware)
    site2 = site.model_copy(
        update={
            "constraints": Constraints(banned_candidate_ids=[c.id for c in cands])
        }
    )
    cands2 = generate_candidates(site2, hardware)
    pts = sample_grid_points(site2)
    report = run_preflight(site2, hardware, materials, cands2, pts)
    assert "no_candidates_generated" in _codes(report)
    assert report.has_blockers


def test_candidate_count_below_visibility_floor_is_blocker(hardware, materials):
    """Site with one tiny wall (1 candidate at the endpoint) < required_detectable=4."""
    site = _valid_site(
        walls=[Wall(id="w", p1=Point2D(x=0, y=0), p2=Point2D(x=0.5, y=0))],
    )
    # Isolate the wall-candidate-count case: ceiling mounting (on by default)
    # would otherwise fill the tracking zone with a grid of candidates.
    site.settings.ceiling_mount_enabled = False
    cands = generate_candidates(site, hardware)
    pts = sample_grid_points(site)
    assert len(cands) < site.settings.required_detectable
    report = run_preflight(site, hardware, materials, cands, pts)
    assert "candidate_count_below_visibility_floor" in _codes(report)
    assert report.has_blockers


def test_unreachable_grid_points_is_warning_with_short_range(hardware, materials):
    """If the only candidate is far enough that it can't reach any grid
    point within max_range, every point is unreachable."""
    # The valid site has a wall at the south edge of a 20×15m zone. Force
    # max_range very small.
    from anchorplan.schema.hardware import HardwareProfile

    tight_hw = HardwareProfile.model_validate(
        {**hardware.model_dump(), "max_range_m": 0.5}
    )
    site = _valid_site()
    cands = generate_candidates(site, tight_hw)
    pts = sample_grid_points(site)
    report = run_preflight(site, tight_hw, materials, cands, pts)
    assert "unreachable_grid_points" in _codes(report)


# ----- end-to-end via optimize() --------------------------------------


def test_optimize_halts_on_blocker_by_default(hardware, materials):
    site = _valid_site(tracking_zones=[])
    result = optimize(site, hardware, materials)
    assert result.halted_by_preflight
    assert result.feasibility.has_blockers
    assert result.evaluation is None
    assert result.selected_candidates == []


def test_optimize_proceeds_with_halt_on_blockers_false(hardware, materials):
    """Disabling the halt allows the optimizer to attempt — though usually
    fail — on a site with a blocker."""
    site = _valid_site(
        constraints=Constraints(forced_candidate_ids=["nope"])
    )
    result = optimize(site, hardware, materials, halt_on_blockers=False)
    assert not result.halted_by_preflight
    assert result.feasibility.has_blockers
    # Optimizer ran; whether it passed depends on the underlying site, but it
    # at least returned a non-None evaluation
    assert result.evaluation is not None


def test_optimize_returns_feasibility_on_clean_site(hardware, materials):
    site = _valid_site()
    result = optimize(site, hardware, materials)
    assert not result.halted_by_preflight
    assert not result.feasibility.has_blockers
    # No tracking_zone is far away enough to make this a blocker, but
    # otherwise this should be a clean run
    assert result.evaluation is not None
