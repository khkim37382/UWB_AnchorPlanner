"""Tests for the LAS point-cloud importer (anchorplan/cv/pointcloud.py).

Three layers:
  - the real importer on the bundled synthetic scan (cad_exports/office.las),
    asserting it yields a metric, schema-valid SiteModel that the optimizer
    machinery accepts;
  - the robust-preprocessing helpers on a programmatically tilted + rotated
    room, asserting leveling and squaring recover the transform;
  - the /api/projects/new_pointcloud endpoint via FastAPI's TestClient.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

laspy = pytest.importorskip("laspy")  # optional dependency

from anchorplan.cv.pointcloud import (  # noqa: E402
    _dominant_wall_yaw,
    _level,
    _rotate_z,
    import_pointcloud,
)
from anchorplan.optimize import generate_candidates, sample_grid_points  # noqa: E402
from anchorplan.persistence.project_file import load_project, save_project  # noqa: E402
from anchorplan.schema import load_hardware_profile  # noqa: E402

_ROOT = Path(__file__).resolve().parents[2]
_OFFICE_LAS = _ROOT / "cad_exports" / "office.las"


# --------------------------------------------------------------------------
# Importer on the bundled synthetic scan
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def office_import():
    if not _OFFICE_LAS.exists():
        pytest.skip(f"sample point cloud not present: {_OFFICE_LAS}")
    return import_pointcloud(_OFFICE_LAS.read_bytes(), name="Office scan")


def test_import_produces_metric_site(office_import):
    res = office_import
    site = res.site

    assert site.units == "m"
    # Geometry is stored in METERS with real_per_px = meters/pixel, exactly like
    # a scale-calibrated blueprint project. mpp must stay well under 0.25 so the
    # API's pixel-vs-meter normaliser leaves the metric geometry untouched.
    mpp = site.blueprint.scale.real_per_px
    assert mpp == pytest.approx(res.meters_per_pixel)
    assert 0.0 < mpp < 0.25

    # The sheet's meter extent (W_px * mpp) must match the geometry's extent so
    # the ortho raster overlays the geometry 1:1 in the editor.
    sheet_w_m = res.raster_w * mpp
    sheet_h_m = res.raster_h * mpp
    assert 35.0 < sheet_w_m < 50.0  # office.las is ~41.6 m wide
    assert 22.0 < sheet_h_m < 32.0  # ~26.2 m deep


def test_import_extracts_walls_and_zone(office_import):
    res = office_import
    site = res.site

    # Perimeter walls of a 41.6 x 26.2 m office must be found.
    assert res.n_walls >= 4
    assert len(site.walls) == res.n_walls
    longest = max(
        np.hypot(w.p2.x - w.p1.x, w.p2.y - w.p1.y) for w in site.walls
    )
    assert longest > 25.0  # a full perimeter run got detected

    # Exactly one tracking zone (the floor footprint), a valid ring with area.
    assert len(site.tracking_zones) == 1
    zone = site.tracking_zones[0]
    assert len(zone.polygon) >= 3
    assert res.footprint_area_m2 > 200.0

    # Floor/ceiling recovered; clean synthetic scan ⇒ no tilt/yaw to correct.
    assert -0.3 < res.floor_z < 0.3
    assert 2.0 < res.ceiling_z < 4.0
    assert abs(res.leveled_deg) < 2.0
    assert abs(res.squared_deg) < 2.0


def test_import_feeds_optimizer(office_import):
    """The whole point: the imported site computes anchor placements."""
    site = office_import.site
    hardware = load_hardware_profile(site.hardware_profile_id)
    candidates = generate_candidates(site, hardware)
    grid = sample_grid_points(site)
    assert len(candidates) > 0
    assert len(grid) > 0


def test_imported_site_roundtrips(office_import, tmp_path):
    """Saving + reloading the project validates against the schema."""
    res = office_import
    out = tmp_path / "scan.anchorproj"
    save_project(res.site, res.blueprint_png, "png", out)
    site2, bp, ext, _ = load_project(out)
    assert ext == "png"
    assert bp == res.blueprint_png
    assert len(site2.walls) == res.n_walls
    assert site2.units == "m"


# --------------------------------------------------------------------------
# Robust preprocessing on a synthetic tilted / rotated room
# --------------------------------------------------------------------------


def _room_cloud(width=10.0, depth=8.0, height=3.0, step=0.06) -> np.ndarray:
    """Dense point cloud of a rectangular room: floor, ceiling, four walls."""
    xs = np.arange(0, width, step)
    ys = np.arange(0, depth, step)
    zs = np.arange(0, height, step)
    gx, gy = np.meshgrid(xs, ys)
    floor = np.column_stack([gx.ravel(), gy.ravel(), np.zeros(gx.size)])
    ceiling = np.column_stack([gx.ravel(), gy.ravel(), np.full(gx.size, height)])
    gx2, gz = np.meshgrid(xs, zs)
    wall_y0 = np.column_stack([gx2.ravel(), np.zeros(gx2.size), gz.ravel()])
    wall_y1 = np.column_stack([gx2.ravel(), np.full(gx2.size, depth), gz.ravel()])
    gy2, gz2 = np.meshgrid(ys, zs)
    wall_x0 = np.column_stack([np.zeros(gy2.size), gy2.ravel(), gz2.ravel()])
    wall_x1 = np.column_stack([np.full(gy2.size, width), gy2.ravel(), gz2.ravel()])
    return np.vstack([floor, ceiling, wall_y0, wall_y1, wall_x0, wall_x1])


def _rot_x(p: np.ndarray, deg: float) -> np.ndarray:
    t = np.radians(deg)
    c, s = np.cos(t), np.sin(t)
    out = p.copy()
    out[:, 1] = c * p[:, 1] - s * p[:, 2]
    out[:, 2] = s * p[:, 1] + c * p[:, 2]
    return out


def test_leveling_recovers_floor_tilt():
    cloud = _room_cloud()
    tilted = _rot_x(cloud, 6.0)  # tip the floor 6° off horizontal
    leveled, tilt_deg = _level(tilted)
    # The reported correction matches the tilt we introduced …
    assert 4.0 < tilt_deg < 8.0
    # … and after leveling the floor points lie near z = 0.
    floor = leveled[leveled[:, 2] < 0.5]
    assert float(np.abs(floor[:, 2]).mean()) < 0.1


def test_squaring_recovers_yaw():
    cloud = _level(_room_cloud())[0]
    yawed = _rotate_z(cloud, 22.0)  # twist the building 22° on the sheet
    band = yawed[(yawed[:, 2] > 0.4) & (yawed[:, 2] < 2.6)]
    detected = _dominant_wall_yaw(band[:, :2])
    assert 14.0 < abs(detected) < 30.0  # picked up the rotation
    # Rotating back by -detected squares the walls to the axes.
    squared = _rotate_z(yawed, -detected)
    band2 = squared[(squared[:, 2] > 0.4) & (squared[:, 2] < 2.6)]
    assert abs(_dominant_wall_yaw(band2[:, :2])) < 5.0


# --------------------------------------------------------------------------
# API endpoint
# --------------------------------------------------------------------------


def test_api_new_pointcloud_endpoint():
    if not _OFFICE_LAS.exists():
        pytest.skip(f"sample point cloud not present: {_OFFICE_LAS}")
    from fastapi.testclient import TestClient

    import anchorplan.api.main as apimain

    client = TestClient(apimain.app)
    pid = None
    try:
        with _OFFICE_LAS.open("rb") as f:
            resp = client.post(
                "/api/projects/new_pointcloud",
                files={"file": ("office.las", f, "application/octet-stream")},
                data={"name": "API Office Scan"},
            )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["ok"] is True
        pid = body["id"]
        pc = body["pointcloud"]
        assert pc["walls"] >= 4
        assert pc["points"] > 0

        # The project is now active and metric; the raster aligns with geometry.
        overview = client.get("/api/overview").json()
        assert overview["composition"]["walls"] == pc["walls"]
        assert overview["composition"]["tracking_zones"] == 1
        assert overview["project"]["scale_real_per_px"] < 0.25

        meta = client.get("/api/blueprint/meta").json()
        assert meta["scale"] == pytest.approx(pc["meters_per_pixel"], abs=1e-3)
    finally:
        if pid:
            client.delete(f"/api/projects/{pid}")
