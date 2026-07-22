"""FastAPI backend for the 3D point-cloud anchor planner.

A small, self-contained service that runs alongside the blueprint API (this one
on :8001). It holds a single in-memory session — upload a scan, inspect it in
3D, run the optimizer, read back anchors + a 3D coverage volume. The placement
algorithm is the shared blueprint optimizer, fed a voxel-LOS physics table (see
``pc3d``). Start with:

    .venv/bin/uvicorn pointcloud_app.backend.main:app --reload --port 8001
"""
from __future__ import annotations

import time
from threading import RLock
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response

from anchorplan.schema import load_hardware_profile, load_material_library

from .pc3d import scene
from .pc3d.candidates3d import derive_candidates
from .pc3d.ingest import ingest_las
from .pc3d.optimize3d import optimize_3d, optimize_3d_adaptive
from .pc3d.physics3d import CHANNEL_CENTER_HZ, rf_params_for_material
from .pc3d.site3d import build_site_3d
from .pc3d.volume import sample_volume
from .pc3d.voxel import build_voxels

app = FastAPI(title="AnchorPlan 3D (point cloud)", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5174", "http://127.0.0.1:5174"],
    allow_methods=["*"],
    allow_headers=["*"],
)

_HARDWARE = load_hardware_profile("dwm3000")
_MATERIALS = load_material_library()
_STATE: dict[str, Any] = {}
_LOCK = RLock()

# Representative wall materials the user can pick (voxels carry no material
# labels, so one material stands in for all solid the rays cross). "generic" =
# the geometric occlusion default with no NLOS bias. The rest come straight from
# the shared material DB (anchorplan/libraries/materials.yaml).
_MATERIAL_OPTIONS = [
    {"id": "generic", "label": "Generic interior (geometric)"},
    {"id": "drywall", "label": "Drywall"},
    {"id": "wood", "label": "Wood"},
    {"id": "glass", "label": "Glass"},
    {"id": "concrete", "label": "Concrete (blocks LOS)"},
    {"id": "metal", "label": "Metal (blocks LOS)"},
]


def _hardware_for_channel(channel: int):
    """DWM3000 profile with the centre frequency of the chosen UWB channel.

    Built per-run so changing the channel never mutates the shared profile (and
    so the blueprint app, which loads the same yaml, is unaffected).
    """
    freq = CHANNEL_CENTER_HZ.get(channel, CHANNEL_CENTER_HZ[5])
    return _HARDWARE.model_copy(update={"center_frequency_hz": freq})


def _resolve_rf(wall_material: str, antenna_model: str) -> dict:
    """Assemble the physics-table RF kwargs from the UI selections."""
    mat = None
    if wall_material and wall_material != "generic":
        try:
            mat = _MATERIALS.by_id(wall_material)
        except Exception:  # noqa: BLE001 — unknown id falls back to generic
            mat = None
    rf = rf_params_for_material(mat)
    rf["antenna_model"] = antenna_model if antenna_model in ("monopole", "omni") else "monopole"
    return rf

# Default geometry resolution. Voxel size trades wall fidelity vs. ray-march
# cost; candidate / volume spacings trade solution quality vs. greedy runtime.
_VOXEL_M = 0.15
_VOL_XY_M = 2.5
_VOL_Z_M = 1.2
# Tags ride near the floor, so coverage is scored on a single horizontal plane
# at this height — not a vertical volume (see pc3d/volume.py).
_TAG_HEIGHT_M = 1.2

# Coverage "effort" presets — the speed⇄coverage dial. Denser candidates at more
# mount heights give greedy more positions from which a walled-off interior point
# can get its required lines-of-sight, so coverage climbs — but every extra
# candidate is scored against every grid point, so greedy slows roughly linearly.
# "balanced" is the default; "thorough" trades runtime for the highest coverage.
_EFFORT: dict[str, dict[str, Any]] = {
    "fast": dict(wall_spacing_m=4.0, ceiling_spacing_m=5.0, wall_heights_m=(2.6,)),
    "balanced": dict(wall_spacing_m=3.5, ceiling_spacing_m=4.5, wall_heights_m=(1.6, 2.6)),
    "thorough": dict(wall_spacing_m=2.5, ceiling_spacing_m=3.0, wall_heights_m=(1.6, 2.6)),
}
_DEFAULT_EFFORT = "balanced"


def _derive_for_effort(vg, effort: str) -> list:
    preset = _EFFORT.get(effort, _EFFORT[_DEFAULT_EFFORT])
    return derive_candidates(vg, _HARDWARE, **preset)


def _require_loaded() -> dict[str, Any]:
    if "vg" not in _STATE:
        raise HTTPException(409, "no scan loaded — upload a .las/.laz first")
    return _STATE


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/upload")
async def upload(file: UploadFile = File(...)) -> dict[str, Any]:
    name = (file.filename or "scan").lower()
    if not (name.endswith(".las") or name.endswith(".laz")):
        raise HTTPException(400, "expected a .las or .laz point-cloud file")
    data = await file.read()
    try:
        ing = ingest_las(data)
        vg = build_voxels(ing.xyz, ing.floor_z, ing.ceiling_z, size=_VOXEL_M)
        candidates = _derive_for_effort(vg, _DEFAULT_EFFORT)
        volume = sample_volume(vg, xy_spacing_m=_VOL_XY_M, tag_height_m=_TAG_HEIGHT_M)
        site = build_site_3d(file.filename or "Scan", vg, tag_height_m=_TAG_HEIGHT_M)
    except Exception as exc:  # noqa: BLE001 — surface as a clean 400
        raise HTTPException(400, f"could not process point cloud: {exc}") from exc

    with _LOCK:
        _STATE.clear()
        _STATE.update(
            name=file.filename or "Scan",
            xyz=ing.xyz,
            vg=vg,
            candidates=candidates,
            effort=_DEFAULT_EFFORT,
            volume=volume,
            site=site,
            ingest=ing,
            optimize=None,
        )
    return _summary()


def _summary() -> dict[str, Any]:
    ing = _STATE["ingest"]
    vg = _STATE["vg"]
    return {
        "ok": True,
        "name": _STATE["name"],
        "points": ing.n_points,
        "rendered_points": min(ing.n_points, 70000),
        "voxel_size_m": vg.size,
        "floor_z": round(vg.floor_z, 3),
        "ceiling_z": round(vg.ceiling_z, 3),
        "storey_height_m": round(vg.ceiling_z - vg.floor_z, 3),
        "leveled_deg": ing.tilt_deg,
        "squared_deg": ing.yaw_deg,
        "bounds": {
            "min": [round(float(v), 3) for v in ing.bounds_min],
            "max": [round(float(v), 3) for v in ing.bounds_max],
        },
        "voxel_dims": list(vg.dims),
        "occupied_voxels": vg.occupied_count,
        "effort": _STATE.get("effort", _DEFAULT_EFFORT),
        "candidates": len(_STATE["candidates"]),
        "candidates_wall": sum(1 for c in _STATE["candidates"] if c.mount_type == "wall"),
        "candidates_ceiling": sum(1 for c in _STATE["candidates"] if c.mount_type == "ceiling"),
        "volume_points": len(_STATE["volume"]),
        "has_result": _STATE.get("optimize") is not None,
    }


@app.get("/api/state")
def state() -> dict[str, Any]:
    if "vg" not in _STATE:
        return {"ok": False, "loaded": False}
    out = _summary()
    out["loaded"] = True
    out["material_options"] = _MATERIAL_OPTIONS
    out["channel_options"] = sorted(CHANNEL_CENTER_HZ.keys())
    out["candidates_list"] = [scene.candidate_json(c) for c in _STATE["candidates"]]
    if _STATE.get("optimize") is not None:
        out["result"] = _STATE["optimize"]["payload"]
    return out


@app.get("/api/cloud")
def cloud() -> Response:
    st = _require_loaded()
    return Response(content=scene.cloud_bytes(st["xyz"]), media_type="application/octet-stream")


def _kpis(selected_candidates: list, ev) -> dict[str, Any]:
    return {
        "anchors": len(selected_candidates),
        "pass_pct": round(ev.overall_pass_pct, 1),
        "outage_pct": round(ev.outage_pct, 1),
        "visibility_pct": round(ev.visibility_pass_pct, 1),
        "gdop_pct": round(ev.gdop_pass_pct, 1),
        "angular_spread_pct": round(ev.angular_spread_pass_pct, 1),
        "site_pass": ev.passes_site,
        "cost": round(ev.total_cost, 2),
        "currency": ev.currency,
        "anchors_wall": sum(1 for c in selected_candidates if c.mount_type == "wall"),
        "anchors_ceiling": sum(1 for c in selected_candidates if c.mount_type == "ceiling"),
    }


def _per_target(ev) -> list[dict[str, Any]]:
    return [
        {
            "percentile": t.percentile,
            "threshold_m": t.threshold_m,
            "required_area_pct": t.required_area_pct,
            "area_pct_passing": round(t.area_pct_passing, 1),
            "passes": t.target_passes_site,
        }
        for t in ev.per_target
    ]


@app.get("/api/optimize")
def optimize(
    adaptive: bool = True,
    effort: str = _DEFAULT_EFFORT,
    max_anchors: int = 80,
    min_separation_m: float = 2.0,
    refine: bool = True,
    coverage_target_pct: float = 100.0,
    coverage_mode: str = "full_pass",
    coverage_volume: bool = False,
    coarse_xy_m: float = 4.0,
    fine_xy_m: float = 1.5,
    atten_db_per_m: float | None = None,
    hard_block_m: float | None = None,
    channel: int = 5,
    wall_material: str = "generic",
    antenna_model: str = "monopole",
    required_los: int = 3,
    required_detectable: int = 4,
) -> dict[str, Any]:
    """Place anchors and score 3D coverage.

    Adaptive (default): solve a coarse grid first, then refine the grid step by
    step, warm-starting each level with the anchors already chosen, driving
    toward ``coverage_target_pct`` under ``coverage_mode``. Far faster than
    solving a fine grid from scratch and the layout is verified at fine
    resolution. ``adaptive=false`` runs a single pass on the upload-time volume.

    ``effort`` ("fast"/"balanced"/"thorough") sets candidate density — the
    speed⇄coverage dial. Changing it re-derives the candidate set.

    RF model knobs (DWM3000 datasheet Rev B): ``channel`` (5 = 6489.6 MHz /
    9 = 7987.2 MHz), ``antenna_model`` ("monopole" = vertical-monopole toroid /
    "omni" = isotropic), ``wall_material`` (representative material for all solid
    the rays cross), and the coverage rule ``required_los`` / ``required_detectable``.
    """
    st = _require_loaded()
    with _LOCK:
        t0 = time.perf_counter()
        # Re-derive candidates if the effort dial moved (keeps the preview and
        # the optimized set consistent).
        if effort in _EFFORT and effort != st.get("effort"):
            st["candidates"] = _derive_for_effort(st["vg"], effort)
            st["effort"] = effort

        # Per-run RF model: channel-specific hardware, a representative material,
        # the antenna pattern, and the coverage rule. None of this mutates the
        # shared profile or the upload-time site.
        hw = _hardware_for_channel(channel)
        rf = _resolve_rf(wall_material, antenna_model)
        required_los_eff = max(0, min(required_los, required_detectable))
        site = build_site_3d(
            st["name"], st["vg"], tag_height_m=_TAG_HEIGHT_M,
            required_los=required_los_eff, required_detectable=required_detectable,
        )

        if adaptive:
            res = optimize_3d_adaptive(
                st["vg"], st["candidates"], site, hw,
                coarse_xy_m=coarse_xy_m, fine_xy_m=fine_xy_m,
                coverage_target_pct=coverage_target_pct, coverage_mode=coverage_mode,
                tag_height_m=_TAG_HEIGHT_M, coverage_volume=coverage_volume,
                max_anchors=max_anchors, refine=refine, min_separation_m=min_separation_m,
                atten_db_per_m=atten_db_per_m, hard_block_m=hard_block_m, rf=rf,
            )
            ev = res.evaluation
            payload: dict[str, Any] = {
                "adaptive": True,
                "anchors": scene.anchors_json(res.selected_candidates),
                "coverage": scene.coverage_json(ev, res.grid_points),
                "kpis": _kpis(res.selected_candidates, ev),
                "per_target": _per_target(ev),
                "termination": res.termination_reason,
                "redundancy_verified": res.redundancy_verified,
                "coverage_target_pct": res.coverage_target_pct,
                "reached_target": res.reached_target,
                "coverage_mode": res.coverage_mode,
                "levels": [
                    {
                        "xy_spacing_m": lv.xy_spacing_m,
                        "z_spacing_m": lv.z_spacing_m,
                        "grid_points": lv.grid_points,
                        "anchors": lv.anchors,
                        "pass_pct": lv.overall_pass_pct,
                        "outage_pct": lv.outage_pct,
                        "passes_site": lv.passes_site,
                        "elapsed_s": lv.elapsed_s,
                    }
                    for lv in res.levels
                ],
                "timings": {
                    "total_s": round(res.elapsed_s, 2),
                    "table_s": round(sum(lv.table_build_s for lv in res.levels), 2),
                    "greedy_s": round(sum(lv.greedy_s for lv in res.levels), 2),
                    "refine_s": round(res.refine_s, 2),
                    "redundancy_s": round(res.redundancy_s, 2),
                },
                "volume_points": len(res.grid_points),
            }
        else:
            res = optimize_3d(
                st["vg"], st["candidates"], st["volume"], site, hw,
                max_anchors=max_anchors, refine=refine, min_separation_m=min_separation_m,
                atten_db_per_m=atten_db_per_m, hard_block_m=hard_block_m, rf=rf,
            )
            ev = res.evaluation
            payload = {
                "adaptive": False,
                "anchors": scene.anchors_json(res.selected_candidates),
                "coverage": scene.coverage_json(ev, res.grid_points),
                "kpis": _kpis(res.selected_candidates, ev),
                "per_target": _per_target(ev),
                "termination": res.termination_reason,
                "redundancy_verified": res.redundancy_verified,
                "coverage_target_pct": 100.0,
                "reached_target": ev.passes_site,
                "coverage_mode": site.settings.coverage_mode,
                "levels": [],
                "timings": {
                    "total_s": round(res.elapsed_s, 2),
                    "table_s": round(res.table_build_s, 2),
                    "greedy_s": round(res.greedy_s, 2),
                    "refine_s": round(res.refine_s, 2),
                    "redundancy_s": round(res.redundancy_s, 2),
                },
                "volume_points": len(res.grid_points),
            }
        # Record the RF model actually used, so the UI can show it and the result
        # is self-describing (datasheet-grounded DWM3000 settings).
        valid_mats = {m["id"] for m in _MATERIAL_OPTIONS}
        payload["rf"] = {
            "channel": channel if channel in CHANNEL_CENTER_HZ else 5,
            "center_freq_mhz": round(hw.center_frequency_hz / 1e6, 1),
            "tx_eirp_dbm": hw.tx_power_dbm,
            "antenna_model": rf["antenna_model"],
            "wall_material": wall_material if wall_material in valid_mats else "generic",
            "atten_db_per_m": round(float(rf.get("atten_db_per_m", 16.0)), 1),
            "required_los": required_los_eff,
            "required_detectable": required_detectable,
        }
        _STATE["optimize"] = {"result": res, "payload": payload}
        payload["elapsed_s"] = round(time.perf_counter() - t0, 2)
    return payload


@app.get("/api/coverage")
def coverage() -> dict[str, Any]:
    st = _require_loaded()
    if st.get("optimize") is None:
        raise HTTPException(409, "no optimization run yet")
    return st["optimize"]["payload"]
