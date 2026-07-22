"""compute_link_state vs. simulator/link.py — physics-layer ground-truth check.

The planner reimplements link math against SiteModel types; the simulator
remains the source of truth. These tests build the simulator's FloorPlan and
planner's SiteModel walls in parallel and verify they agree on distance,
SNR, NLOS state, and material crossings.
"""
from __future__ import annotations

import numpy as np
import pytest

from anchorplan.physics import (
    body_shadow_db,
    body_shadow_orientation_averaged_db,
    compute_link_state,
    free_space_path_loss_db,
    traverse_path,
)
from anchorplan.physics._sim_bridge import (  # ensures sim is loaded
    get_antenna_pattern,
    simulator_path,
)
from anchorplan.schema import (
    Obstacle,
    Point2D,
    Wall,
    load_hardware_profile,
    load_material_library,
)

# Simulator imports (only valid after _sim_bridge has run)
from environment import CONCRETE, DRYWALL, FloorPlan  # noqa: E402
from link import compute_link as sim_compute_link  # noqa: E402


@pytest.fixture
def hardware():
    return load_hardware_profile()


@pytest.fixture
def materials():
    return load_material_library()


# ---------- agreement with the simulator on free-space ---------


def test_free_space_path_loss_matches_simulator(hardware):
    """Friis formula sanity — closed-form against itself across distances."""
    from link import free_space_path_loss_db as sim_fspl  # noqa: I001

    for d in [1.0, 5.0, 10.0, 25.0, 50.0]:
        ours = free_space_path_loss_db(d, hardware.center_frequency_hz)
        theirs = sim_fspl(d, hardware.center_frequency_hz)
        assert ours == pytest.approx(theirs, abs=1e-9)


def test_los_link_matches_simulator_snr(hardware, materials):
    """No walls — our LinkState SNR must equal the simulator's compute_link SNR."""
    sim_fp = FloorPlan(width=30, depth=20, ceiling_height=3.0)
    sim_fp.add_anchor(0, 5.0, 5.0)  # default z = ceiling_height = 3.0

    tag = np.array([15.0, 10.0, 1.2])
    sim_link = sim_compute_link(
        sim_fp.anchors[0], tag, tag_az_rad=0.0, walls=sim_fp.walls,
        body_loss_max_db=0.0,
    )

    ls = compute_link_state(
        anchor_pos_3d=np.array([5.0, 5.0, 3.0]),
        anchor_orientation_rad=0.0,
        anchor_antenna_id="dwm3000",
        tag_pos_3d=tag,
        tag_orientation_rad=0.0,
        tag_antenna_id="dwm3000",
        walls=[], obstacles=[],
        materials_lib=materials, default_material_id="default",
        hardware=hardware, body_shadow_enabled=False,
    )

    assert ls.distance_m == pytest.approx(sim_link.distance, abs=1e-9)
    assert ls.free_space_loss_db == pytest.approx(sim_link.pl_db, abs=1e-6)
    assert ls.snr_db == pytest.approx(sim_link.snr_db, abs=0.05)
    assert ls.los_clear
    assert not ls.hard_blocked


def test_nlos_link_matches_simulator(hardware, materials):
    """A concrete wall sits between the anchor and the tag.

    Simulator's CONCRETE material has excess_loss_db = 20 dB; our materials
    library ships the same value for material_id='concrete'. So SNR should
    match within rounding.
    """
    sim_fp = FloorPlan(width=30, depth=20, ceiling_height=3.0)
    sim_fp.add_wall((10, 0), (10, 20), CONCRETE)
    sim_fp.add_anchor(0, 5.0, 10.0)
    tag = np.array([20.0, 10.0, 1.2])

    sim_link = sim_compute_link(
        sim_fp.anchors[0], tag, tag_az_rad=0.0, walls=sim_fp.walls,
        body_loss_max_db=0.0,
    )

    planner_walls = [
        Wall(
            id="w1",
            p1=Point2D(x=10, y=0),
            p2=Point2D(x=10, y=20),
            material_id="concrete",
            height_m=3.0,
        )
    ]
    ls = compute_link_state(
        anchor_pos_3d=np.array([5.0, 10.0, 3.0]),
        anchor_orientation_rad=0.0,
        anchor_antenna_id="dwm3000",
        tag_pos_3d=tag,
        tag_orientation_rad=0.0,
        tag_antenna_id="dwm3000",
        walls=planner_walls, obstacles=[],
        materials_lib=materials, default_material_id="default",
        hardware=hardware, body_shadow_enabled=False,
    )

    assert ls.distance_m == pytest.approx(sim_link.distance, abs=1e-9)
    assert ls.nlos_excess_db == pytest.approx(sim_link.nlos_excess_db, abs=1e-6)
    assert ls.snr_db == pytest.approx(sim_link.snr_db, abs=0.05)
    assert ls.materials_crossed == ["concrete"]
    assert not ls.los_clear
    assert ls.hard_blocked  # concrete blocks LOS in our library


# ---------- per-channel: Channel 5 vs Channel 9 ----------


def test_ch9_profile_loads():
    p = load_hardware_profile("dwm3000_ch9")
    assert p.id == "dwm3000_ch9"
    assert p.center_frequency_hz == 8.0e9
    assert p.antenna_pattern_id == "dwm3000_ch9"


def test_ch9_higher_free_space_loss_than_ch5():
    """CH9 (8.0 GHz) has ~1.8 dB more free-space loss than CH5 (6.5 GHz),
    independent of distance (the d term cancels)."""
    ch5 = load_hardware_profile("dwm3000")
    ch9 = load_hardware_profile("dwm3000_ch9")
    expected = 20.0 * np.log10(ch9.center_frequency_hz / ch5.center_frequency_hz)
    assert expected == pytest.approx(1.806, abs=0.02)
    for d in (5.0, 15.0, 40.0):
        gap = free_space_path_loss_db(d, ch9.center_frequency_hz) - \
            free_space_path_loss_db(d, ch5.center_frequency_hz)
        assert gap == pytest.approx(expected, abs=1e-9)


def test_ch9_azimuth_pattern_is_lobier_than_ch5():
    """Both patterns are relative (0 dB peak broadside). CH9 has a deep notch
    toward the board axis and sharper elevation nulls; CH5 stays near-omni."""
    ch5 = get_antenna_pattern("dwm3000_ch5")
    ch9 = get_antenna_pattern("dwm3000_ch9")
    # Shared 0 dB peak broadside (az=90°, horizon).
    assert ch5.gain_db(np.pi / 2, 0.0) == pytest.approx(0.0, abs=1e-9)
    assert ch9.gain_db(np.pi / 2, 0.0) == pytest.approx(0.0, abs=1e-9)
    # Azimuth toward the board 0° axis: CH9 notch is >8 dB below CH5.
    assert ch9.gain_db(0.0, 0.0) < ch5.gain_db(0.0, 0.0) - 8.0
    # Elevation null toward the antenna axis is deeper for CH9.
    assert ch9.gain_db(np.pi / 2, np.radians(-90)) < \
        ch5.gain_db(np.pi / 2, np.radians(-90))


def test_ch9_link_snr_below_ch5(materials):
    """End-to-end link budget: CH9 always lands below CH5, by ~the path-loss
    gap broadside and by far more (antenna notch) toward the board axis."""
    ch5 = load_hardware_profile("dwm3000")
    ch9 = load_hardware_profile("dwm3000_ch9")
    anchor = np.array([0.0, 0.0, 3.0])

    def snr(hardware, antenna_id, tag):
        return compute_link_state(
            anchor_pos_3d=anchor,
            anchor_orientation_rad=0.0,
            anchor_antenna_id=antenna_id,
            tag_pos_3d=tag,
            tag_orientation_rad=0.0,
            tag_antenna_id="omnidirectional",  # isolate the anchor pattern
            walls=[], obstacles=[],
            materials_lib=materials, default_material_id="default",
            hardware=hardware, body_shadow_enabled=False,
        ).snr_db

    # Broadside (az≈90°): gap ≈ the ~1.8 dB path-loss difference.
    tag_peak = np.array([0.0, 20.0, 1.2])
    gap_peak = snr(ch5, "dwm3000_ch5", tag_peak) - snr(ch9, "dwm3000_ch9", tag_peak)
    assert gap_peak == pytest.approx(1.8, abs=0.5)

    # Toward the board axis (az≈0°): CH9's antenna notch widens the gap a lot.
    tag_notch = np.array([20.0, 0.0, 1.2])
    gap_notch = snr(ch5, "dwm3000_ch5", tag_notch) - snr(ch9, "dwm3000_ch9", tag_notch)
    assert gap_notch > 10.0


# ---------- LOS traversal of walls + obstacles ----------


def test_traverse_path_no_blockers(materials):
    los_clear, hard_blocked, mats, excess_db, n = traverse_path(
        (0.0, 0.0), (10.0, 0.0), walls=[], obstacles=[],
        materials_lib=materials, default_material_id="default",
    )
    assert los_clear
    assert not hard_blocked
    assert mats == []
    assert excess_db == 0.0
    assert n == 0


def test_traverse_path_single_wall(materials):
    walls = [
        Wall(id="w", p1=Point2D(x=5, y=-5), p2=Point2D(x=5, y=5),
             material_id="drywall", height_m=3.0)
    ]
    los_clear, hard_blocked, mats, excess_db, n = traverse_path(
        (0.0, 0.0), (10.0, 0.0), walls=walls, obstacles=[],
        materials_lib=materials, default_material_id="default",
    )
    assert not los_clear
    assert not hard_blocked  # drywall has blocks_los=False
    assert mats == ["drywall"]
    assert excess_db == pytest.approx(5.0)
    assert n == 1


def test_traverse_path_obstacle_polygon(materials):
    """A ray that enters and exits one polygon obstacle counts as one
    traversal at the obstacle's material."""
    obstacles = [
        Obstacle(
            id="o", object_type="machine",
            polygon=[
                Point2D(x=4, y=-2), Point2D(x=6, y=-2),
                Point2D(x=6, y=2), Point2D(x=4, y=2),
            ],
            material_id="metal", blocks_los=True,
        )
    ]
    los_clear, hard_blocked, mats, excess_db, n = traverse_path(
        (0.0, 0.0), (10.0, 0.0), walls=[], obstacles=obstacles,
        materials_lib=materials, default_material_id="default",
    )
    assert not los_clear
    assert hard_blocked  # metal blocks_los=True
    assert mats == ["metal"]
    assert excess_db == pytest.approx(40.0)
    assert n == 1


def test_traverse_path_default_material(materials):
    """Wall with material_id=None inherits site default."""
    walls = [
        Wall(id="w", p1=Point2D(x=5, y=-5), p2=Point2D(x=5, y=5),
             material_id=None, height_m=3.0)
    ]
    _, _, mats, excess_db, _ = traverse_path(
        (0.0, 0.0), (10.0, 0.0), walls=walls, obstacles=[],
        materials_lib=materials, default_material_id="drywall",
    )
    assert mats == ["drywall"]
    assert excess_db == pytest.approx(5.0)


def test_traverse_path_endpoint_inside_obstacle(materials):
    """If the anchor or tag is inside an obstacle, we still count one
    traversal."""
    obstacles = [
        Obstacle(
            id="o", object_type="machine",
            polygon=[
                Point2D(x=-2, y=-2), Point2D(x=2, y=-2),
                Point2D(x=2, y=2), Point2D(x=-2, y=2),
            ],
            material_id="wood",
        )
    ]
    los_clear, _, mats, _, _ = traverse_path(
        (0.0, 0.0), (10.0, 0.0), walls=[], obstacles=obstacles,
        materials_lib=materials, default_material_id="default",
    )
    assert not los_clear
    assert mats == ["wood"]


# ---------- body shadow ----------


def test_body_shadow_zero_in_front():
    """Anchor in front of the wearer → no body shadow."""
    tag = np.array([5.0, 5.0, 1.2])
    anchor_front = np.array([10.0, 5.0, 3.0])
    # tag_orientation 0 = facing +x; anchor is in +x direction → in front
    assert body_shadow_db(tag, 0.0, anchor_front, max_loss_db=15.0) == 0.0


def test_body_shadow_max_behind():
    tag = np.array([5.0, 5.0, 1.2])
    anchor_behind = np.array([0.0, 5.0, 3.0])
    # anchor in -x; tag facing +x; anchor is directly behind
    assert body_shadow_db(tag, 0.0, anchor_behind, max_loss_db=15.0) == pytest.approx(15.0)


def test_body_shadow_disabled_returns_zero():
    tag = np.array([5.0, 5.0, 1.2])
    anchor = np.array([0.0, 5.0, 3.0])
    assert body_shadow_db(tag, 0.0, anchor, max_loss_db=0.0) == 0.0


def test_body_shadow_orientation_averaged_is_max_over_pi():
    """Closed form: mean of max(0, -cos θ) over θ∈[0, 2π) is 1/π."""
    tag = np.array([0.0, 0.0, 1.2])
    anchor = np.array([10.0, 0.0, 3.0])
    avg = body_shadow_orientation_averaged_db(tag, anchor, max_loss_db=15.0)
    assert avg == pytest.approx(15.0 / np.pi, abs=0.05)


# ---------- detectability ----------


def test_undetectable_when_far(hardware, materials):
    ls = compute_link_state(
        anchor_pos_3d=np.array([0.0, 0.0, 3.0]),
        anchor_orientation_rad=0.0,
        anchor_antenna_id="dwm3000",
        tag_pos_3d=np.array([hardware.max_range_m + 5.0, 0.0, 1.2]),
        tag_orientation_rad=0.0,
        tag_antenna_id="dwm3000",
        walls=[], obstacles=[],
        materials_lib=materials, default_material_id="default",
        hardware=hardware, body_shadow_enabled=False,
    )
    assert not ls.detectable
    assert ls.los_clear  # still LOS — just too far


def test_undetectable_when_hard_blocked(hardware, materials):
    walls = [
        Wall(id="w", p1=Point2D(x=5, y=-5), p2=Point2D(x=5, y=5),
             material_id="metal", height_m=3.0)
    ]
    ls = compute_link_state(
        anchor_pos_3d=np.array([0.0, 0.0, 3.0]),
        anchor_orientation_rad=0.0,
        anchor_antenna_id="dwm3000",
        tag_pos_3d=np.array([10.0, 0.0, 1.2]),
        tag_orientation_rad=0.0,
        tag_antenna_id="dwm3000",
        walls=walls, obstacles=[],
        materials_lib=materials, default_material_id="default",
        hardware=hardware, body_shadow_enabled=False,
    )
    assert not ls.detectable
    assert ls.hard_blocked


def test_simulator_path_exists():
    """Sanity that the bridge resolved a real directory."""
    assert simulator_path().exists()
