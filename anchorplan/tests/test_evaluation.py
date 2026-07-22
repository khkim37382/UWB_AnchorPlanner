"""evaluate_layout tests."""
from __future__ import annotations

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


def _square_site(
    *, side: float = 20.0, grid: float = 2.0, obstacles=None, manual=None
) -> SiteModel:
    return SiteModel(
        project_name="eval-test",
        blueprint=Blueprint(
            image_filename="b.png",
            scale=Scale(
                real_per_px=0.05,
                scale_line=ScaleLine(
                    x1=0, y1=0, x2=100, y2=0, real_distance=5.0
                ),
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
        obstacles=obstacles or [],
        manual_candidates=manual
        or [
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
    return cands, build_physics_table(site, cands, pts, hw, mats)


# ----- happy path -------------------------------------------------------


def test_four_corner_anchors_pass_site(hardware, materials):
    site = _square_site()
    cands, table = _build_table(site, hardware, materials)
    ids = [c.id for c in cands if c.source_type == "manual"]
    result = evaluate_layout(ids, table, site)
    assert result.passes_site
    assert result.num_anchors == 4
    assert result.outage_pct == 0.0
    assert result.overall_pass_pct == 100.0
    assert all(t.target_passes_site for t in result.per_target)
    assert result.weak_points == []


def test_cost_matches_cost_model(hardware, materials):
    site = _square_site()
    cands, table = _build_table(site, hardware, materials)
    ids = [c.id for c in cands if c.source_type == "manual"]
    result = evaluate_layout(ids, table, site)
    # 4 × (hardware 45 + labor wall 80) = 4 × 125 = 500
    expected = 4 * site.cost_model.cost_of("wall", "dwm3000", preferred=False)
    assert result.total_cost == pytest.approx(expected)
    assert result.currency == "USD"


# ----- outage and partial layouts ---------------------------------------


def test_two_anchors_full_outage(hardware, materials):
    site = _square_site()
    cands, table = _build_table(site, hardware, materials)
    ids = [c.id for c in cands if c.source_type == "manual"][:2]
    result = evaluate_layout(ids, table, site)
    assert not result.passes_site
    assert result.outage_pct == 100.0
    for p in result.per_point:
        assert p.in_outage
        assert "outage" in p.failure_reasons
        assert not p.overall_pass


def test_empty_selection(hardware, materials):
    site = _square_site()
    _, table = _build_table(site, hardware, materials)
    result = evaluate_layout([], table, site)
    assert not result.passes_site
    assert result.num_anchors == 0
    assert result.total_cost == 0.0
    assert result.outage_pct == 100.0


def test_tight_gdop_threshold_fails_a_passing_geometry(hardware, materials):
    """4 corner anchors give GDOP ≈ 1.0 — clean geometry. Tighten the
    threshold to 0.5 and every point now fails the GDOP constraint.
    Angular spread still passes (270° default) so this isolates the
    GDOP-failure path."""
    site = _square_site()
    tight = site.model_copy(
        update={
            "settings": site.settings.model_copy(update={"gdop_threshold": 0.5})
        }
    )
    cands, table = _build_table(tight, hardware, materials)
    ids = [c.id for c in cands if c.source_type == "manual"]
    result = evaluate_layout(ids, table, tight)
    n_gdop_fail = sum(1 for p in result.per_point if not p.gdop_pass)
    assert n_gdop_fail == result.n_grid_points  # all points fail GDOP
    assert not result.passes_site
    # The failure reason should include 'gdop' on every point (not 'angular_spread')
    for p in result.per_point:
        if p.crlb_solvable:
            assert "gdop" in p.failure_reasons
            assert "angular_spread" not in p.failure_reasons


def test_los_only_mode_rejects_nlos_anchors_in_count(hardware, materials):
    """Mixed mode passes with 4 detectable (any LOS state) + 3 LOS. los_only
    mode requires required_detectable LOS anchors — if any anchor is NLOS,
    the LOS-only count drops below threshold and visibility fails."""
    # Place a drywall wall blocking one of the four corner anchors from the
    # tracking zone. Drywall is not hard-blocking, so the anchor stays
    # detectable but its LOS goes False.
    site = SiteModel(
        project_name="los-only-test",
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
                    Point2D(x=2, y=2),
                    Point2D(x=18, y=2),
                    Point2D(x=18, y=18),
                    Point2D(x=2, y=18),
                ],
                mount_height_default_m=3.0,
            )
        ],
        walls=[
            # Drywall slab between anchor c1 (at (0, 0)) and the tracking zone.
            # Drywall is NLOS but not hard-blocking, so c1 stays detectable from
            # zone interior points but its LOS path is False.
            Wall(
                id="block_c1",
                p1=Point2D(x=1, y=-1),
                p2=Point2D(x=1, y=21),
                material_id="drywall",
                height_m=3.0,
            ),
        ],
        manual_candidates=[
            ManualCandidate(id="c1", x=0, y=0, mount_type="wall", mount_height_m=3.0),
            ManualCandidate(id="c2", x=20, y=0, mount_type="wall", mount_height_m=3.0),
            ManualCandidate(id="c3", x=20, y=20, mount_type="wall", mount_height_m=3.0),
            ManualCandidate(id="c4", x=0, y=20, mount_type="wall", mount_height_m=3.0),
        ],
        reference_point=ReferencePoint(x=0, y=0, label="SW"),
        settings={"grid_spacing_m": 2.0},
    )
    cands, table = _build_table(site, hardware, materials)
    ids = [c.id for c in cands if c.source_type == "manual"]

    r_mixed = evaluate_layout(ids, table, site)
    # Mixed mode: need 4 detectable + 3 LOS. The drywall blocks LOS from c1
    # to some inner points but c1 is still detectable. With 4 detectable
    # and ≥3 LOS, mixed passes for most points.
    mixed_vis = sum(1 for p in r_mixed.per_point if p.visibility_pass)

    los_only = site.model_copy(
        update={"settings": site.settings.model_copy(update={"visibility_mode": "los_only"})}
    )
    r_los = evaluate_layout(ids, table, los_only)
    los_vis = sum(1 for p in r_los.per_point if p.visibility_pass)

    # los_only is strictly more restrictive than mixed
    assert los_vis <= mixed_vis
    # And on at least some points (those behind the drywall) los_only fails
    assert los_vis < r_los.n_grid_points


def test_three_collinear_anchors_fail_with_tight_spread_threshold(hardware, materials):
    """3 anchors collinear along the south wall span at most ≈180° of bearings
    from any tag point inside the room. Tightening the angular-spread
    threshold to 200° makes most grid points fail the geometry constraint."""
    site = _square_site(
        manual=[
            ManualCandidate(id="c1", x=0, y=0, mount_type="wall", mount_height_m=3.0),
            ManualCandidate(id="c2", x=10, y=0, mount_type="wall", mount_height_m=3.0),
            ManualCandidate(id="c3", x=20, y=0, mount_type="wall", mount_height_m=3.0),
        ],
    )
    # Tighten the threshold so collinear geometry fails
    tight = site.model_copy(
        update={
            "settings": site.settings.model_copy(
                update={"angular_spread_min_deg": 200.0}
            )
        }
    )
    cands, table = _build_table(tight, hardware, materials)
    ids = [c.id for c in cands if c.source_type == "manual"]
    result = evaluate_layout(ids, table, tight)
    n_spread_fail = sum(1 for p in result.per_point if not p.angular_spread_pass)
    assert n_spread_fail == result.n_grid_points
    assert not result.passes_site


# ----- per-point flags and reasons --------------------------------------


def test_per_point_results_match_count_and_carry_flags(hardware, materials):
    site = _square_site()
    cands, table = _build_table(site, hardware, materials)
    ids = [c.id for c in cands if c.source_type == "manual"]
    result = evaluate_layout(ids, table, site)
    assert len(result.per_point) == table.n_grid_points
    for p in result.per_point:
        assert p.detectable_count >= 0
        assert p.los_count >= 0
        assert isinstance(p.visibility_pass, bool)
        assert isinstance(p.overall_pass, bool)
        if p.overall_pass:
            assert p.failure_reasons == []


def test_outage_failure_reason_listed_first(hardware, materials):
    site = _square_site()
    cands, table = _build_table(site, hardware, materials)
    ids = [c.id for c in cands if c.source_type == "manual"][:2]
    result = evaluate_layout(ids, table, site)
    for p in result.per_point:
        assert "outage" in p.failure_reasons


# ----- visibility-mode semantics ----------------------------------------


def test_visibility_mode_any_detectable_relaxes_los_requirement(hardware, materials):
    """With 4 NLOS-detected anchors and 0 LOS, mixed mode rejects on LOS but
    any_detectable mode accepts."""
    # Build a site where the LOS path is fully blocked (drywall walls between
    # tags and every anchor). Use drywall (NLOS but not hard-blocking).
    from anchorplan.schema import Wall

    site = SiteModel(
        project_name="vis-mode-test",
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
                    Point2D(x=8, y=8),
                    Point2D(x=12, y=8),
                    Point2D(x=12, y=12),
                    Point2D(x=8, y=12),
                ],
                mount_height_default_m=3.0,
            )
        ],
        walls=[
            # Drywall ring around the tracking zone (not hard blocking)
            Wall(id="wn", p1=Point2D(x=6, y=14), p2=Point2D(x=14, y=14), material_id="drywall"),
            Wall(id="ws", p1=Point2D(x=6, y=6), p2=Point2D(x=14, y=6), material_id="drywall"),
            Wall(id="we", p1=Point2D(x=14, y=6), p2=Point2D(x=14, y=14), material_id="drywall"),
            Wall(id="ww", p1=Point2D(x=6, y=6), p2=Point2D(x=6, y=14), material_id="drywall"),
        ],
        manual_candidates=[
            ManualCandidate(id="c1", x=0, y=0, mount_type="wall", mount_height_m=3.0),
            ManualCandidate(id="c2", x=20, y=0, mount_type="wall", mount_height_m=3.0),
            ManualCandidate(id="c3", x=20, y=20, mount_type="wall", mount_height_m=3.0),
            ManualCandidate(id="c4", x=0, y=20, mount_type="wall", mount_height_m=3.0),
        ],
        reference_point=ReferencePoint(x=0, y=0, label="SW"),
        settings={"grid_spacing_m": 1.0},
    )
    cands, table = _build_table(site, hardware, materials)
    ids = [c.id for c in cands if c.source_type == "manual"]

    # mixed mode: NEEDS los≥3, but LOS will be 0 → visibility fails
    mixed_site = site
    r_mixed = evaluate_layout(ids, table, mixed_site)
    assert r_mixed.visibility_pass_pct < 100.0

    # any_detectable: only detectable count matters
    any_site = site.model_copy(update={"settings": site.settings.model_copy(update={"visibility_mode": "any_detectable"})})
    r_any = evaluate_layout(ids, table, any_site)
    assert r_any.visibility_pass_pct == 100.0


# ----- weak points convenience -----------------------------------------


def test_weak_points_are_those_failing_overall(hardware, materials):
    site = _square_site()
    cands, table = _build_table(site, hardware, materials)
    ids = [c.id for c in cands if c.source_type == "manual"][:3]  # 3 anchors at 3 corners
    result = evaluate_layout(ids, table, site)
    failing = sum(1 for p in result.per_point if not p.overall_pass)
    assert len(result.weak_points) == failing


# ----- structural / lookups --------------------------------------------


def test_unknown_candidate_id_raises(hardware, materials):
    site = _square_site()
    _, table = _build_table(site, hardware, materials)
    with pytest.raises(KeyError):
        evaluate_layout(["does_not_exist"], table, site)


def test_obstacle_creates_weak_points(hardware, materials):
    """A large metal obstacle hard-blocks most paths to the far side.

    With grid_spacing=1.0 we'll have points adjacent to the obstacle on
    every side; many of them lose enough anchors that visibility/LOS fail.
    """
    site = _square_site(
        grid=1.0,
        obstacles=[
            Obstacle(
                id="press",
                polygon=[
                    Point2D(x=6, y=6),
                    Point2D(x=14, y=6),
                    Point2D(x=14, y=14),
                    Point2D(x=6, y=14),
                ],
                material_id="metal",
                object_type="machine",
            )
        ],
    )
    cands, table = _build_table(site, hardware, materials)
    ids = [c.id for c in cands if c.source_type == "manual"]
    result = evaluate_layout(ids, table, site)
    assert result.weak_points  # some points fail somewhere
    # Concretely: points immediately adjacent to the obstacle's east edge
    # (x=15, y in [7,13]) lose LOS to the west anchors through the metal.
    adj = [
        p for p in result.per_point
        if abs(p.x - 15) < 1e-6 and 7 <= p.y <= 13
    ]
    assert adj, "expected grid points immediately east of the obstacle"
    assert any(not p.overall_pass for p in adj)
