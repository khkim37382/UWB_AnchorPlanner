"""Tests for the 3D point-cloud planner (pointcloud_app/backend/pc3d).

Three layers:
  - voxel line-of-sight on hand-built occupancy grids (fast, exact);
  - the full geometry pipeline + optimizer on the bundled synthetic scan
    (cad_exports/office.las), asserting it places real 3D anchors;
  - the FastAPI endpoints via TestClient.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

laspy = pytest.importorskip("laspy")  # optional dependency

from pointcloud_app.backend.pc3d.candidates3d import derive_candidates  # noqa: E402
from pointcloud_app.backend.pc3d.ingest import ingest_las  # noqa: E402
from pointcloud_app.backend.pc3d.optimize3d import (  # noqa: E402
    _grid_schedule,
    optimize_3d,
    optimize_3d_adaptive,
)
from pointcloud_app.backend.pc3d.physics3d import (  # noqa: E402
    build_physics_table_3d,
    monopole_gain_rel_db,
    rf_params_for_material,
)
from pointcloud_app.backend.pc3d.site3d import build_site_3d  # noqa: E402
from pointcloud_app.backend.pc3d.volume import sample_volume  # noqa: E402
from pointcloud_app.backend.pc3d.voxel import VoxelGrid, build_voxels  # noqa: E402
from anchorplan.optimize.candidates import Candidate  # noqa: E402
from anchorplan.optimize.grid import GridPoint  # noqa: E402
from anchorplan.schema import load_hardware_profile, load_material_library  # noqa: E402

_ROOT = Path(__file__).resolve().parents[3]
_OFFICE_LAS = _ROOT / "cad_exports" / "office.las"


# --------------------------------------------------------------------------
# Voxel line-of-sight (the piece that replaces 2D traverse_path)
# --------------------------------------------------------------------------


def _slab_grid(size=0.1, nx=40, ny=10, nz=30, wall_i=20) -> VoxelGrid:
    """A 4×1×3 m room with one full-height wall slab at x≈2 m."""
    occ = np.zeros((nx, ny, nz), dtype=bool)
    occ[wall_i : wall_i + 2, :, :] = True  # ~0.2 m thick wall
    return VoxelGrid(
        occ=occ,
        origin=np.array([0.0, 0.0, 0.0]),
        size=size,
        footprint=np.ones((nx, ny), dtype=bool),
        floor_z=0.0,
        ceiling_z=nz * size,
        roof_k=nz - 1,
    )


def test_los_blocked_through_wall():
    vg = _slab_grid()
    anchor = np.array([0.5, 0.5, 1.5])
    tags = np.array([[3.5, 0.5, 1.5]])  # straight across the wall
    obstruction_m, occ_count = vg.obstruction_batch(anchor, tags)
    assert occ_count[0] > 0
    # ~0.2 m of solid crossed (allow a sample's worth of slack).
    assert 0.1 < obstruction_m[0] < 0.5


def test_los_clear_when_unobstructed():
    vg = _slab_grid()
    anchor = np.array([0.3, 0.3, 1.5])
    tags = np.array([[1.5, 0.7, 1.5]])  # both points on the same side of the wall
    obstruction_m, occ_count = vg.obstruction_batch(anchor, tags)
    assert occ_count[0] == 0
    assert obstruction_m[0] == 0.0


def test_los_skin_does_not_self_block():
    """An anchor sitting right at a wall must not occlude itself."""
    vg = _slab_grid(wall_i=5)  # wall at x≈0.5 m
    anchor = np.array([0.5, 0.5, 1.5])  # essentially on the wall
    tags = np.array([[3.0, 0.5, 1.5]])  # into the open room, away from the wall
    _, occ_count = vg.obstruction_batch(anchor, tags, skin_m=0.3)
    assert occ_count[0] == 0


# --------------------------------------------------------------------------
# DWM3000 RF model — antenna pattern + material attenuation
# --------------------------------------------------------------------------


def _open_grid(size=0.25, nx=80, ny=40, nz=20) -> VoxelGrid:
    """An empty room (clear LOS everywhere) for isolating the link budget."""
    return VoxelGrid(
        occ=np.zeros((nx, ny, nz), dtype=bool),
        origin=np.array([0.0, 0.0, 0.0]),
        size=size,
        footprint=np.ones((nx, ny), dtype=bool),
        floor_z=0.0,
        ceiling_z=nz * size,
        roof_k=nz - 1,
    )


def test_monopole_pattern_peaks_at_horizon_nulls_overhead():
    # Horizon link (dz=0) is the peak → 0 dB relative.
    assert monopole_gain_rel_db(np.array([5.0]), np.array([0.0]))[0] == pytest.approx(0.0, abs=1e-9)
    # 45° elevation: cos²(45°) = 0.5 → -3.01 dB.
    assert monopole_gain_rel_db(np.array([1.0]), np.array([1.0]))[0] == pytest.approx(-3.01, abs=0.1)
    # Straight overhead (horiz=0) is the null, clamped to the floor.
    assert monopole_gain_rel_db(np.array([0.0]), np.array([3.0]), null_floor_db=-20.0)[0] == pytest.approx(-20.0)
    # Monotone non-increasing as the link tips off the horizon, never positive.
    g = monopole_gain_rel_db(np.full(5, 2.0), np.array([0.0, 1.0, 2.0, 4.0, 8.0]))
    assert np.all(np.diff(g) <= 1e-9)
    assert np.all(g <= 0.0)


def test_rf_params_for_material_maps_db_to_per_metre():
    lib = load_material_library()
    assert rf_params_for_material(None) == {}
    drywall = rf_params_for_material(lib.by_id("drywall"), nominal_wall_m=0.15)
    # 5 dB per ~0.15 m wall → ~33 dB/m, a positive NLOS bias, and no hard block.
    assert drywall["atten_db_per_m"] == pytest.approx(5.0 / 0.15, rel=1e-6)
    assert drywall["bias_mean_per_m"] > 0 and drywall["bias_var_per_m"] > 0
    assert "hard_block_m" not in drywall
    # Concrete blocks LOS → a hard-block threshold appears, and it attenuates more.
    concrete = rf_params_for_material(lib.by_id("concrete"), nominal_wall_m=0.15)
    assert "hard_block_m" in concrete
    assert concrete["atten_db_per_m"] > drywall["atten_db_per_m"]


def test_physics_table_monopole_inverts_overhead_advantage():
    """The monopole toroid penalises a near-overhead link so much that a far
    near-horizon point beats it — the opposite of the omni (closer = stronger)."""
    vg = _open_grid()
    hw = load_hardware_profile("dwm3000")
    anchor = Candidate(
        id="c0", source_type="ceiling", source_id="x", x=5.0, y=5.0, z=3.8,
        mount_type="ceiling", antenna_orientation="ceiling_downward", hardware_profile_id=hw.id,
    )
    pts = [
        GridPoint(id=0, x=5.0, y=5.0, z=1.2, tracking_zone_id="vol"),   # overhead, near
        GridPoint(id=1, x=14.0, y=5.0, z=1.2, tracking_zone_id="vol"),  # far, near-horizon
    ]
    omni = build_physics_table_3d(vg, [anchor], pts, hw, antenna_model="omni")
    mono = build_physics_table_3d(vg, [anchor], pts, hw, antenna_model="monopole")
    # Omni: the closer (overhead) point wins on SNR — less path loss.
    assert omni.snr_db[0, 0] > omni.snr_db[0, 1]
    # Monopole: the overhead null flips it; the near-horizon point wins.
    assert mono.snr_db[0, 0] < mono.snr_db[0, 1]
    # Overhead loses many dB vs omni; the near-horizon link is barely touched.
    assert mono.snr_db[0, 0] < omni.snr_db[0, 0] - 10.0
    assert mono.snr_db[0, 1] > omni.snr_db[0, 1] - 2.0


def test_physics_table_material_adds_attenuation_and_bias():
    """Through a wall, a representative material both attenuates and biases."""
    vg = _slab_grid()
    hw = load_hardware_profile("dwm3000")
    anchor = Candidate(
        id="c0", source_type="wall", source_id="x", x=0.5, y=0.5, z=1.5,
        mount_type="wall", antenna_orientation="wall_horizontal", hardware_profile_id=hw.id,
    )
    pt = [GridPoint(id=0, x=3.5, y=0.5, z=1.5, tracking_zone_id="vol")]  # across the wall
    rf = rf_params_for_material(load_material_library().by_id("drywall"))
    plain = build_physics_table_3d(vg, [anchor], pt, hw, antenna_model="omni")
    withmat = build_physics_table_3d(vg, [anchor], pt, hw, antenna_model="omni", **rf)
    # The material attenuates more than the generic default → lower SNR.
    assert withmat.snr_db[0, 0] < plain.snr_db[0, 0]
    # And it introduces a positive NLOS range bias the generic model lacks.
    assert plain.bias_mean_m[0, 0] == 0.0
    assert withmat.bias_mean_m[0, 0] > 0.0


# --------------------------------------------------------------------------
# Roof synthesis
# --------------------------------------------------------------------------


def _box_cloud(w=6.0, d=4.0, h=3.0, step=0.08) -> np.ndarray:
    xs = np.arange(0, w, step)
    ys = np.arange(0, d, step)
    gx, gy = np.meshgrid(xs, ys)
    floor = np.column_stack([gx.ravel(), gy.ravel(), np.zeros(gx.size)])
    zs = np.arange(0, h, step)
    gx2, gz = np.meshgrid(xs, zs)
    wy0 = np.column_stack([gx2.ravel(), np.zeros(gx2.size), gz.ravel()])
    wy1 = np.column_stack([gx2.ravel(), np.full(gx2.size, d), gz.ravel()])
    gy2, gz2 = np.meshgrid(ys, zs)
    wx0 = np.column_stack([np.zeros(gy2.size), gy2.ravel(), gz2.ravel()])
    wx1 = np.column_stack([np.full(gy2.size, w), gy2.ravel(), gz2.ravel()])
    return np.vstack([floor, wy0, wy1, wx0, wx1])  # NB: no ceiling points


def test_build_voxels_synthesizes_roof():
    cloud = _box_cloud()
    vg = build_voxels(cloud, floor_z=0.0, ceiling_z=3.0, size=0.1, add_roof=True)
    # The cloud has no ceiling points, yet a solid roof must exist over the
    # footprint at the ceiling height.
    assert vg.footprint.sum() > 0
    roof_cells = int(vg.occ[:, :, vg.roof_k].sum())
    assert roof_cells >= int(vg.footprint.sum())  # whole footprint roofed


# --------------------------------------------------------------------------
# Full pipeline on the bundled synthetic scan
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def office_pipeline():
    if not _OFFICE_LAS.exists():
        pytest.skip(f"sample point cloud not present: {_OFFICE_LAS}")
    ing = ingest_las(_OFFICE_LAS.read_bytes())
    vg = build_voxels(ing.xyz, ing.floor_z, ing.ceiling_z, size=0.15)
    hw = load_hardware_profile("dwm3000")
    cands = derive_candidates(vg, hw, wall_spacing_m=4.0, ceiling_spacing_m=5.0)
    vol = sample_volume(vg, xy_spacing_m=3.0)
    site = build_site_3d("Office 3D", vg, tag_height_m=1.2)
    return ing, vg, hw, cands, vol, site


def test_pipeline_geometry(office_pipeline):
    ing, vg, _hw, cands, vol, site = office_pipeline
    assert ing.n_points > 0
    assert 2.0 < vg.ceiling_z < 4.0
    # Both kinds of mount candidate are produced, all within the storey.
    assert any(c.mount_type == "wall" for c in cands)
    assert any(c.mount_type == "ceiling" for c in cands)
    assert all(vg.floor_z <= c.z <= vg.ceiling_z for c in cands)
    # Coverage is a single ground tracking plane at tag height (tags ride near
    # the floor), not a vertical sweep.
    zs = {round(g.z, 2) for g in vol}
    assert len(zs) == 1
    assert abs(next(iter(zs)) - (vg.floor_z + 1.2)) < 0.3
    assert site.units == "m"
    assert site.tracking_zones[0].id == "vol"


def test_sample_volume_plane_vs_volume(office_pipeline):
    _ing, vg, _hw, _cands, _vol, _site = office_pipeline
    plane = sample_volume(vg, xy_spacing_m=3.0)  # default: ground plane
    volume = sample_volume(vg, xy_spacing_m=3.0, z_spacing_m=1.0, coverage_volume=True)
    # Plane mode is one height; volume mode is several.
    assert len({round(g.z, 2) for g in plane}) == 1
    assert len({round(g.z, 2) for g in volume}) >= 2
    # And the plane has far fewer points → cheaper greedy.
    assert 0 < len(plane) < len(volume)


def test_optimize_3d_places_anchors(office_pipeline):
    _ing, vg, hw, cands, vol, site = office_pipeline
    res = optimize_3d(vg, cands, vol, site, hw, max_anchors=8, min_separation_m=2.5)
    assert 0 < len(res.selected_candidate_ids) <= 8
    # Anchors are real 3D placements drawn from the candidate set.
    assert all(c.id in {x.id for x in cands} for c in res.selected_candidates)
    assert all(vg.floor_z <= c.z <= vg.ceiling_z for c in res.selected_candidates)
    # The evaluation came back populated.
    assert res.evaluation.n_grid_points == len(vol)
    assert res.table.detectable.shape == (len(cands), len(vol))


# --------------------------------------------------------------------------
# Adaptive coarse→fine solver
# --------------------------------------------------------------------------


def test_grid_schedule_coarse_to_fine():
    sched = _grid_schedule(4.0, 2.0, 1.5, 1.0, 0.66, 4)
    xs = [xy for xy, _ in sched]
    # Strictly coarse → fine, ending exactly at the requested fine spacing.
    assert xs == sorted(xs, reverse=True)
    assert xs[0] == 4.0
    assert xs[-1] == 1.5
    assert len(sched) >= 2
    # z spacing tracks xy and is floored at fine_z.
    assert all(z >= 1.0 for _, z in sched)
    # Degenerate request (coarse == fine) collapses to a single level.
    assert len(_grid_schedule(2.0, 1.0, 2.0, 1.0, 0.66, 4)) == 1


def test_optimize_3d_adaptive_refines_and_places(office_pipeline):
    _ing, vg, hw, cands, _vol, site = office_pipeline
    res = optimize_3d_adaptive(
        vg, cands, site, hw,
        coarse_xy_m=6.0, fine_xy_m=3.0, max_levels=2,
        max_anchors=8, min_separation_m=2.5,
    )
    # It refined coarse → fine and recorded each level.
    assert len(res.levels) >= 2
    level_xy = [lv.xy_spacing_m for lv in res.levels]
    assert level_xy == sorted(level_xy, reverse=True)
    assert res.levels[-1].xy_spacing_m == 3.0
    # The coarse level has fewer grid points than the fine one.
    assert res.levels[0].grid_points <= res.levels[-1].grid_points
    # Real 3D anchors, within budget, drawn from the candidate set.
    assert 0 < len(res.selected_candidate_ids) <= 8
    assert all(c.id in {x.id for x in cands} for c in res.selected_candidates)
    # The reported evaluation is measured on the finest grid.
    assert res.evaluation.n_grid_points == res.levels[-1].grid_points
    assert res.table.detectable.shape == (len(cands), len(res.grid_points))
    assert res.coverage_mode == "full_pass"
    assert isinstance(res.reached_target, bool)


def test_api_adaptive_optimize_returns_levels():
    if not _OFFICE_LAS.exists():
        pytest.skip(f"sample point cloud not present: {_OFFICE_LAS}")
    from fastapi.testclient import TestClient

    import pointcloud_app.backend.main as apimain

    client = TestClient(apimain.app)
    with _OFFICE_LAS.open("rb") as f:
        client.post("/api/upload", files={"file": ("office.las", f, "application/octet-stream")})

    opt = client.get(
        "/api/optimize",
        params={"adaptive": True, "coarse_xy_m": 6.0, "fine_xy_m": 3.0, "max_anchors": 8},
    )
    assert opt.status_code == 200, opt.text
    od = opt.json()
    assert od["adaptive"] is True
    assert len(od["levels"]) >= 1
    assert len(od["coverage"]) == od["volume_points"]
    assert "reached_target" in od and "coverage_target_pct" in od
    assert 0 < len(od["anchors"]) <= 8


# --------------------------------------------------------------------------
# API
# --------------------------------------------------------------------------


def test_api_upload_and_optimize():
    if not _OFFICE_LAS.exists():
        pytest.skip(f"sample point cloud not present: {_OFFICE_LAS}")
    from fastapi.testclient import TestClient

    import pointcloud_app.backend.main as apimain

    client = TestClient(apimain.app)
    with _OFFICE_LAS.open("rb") as f:
        resp = client.post("/api/upload", files={"file": ("office.las", f, "application/octet-stream")})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["points"] > 0
    assert body["candidates"] > 0
    assert body["volume_points"] > 0

    # Binary cloud endpoint returns float32 XYZ triples.
    cloud = client.get("/api/cloud")
    assert cloud.status_code == 200
    assert len(cloud.content) % 12 == 0 and len(cloud.content) > 0

    opt = client.get(
        "/api/optimize",
        params={"adaptive": False, "max_anchors": 6, "min_separation_m": 2.5},
    )
    assert opt.status_code == 200, opt.text
    od = opt.json()
    assert 0 < len(od["anchors"]) <= 6
    # Non-adaptive scores the upload-time volume; coverage is one row per point.
    assert len(od["coverage"]) == body["volume_points"] == od["volume_points"]
    assert "pass_pct" in od["kpis"]


def test_api_optimize_exposes_rf_model_and_los_knob():
    if not _OFFICE_LAS.exists():
        pytest.skip(f"sample point cloud not present: {_OFFICE_LAS}")
    from fastapi.testclient import TestClient

    import pointcloud_app.backend.main as apimain

    client = TestClient(apimain.app)
    with _OFFICE_LAS.open("rb") as f:
        client.post("/api/upload", files={"file": ("office.las", f, "application/octet-stream")})

    opt = client.get(
        "/api/optimize",
        params={
            "adaptive": True, "coarse_xy_m": 6.0, "fine_xy_m": 3.0, "max_anchors": 8,
            "channel": 9, "wall_material": "drywall", "antenna_model": "monopole",
            "required_los": 2, "required_detectable": 3,
        },
    )
    assert opt.status_code == 200, opt.text
    rf = opt.json()["rf"]
    assert rf["channel"] == 9
    assert rf["center_freq_mhz"] == pytest.approx(7987.2, abs=1.0)  # CH9 (datasheet)
    assert rf["antenna_model"] == "monopole"
    assert rf["wall_material"] == "drywall"
    assert rf["required_los"] == 2 and rf["required_detectable"] == 3
    # Drywall attenuates more than the generic 16 dB/m default.
    assert rf["atten_db_per_m"] > 16.0

    # required_los is clamped to required_detectable (never exceeds it).
    clamped = client.get(
        "/api/optimize",
        params={"adaptive": True, "coarse_xy_m": 6.0, "fine_xy_m": 3.0, "max_anchors": 6,
                "required_los": 5, "required_detectable": 3},
    )
    assert clamped.status_code == 200, clamped.text
    assert clamped.json()["rf"]["required_los"] == 3

    # The state endpoint advertises the selectable RF options for the UI.
    st = client.get("/api/state").json()
    assert any(m["id"] == "concrete" for m in st["material_options"])
    assert 5 in st["channel_options"] and 9 in st["channel_options"]
