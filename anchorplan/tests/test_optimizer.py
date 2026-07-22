"""Greedy + local-search + end-to-end optimizer tests."""
from __future__ import annotations

import pytest

from anchorplan.optimize import (
    build_physics_table,
    evaluate_layout,
    generate_candidates,
    greedy_construct,
    local_search,
    optimize,
    sample_grid_points,
)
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


def _open_room(side: float = 30.0, grid: float = 2.0, wall_spacing: float = 5.0) -> SiteModel:
    """Open rectangular room with walls on all four sides."""
    return SiteModel(
        project_name="open-room",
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
        walls=[
            Wall(id="ws", p1=Point2D(x=0, y=0), p2=Point2D(x=side, y=0)),
            Wall(id="wn", p1=Point2D(x=0, y=side), p2=Point2D(x=side, y=side)),
            Wall(id="ww", p1=Point2D(x=0, y=0), p2=Point2D(x=0, y=side)),
            Wall(id="we", p1=Point2D(x=side, y=0), p2=Point2D(x=side, y=side)),
        ],
        reference_point=ReferencePoint(x=0, y=0, label="SW"),
        settings={"grid_spacing_m": grid, "wall_candidate_spacing_m": wall_spacing},
    )


# ----- greedy -----------------------------------------------------------


def test_greedy_finds_passing_layout(hardware, materials):
    site = _open_room()
    cands = generate_candidates(site, hardware)
    pts = sample_grid_points(site)
    table = build_physics_table(site, cands, pts, hardware, materials)

    result = greedy_construct(table, site)
    assert result.evaluation.passes_site
    assert result.termination_reason == "site_pass"
    assert result.iterations >= 4  # at least 4 anchors needed for visibility


def test_greedy_respects_forced_candidates(hardware, materials):
    """A forced manual candidate must always appear in the final selection."""
    site = _open_room().model_copy(
        update={
            "manual_candidates": [
                ManualCandidate(
                    id="must",
                    x=15.0,
                    y=15.0,
                    mount_type="ceiling",
                    mount_height_m=4.5,
                    preferred=True,
                )
            ],
            "constraints": Constraints(forced_candidate_ids=["manual_must"]),
        }
    )
    cands = generate_candidates(site, hardware)
    pts = sample_grid_points(site)
    table = build_physics_table(site, cands, pts, hardware, materials)

    result = greedy_construct(table, site)
    assert "manual_must" in result.selected_candidate_ids
    # Forced is the very first entry
    assert result.selected_candidate_ids[0] == "manual_must"


def test_greedy_max_anchors_cap(hardware, materials):
    site = _open_room()
    cands = generate_candidates(site, hardware)
    pts = sample_grid_points(site)
    table = build_physics_table(site, cands, pts, hardware, materials)

    result = greedy_construct(table, site, max_anchors=2)
    assert len(result.selected_candidate_ids) <= 2
    assert result.termination_reason in ("max_anchors", "site_pass", "no_improvement")


def test_greedy_empty_candidates_terminates_cleanly(hardware, materials):
    """If every candidate is banned, greedy returns immediately with the
    empty selection."""
    site = _open_room()
    cands = generate_candidates(site, hardware)
    all_ids = [c.id for c in cands]
    # Ban every candidate
    banned_site = site.model_copy(
        update={"constraints": Constraints(banned_candidate_ids=all_ids)}
    )
    cands2 = generate_candidates(banned_site, hardware)
    pts = sample_grid_points(banned_site)
    table = build_physics_table(banned_site, cands2, pts, hardware, materials)

    result = greedy_construct(table, banned_site)
    assert result.selected_candidate_ids == []
    assert result.termination_reason == "empty_candidates"


# ----- local search -----------------------------------------------------


def test_local_search_no_op_on_failing_layout(hardware, materials):
    """If the layout doesn't pass, refinement returns it unchanged."""
    site = _open_room()
    cands = generate_candidates(site, hardware)
    pts = sample_grid_points(site)
    table = build_physics_table(site, cands, pts, hardware, materials)

    # Pick 2 anchors — guaranteed to be in outage
    failing_ids = [cands[0].id, cands[1].id]
    refined = local_search(failing_ids, table, site)
    assert refined.selected_candidate_ids == failing_ids
    assert refined.removes == 0
    assert refined.swaps == 0


def test_local_search_drops_redundant_anchors(hardware, materials):
    """Add an extra anchor to a passing greedy result and watch refinement
    remove it."""
    site = _open_room()
    cands = generate_candidates(site, hardware)
    pts = sample_grid_points(site)
    table = build_physics_table(site, cands, pts, hardware, materials)

    greedy = greedy_construct(table, site)
    assert greedy.evaluation.passes_site

    # Inject an unselected candidate as redundant
    unselected = next(
        c.id for c in cands if c.id not in greedy.selected_candidate_ids
    )
    bloated = greedy.selected_candidate_ids + [unselected]
    # Verify the bloated layout still passes
    assert evaluate_layout(bloated, table, site).passes_site

    refined = local_search(bloated, table, site)
    assert refined.evaluation.passes_site
    assert len(refined.selected_candidate_ids) <= len(bloated)
    assert refined.removes >= 1
    assert refined.evaluation.total_cost <= evaluate_layout(bloated, table, site).total_cost


def test_local_search_preserves_forced(hardware, materials):
    """Refinement must never remove a forced anchor."""
    site = _open_room().model_copy(
        update={
            "manual_candidates": [
                ManualCandidate(
                    id="must",
                    x=15.0,
                    y=15.0,
                    mount_type="ceiling",
                    mount_height_m=4.5,
                )
            ],
            "constraints": Constraints(forced_candidate_ids=["manual_must"]),
        }
    )
    cands = generate_candidates(site, hardware)
    pts = sample_grid_points(site)
    table = build_physics_table(site, cands, pts, hardware, materials)

    greedy = greedy_construct(table, site)
    refined = local_search(greedy.selected_candidate_ids, table, site)
    assert "manual_must" in refined.selected_candidate_ids


def test_local_search_preserves_locked(hardware, materials):
    """Locked anchors (e.g. existing field deployments) must not be touched."""
    site = _open_room()
    cands = generate_candidates(site, hardware)
    pts = sample_grid_points(site)
    table = build_physics_table(site, cands, pts, hardware, materials)

    greedy = greedy_construct(table, site)
    locked = [greedy.selected_candidate_ids[0]]
    refined = local_search(
        greedy.selected_candidate_ids, table, site, locked_anchor_ids=locked
    )
    assert locked[0] in refined.selected_candidate_ids


# ----- end-to-end optimize() --------------------------------------------


def test_optimize_passes_open_room(hardware, materials):
    site = _open_room()
    result = optimize(site, hardware, materials)
    assert result.evaluation.passes_site
    assert result.evaluation.overall_pass_pct == 100.0
    assert result.evaluation.outage_pct == 0.0
    assert len(result.selected_candidates) >= 4
    assert result.elapsed_s > 0


def test_optimize_passes_room_with_obstacle(hardware, materials):
    site = _open_room().model_copy(
        update={
            "obstacles": [
                Obstacle(
                    id="press",
                    polygon=[
                        Point2D(x=12, y=8),
                        Point2D(x=18, y=8),
                        Point2D(x=18, y=12),
                        Point2D(x=12, y=12),
                    ],
                    material_id="metal",
                    object_type="machine",
                )
            ]
        }
    )
    result = optimize(site, hardware, materials)
    assert result.evaluation.passes_site
    # Obstacle should make us use more anchors than the empty room
    open_result = optimize(_open_room(), hardware, materials)
    assert len(result.selected_candidates) >= len(open_result.selected_candidates)


def test_optimize_no_refinement_flag(hardware, materials):
    site = _open_room()
    no_refine = optimize(site, hardware, materials, refine=False)
    with_refine = optimize(site, hardware, materials, refine=True)
    assert no_refine.refinement is None
    assert with_refine.refinement is not None
    # Cost after refinement should be ≤ cost before
    assert with_refine.evaluation.total_cost <= no_refine.evaluation.total_cost


def test_optimize_returns_consistent_selection(hardware, materials):
    site = _open_room()
    result = optimize(site, hardware, materials)
    # selected_candidates and selected_candidate_ids must align
    assert [c.id for c in result.selected_candidates] == result.selected_candidate_ids
    # All selected_candidates must come from the candidate pool
    pool_ids = {c.id for c in result.candidates}
    for c in result.selected_candidates:
        assert c.id in pool_ids
