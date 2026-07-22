"""n-1 redundancy verify+patch tests."""
from __future__ import annotations

import pytest

from anchorplan.optimize import (
    build_physics_table,
    generate_candidates,
    optimize,
    patch_for_redundancy,
    sample_grid_points,
    verify_n_minus_1,
)
from anchorplan.schema import (
    Blueprint,
    Constraints,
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


def _open_room(side: float = 30.0) -> SiteModel:
    return SiteModel(
        project_name="redundancy-test",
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
        settings={"grid_spacing_m": 2.0, "wall_candidate_spacing_m": 5.0},
    )


# ---------- verify -------------------------------------------------------


def test_verify_finds_critical_anchors(hardware, materials):
    """A 4-anchor square layout is NOT n-1 robust — removing any corner
    breaks coverage at the opposite corner."""
    site = _open_room().model_copy(
        update={
            "manual_candidates": [
                ManualCandidate(id="c1", x=0, y=0, mount_type="wall", mount_height_m=3.0),
                ManualCandidate(id="c2", x=30, y=0, mount_type="wall", mount_height_m=3.0),
                ManualCandidate(id="c3", x=30, y=30, mount_type="wall", mount_height_m=3.0),
                ManualCandidate(id="c4", x=0, y=30, mount_type="wall", mount_height_m=3.0),
            ]
        }
    )
    cands = generate_candidates(site, hardware)
    pts = sample_grid_points(site)
    table = build_physics_table(site, cands, pts, hardware, materials)

    ids = ["manual_c1", "manual_c2", "manual_c3", "manual_c4"]
    failures = verify_n_minus_1(ids, table, site)
    # Removing any one corner from a 4-corner square should break coverage
    assert len(failures) >= 3


def test_verify_skips_forced_anchors(hardware, materials):
    """Forced anchors aren't candidates for n-1 failure because they
    represent a customer commitment to mount there."""
    site = _open_room().model_copy(
        update={
            "manual_candidates": [
                ManualCandidate(id="c1", x=0, y=0, mount_type="wall", mount_height_m=3.0),
                ManualCandidate(id="c2", x=30, y=0, mount_type="wall", mount_height_m=3.0),
                ManualCandidate(id="c3", x=30, y=30, mount_type="wall", mount_height_m=3.0),
                ManualCandidate(id="c4", x=0, y=30, mount_type="wall", mount_height_m=3.0),
            ],
            "constraints": Constraints(forced_candidate_ids=["manual_c1"]),
        }
    )
    cands = generate_candidates(site, hardware)
    pts = sample_grid_points(site)
    table = build_physics_table(site, cands, pts, hardware, materials)

    ids = ["manual_c1", "manual_c2", "manual_c3", "manual_c4"]
    failures = verify_n_minus_1(ids, table, site)
    failing_ids = {f.removed_anchor_id for f in failures}
    assert "manual_c1" not in failing_ids


# ---------- patch --------------------------------------------------------


def test_patch_repairs_critical_layout(hardware, materials):
    site = _open_room()
    cands = generate_candidates(site, hardware)
    pts = sample_grid_points(site)
    table = build_physics_table(site, cands, pts, hardware, materials)

    # Start from a known-passing-but-fragile layout: just the 4 corners on walls
    # (use the wall-end candidates which sit at (0,0), (30,0), (30,30), (0,30))
    corner_ids = [
        "wall_ws_0",  # (0, 0)
        "wall_ws_6",  # (30, 0)
        "wall_wn_6",  # (30, 30)
        "wall_wn_0",  # (0, 30)
    ]
    initial = verify_n_minus_1(corner_ids, table, site)
    assert len(initial) > 0  # confirm fragility

    result = patch_for_redundancy(corner_ids, table, site)
    assert result.verified
    assert len(result.patches_added) >= 1
    # After patching, no n-1 subset should fail
    remaining = verify_n_minus_1(result.selected_candidate_ids, table, site)
    assert remaining == []


def test_patch_noop_when_already_robust(hardware, materials):
    """If you start with enough anchors to already be robust, patch_for_redundancy
    should add nothing."""
    site = _open_room()
    cands = generate_candidates(site, hardware)
    pts = sample_grid_points(site)
    table = build_physics_table(site, cands, pts, hardware, materials)

    # Start with everything — definitely robust
    all_ids = [c.id for c in cands]
    result = patch_for_redundancy(all_ids, table, site)
    assert result.verified
    assert result.patches_added == []
    assert result.patch_iterations == 0


def test_patch_terminates_when_no_candidate_helps(hardware, materials):
    """Construct a site where the layout is fragile AND no remaining
    candidate can repair any failing subset — patch must terminate at
    iteration 1 (best_repaired == 0 guard) rather than waste max_patches
    iterations adding useless anchors."""
    # Tiny site with exactly 4 wall candidates AND a tight scenario:
    # use only 3 of them as the selected layout. The remaining 1 candidate
    # cannot fully repair the n-1 fragility (verifying this empirically by
    # checking patch terminates fast regardless of outcome).
    site = _open_room(side=10.0).model_copy(
        update={
            "manual_candidates": [
                ManualCandidate(id="c1", x=0, y=0, mount_type="wall", mount_height_m=3.0),
                ManualCandidate(id="c2", x=10, y=0, mount_type="wall", mount_height_m=3.0),
                ManualCandidate(id="c3", x=10, y=10, mount_type="wall", mount_height_m=3.0),
            ],
            "constraints": Constraints(
                # ban every wall-generated candidate so the only candidates
                # are the three manual ones — there is no 4th candidate to
                # add as a patch
            ),
        }
    )
    # Ban the wall-generated candidates so the pool is exactly {c1, c2, c3}
    base_cands = generate_candidates(site, hardware)
    site_locked = site.model_copy(
        update={
            "constraints": Constraints(
                banned_candidate_ids=[c.id for c in base_cands if c.source_type != "manual"]
            )
        }
    )
    cands = generate_candidates(site_locked, hardware)
    pts = sample_grid_points(site_locked)
    table = build_physics_table(site_locked, cands, pts, hardware, materials)
    assert {c.id for c in cands} == {"manual_c1", "manual_c2", "manual_c3"}

    # Start with the full 3-anchor selection — there are no unselected
    # candidates to add as patches.
    result = patch_for_redundancy(
        ["manual_c1", "manual_c2", "manual_c3"], table, site_locked, max_patches=20
    )
    # Must NOT churn to max_patches; should terminate immediately since
    # there's nothing to add.
    assert len(result.patches_added) == 0
    assert result.patch_iterations <= 1
    # Layout likely isn't robust; that's fine — we're testing the guard, not
    # the success path.


def test_patch_respects_budget(hardware, materials):
    """A 1-anchor pool can never produce an n-1 robust layout. Patch must
    terminate cleanly with verified=False."""
    site = _open_room().model_copy(
        update={
            "manual_candidates": [
                ManualCandidate(
                    id="lonely", x=15, y=15, mount_type="ceiling", mount_height_m=4.5
                )
            ]
        }
    )
    cands = generate_candidates(site, hardware)
    # Ban every wall candidate so only the manual one remains
    banned = [c.id for c in cands if c.source_type != "manual"]
    site_banned = site.model_copy(
        update={"constraints": Constraints(banned_candidate_ids=banned)}
    )
    cands_only_manual = generate_candidates(site_banned, hardware)
    pts = sample_grid_points(site_banned)
    table = build_physics_table(site_banned, cands_only_manual, pts, hardware, materials)
    assert len(cands_only_manual) == 1

    result = patch_for_redundancy(["manual_lonely"], table, site_banned, max_patches=3)
    assert not result.verified  # impossible — only 1 candidate exists


# ---------- end-to-end via optimize() -----------------------------------


def test_optimize_redundancy_mode_none_doesnt_run_redundancy(hardware, materials):
    site = _open_room()
    result = optimize(site, hardware, materials)
    assert result.redundancy is None
    assert not result.redundancy_verified


def test_optimize_redundancy_mode_n_minus_1_adds_anchors(hardware, materials):
    base = _open_room()
    robust = base.model_copy(
        update={
            "settings": base.settings.model_copy(update={"redundancy_mode": "n_minus_1"})
        }
    )

    r_none = optimize(base, hardware, materials)
    r_robust = optimize(robust, hardware, materials)

    assert r_none.redundancy is None
    assert r_robust.redundancy is not None
    assert r_robust.redundancy_verified
    # n-1 layout should use ≥ as many anchors as the baseline
    assert len(r_robust.selected_candidates) >= len(r_none.selected_candidates)
    assert r_robust.redundancy_s > 0


def test_optimize_redundancy_passes_site_constraint(hardware, materials):
    """The patched layout must still satisfy normal-mode site constraints."""
    site = _open_room().model_copy(
        update={
            "settings": _open_room().settings.model_copy(
                update={"redundancy_mode": "n_minus_1"}
            )
        }
    )
    result = optimize(site, hardware, materials)
    assert result.evaluation.passes_site
    assert result.redundancy_verified
