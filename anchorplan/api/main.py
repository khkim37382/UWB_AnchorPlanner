"""FastAPI app serving the AnchorPlan backend to the React front-end.

Run with:
    .venv/bin/uvicorn anchorplan.api.main:app --reload --port 8000

Every endpoint here is a *thin wrapper* — it loads project data and calls
the existing backend functions (``load_project``, ``run_preflight``,
``optimize``, ...) verbatim. No physics, optimizer, CV, or schema code is
modified or reimplemented. For screen one we serve the bundled sample
project so the dashboard renders real, validated numbers.
"""
from __future__ import annotations

import copy
import csv
import io
import json
import math
import shutil
import statistics
import sys
import tempfile
import time
import uuid
import zipfile
from pathlib import Path
from threading import RLock
from typing import Any

# Project root on sys.path so `anchorplan...` imports resolve when uvicorn
# is launched from the repo root (mirrors the shim in app/main.py).
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from fastapi import Body, File, Form, FastAPI, HTTPException, UploadFile  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import FileResponse, Response  # noqa: E402
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

# Render report figures headlessly (PDF generation runs in a worker thread,
# where the default macOS GUI backend raises). Must precede any pyplot import.
import matplotlib  # noqa: E402

matplotlib.use("Agg")

from anchorplan.app.coords import site_in_meters  # noqa: E402
from anchorplan.app.state import default_site  # noqa: E402
from anchorplan.cv import detect_walls, render_pdf_to_png  # noqa: E402
from anchorplan.cv.pointcloud import import_pointcloud  # noqa: E402
from anchorplan.feasibility import run_preflight  # noqa: E402
from anchorplan.optimize import (  # noqa: E402
    generate_candidates,
    optimize,
    sample_grid_points,
)
from anchorplan.optimize.evaluation import evaluate_layout  # noqa: E402
from anchorplan.optimize.physics_table import build_physics_table  # noqa: E402
from anchorplan.persistence import load_project, save_project  # noqa: E402
from anchorplan.reports import generate_pdf  # noqa: E402
from anchorplan.schema import (  # noqa: E402
    Obstacle,
    Point2D,
    TrackingZone,
    Wall,
    load_hardware_profile,
    load_material_library,
)
from anchorplan.schema.site import AccuracyTarget, NoCeilingZone  # noqa: E402
from anchorplan.validate import cluster_weak_zones, monte_carlo_validate  # noqa: E402

_TMP = Path(tempfile.mkdtemp(prefix="anchorplan_api_"))

SAMPLE_PROJECT = _PROJECT_ROOT / "samples" / "sample_project.anchorproj"

app = FastAPI(title="AnchorPlan API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── module-level cache ──────────────────────────────────────────────────
# The sample project + a coarse optimize run are computed once and reused.
# A real multi-project server would key these by project id; for screen one
# a single cached sample is the right scope.
_CACHE: dict[str, Any] = {}
# Reentrant: _fine_eval() holds the lock and calls _solve(), which re-acquires it.
_LOCK = RLock()


def _num(v: float, nd: int) -> float | None:
    """Round, but map ∞ / NaN to None (outage points have infinite error;
    JSON can't represent them and the front-end treats None as 'no data')."""
    return round(v, nd) if math.isfinite(v) else None


def _normalize(site, img_max_px: float):
    """Return (meters-space site, original m/px scale).

    The editor stores geometry in canvas PIXELS with ``real_per_px`` as the
    scale; the physics/optimizer expect METERS. We convert ONLY when the
    coordinates are on the order of the blueprint's pixel size (i.e. they're
    canvas pixels). Geometry whose coordinates are much smaller than the image
    is already in display units (metric, or a placeholder draw space) and is
    left alone — otherwise reopening a project would re-scale drawn geometry
    every time and it would drift off the blueprint. ``img_max_px`` is the
    blueprint's largest pixel dimension. The original scale is returned for
    blueprint-image / detection mapping (site_in_meters resets it to 1.0)."""
    s = site.blueprint.scale.real_per_px
    if abs(s - 1.0) < 1e-9:
        return site, s
    coords: list[float] = []
    for z in site.tracking_zones:
        for p in z.polygon:
            coords += [p.x, p.y]
    for w in site.walls:
        coords += [w.p1.x, w.p1.y, w.p2.x, w.p2.y]
    for o in site.obstacles:
        for p in o.polygon:
            coords += [p.x, p.y]
    if not coords:
        return site, s
    max_coord = max(abs(c) for c in coords)
    if img_max_px and max_coord > 0.25 * img_max_px:  # pixel-scale → to meters
        return site_in_meters(site), s
    return site, s  # already in display units


def _set_project(site, bp_bytes: bytes, bp_ext: str) -> None:
    """Normalize + cache a loaded project as the active one."""
    try:
        img_max_px = float(max(Image.open(io.BytesIO(bp_bytes)).size))
    except Exception:  # noqa: BLE001
        img_max_px = 0.0
    site, orig_scale = _normalize(site, img_max_px)
    _CACHE["site"] = site
    _CACHE["scale_m_per_px"] = orig_scale
    _CACHE["blueprint_bytes"] = bp_bytes
    _CACHE["blueprint_ext"] = bp_ext
    _CACHE["hardware"] = load_hardware_profile(site.hardware_profile_id)
    _CACHE["materials"] = load_material_library()


# ── project store (disk-backed library of .anchorproj files) ─────────────
_STORE = _PROJECT_ROOT / "web_projects"


def _ensure_store() -> None:
    _STORE.mkdir(parents=True, exist_ok=True)
    if not any(_STORE.glob("*.anchorproj")) and SAMPLE_PROJECT.exists():
        shutil.copy(SAMPLE_PROJECT, _STORE / "sample-factory.anchorproj")


def _proj_path(pid: str) -> Path:
    p = (_STORE / f"{pid}.anchorproj").resolve()
    if _STORE.resolve() not in p.parents:  # guard against path traversal
        raise HTTPException(400, "bad project id")
    return p


def _proj_summary(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {"id": path.stem, "name": path.stem,
                            "walls": 0, "obstacles": 0, "tracking_zones": 0}
    try:
        with zipfile.ZipFile(path) as z:
            data = json.loads(z.read("project.json"))
        info["name"] = data.get("project_name", path.stem)
        info["walls"] = len(data.get("walls", []))
        info["obstacles"] = len(data.get("obstacles", []))
        info["tracking_zones"] = len(data.get("tracking_zones", []))
    except Exception:  # noqa: BLE001 — a corrupt file still lists, just sparsely
        pass
    info["created"] = path.stat().st_mtime
    return info


def _open_into_cache(pid: str) -> None:
    """Load a stored project, normalize it, and make it the active one."""
    path = _proj_path(pid)
    if not path.exists():
        raise HTTPException(404, f"project not found: {pid}")
    site, bp_bytes, bp_ext, _artifacts = load_project(path)
    _set_project(site, bp_bytes, bp_ext)
    _CACHE["active_id"] = pid
    for k in ("solve", "results", "mc"):
        _CACHE.pop(k, None)


def _load_sample():
    """Ensure the ACTIVE project is loaded; return (site, hardware, materials).

    (Name kept for call-site compatibility; the store may hold many projects.)"""
    if "site" not in _CACHE:
        _ensure_store()
        pid = _CACHE.get("active_id")
        if not pid or not _proj_path(pid).exists():
            # default to the most-recently-edited project (not always the sample,
            # so its tracking zone doesn't keep reappearing on reload)
            paths = list(_STORE.glob("*.anchorproj"))
            pid = max(paths, key=lambda p: p.stat().st_mtime).stem
        _open_into_cache(pid)
    return _CACHE["site"], _CACHE["hardware"], _CACHE["materials"]


def _solve():
    """Run (and cache) one coarse optimize. Shared by coverage/results/MC.

    Coarse grid = a fast first paint; it is the same optimizer the Streamlit
    "Fast" preset runs — only the grid/candidate spacing inputs differ. The
    full OptimizationResult (incl. the physics table + selected ids) is cached
    so Monte Carlo and what-if reuse it without re-solving.
    """
    if "solve" not in _CACHE:
        with _LOCK:
            if "solve" not in _CACHE:
                site, hardware, materials = _load_sample()
                preview = copy.deepcopy(site)
                # Adaptive: scale grid AND candidate spacing to the building so
                # the fast preview stays bounded (greedy cost ∝ candidates ×
                # grid × anchors). ~200 grid points; sparse candidates on big
                # sites. Small sites (sample) stay near the 4 m / 16 m floor.
                gs = max(4.0, (_area_m2(site) / 200.0) ** 0.5)
                preview.settings.grid_spacing_m = gs
                preview.settings.wall_candidate_spacing_m = max(10.0, gs * 4.0)
                t0 = time.time()
                res = optimize(preview, hardware, materials, max_anchors=80, refine=True)
                elapsed = time.time() - t0
                if res.evaluation is None:
                    raise HTTPException(500, f"optimize halted: {res.termination_reason}")
                _CACHE["solve"] = (res, preview, elapsed)
    return _CACHE["solve"]


def _fine_eval():
    """Re-evaluate the committed layout on a fine 1 m grid (cached)."""
    if "results" not in _CACHE:
        with _LOCK:
            if "results" not in _CACHE:
                res, preview, _ = _solve()
                _site, hardware, materials = _load_sample()
                fine = copy.deepcopy(preview)
                # Adaptive: ~2500 heatmap dots regardless of building size
                # (a fixed 1 m grid would be 50k+ points on a large site).
                fine.settings.grid_spacing_m = max(1.0, (_area_m2(preview) / 2500.0) ** 0.5)
                grid = sample_grid_points(fine)
                sel = res.selected_candidates
                table = build_physics_table(fine, sel, grid, hardware, materials)
                ev = evaluate_layout([c.id for c in sel], table, fine)
                _CACHE["results"] = (ev, fine)
    return _CACHE["results"]


def _area_m2(site) -> float:
    """Bounding-box area (m²) of the site geometry, for adaptive grid sizing."""
    b = _bounds(site)
    return max((b["maxx"] - b["minx"]) * (b["maxy"] - b["miny"]), 1.0)


def _bounds(site) -> dict[str, float]:
    """Bounding box (meters) over every geometry coordinate in the site."""
    xs: list[float] = []
    ys: list[float] = []
    for z in site.tracking_zones:
        for p in z.polygon:
            xs.append(p.x)
            ys.append(p.y)
    for w in site.walls:
        xs += [w.p1.x, w.p2.x]
        ys += [w.p1.y, w.p2.y]
    for o in site.obstacles:
        for p in o.polygon:
            xs.append(p.x)
            ys.append(p.y)
    if not xs:
        return {"minx": 0.0, "miny": 0.0, "maxx": 1.0, "maxy": 1.0}
    return {"minx": min(xs), "miny": min(ys), "maxx": max(xs), "maxy": max(ys)}


def _geometry(site) -> dict[str, Any]:
    return {
        "bounds": _bounds(site),
        "zones": [[[p.x, p.y] for p in z.polygon] for z in site.tracking_zones],
        "walls": [[w.p1.x, w.p1.y, w.p2.x, w.p2.y] for w in site.walls],
        "obstacles": [
            {"type": o.object_type, "polygon": [[p.x, p.y] for p in o.polygon]}
            for o in site.obstacles
        ],
        "no_ceiling_zones": [
            [[p.x, p.y] for p in z.polygon] for z in site.no_ceiling_zones
        ],
    }


def _workflow(site, n_blockers: int) -> list[dict[str, str]]:
    """Derive a workflow-stage status list from what the site contains."""
    has_blueprint = bool(_CACHE.get("blueprint_bytes"))
    has_geometry = bool(site.walls or site.obstacles or site.tracking_zones)
    has_scale = abs(_CACHE.get("scale_m_per_px", 1.0) - 1.0) > 1e-9
    has_targets = bool(site.settings.accuracy_targets)
    coverage_ready = has_geometry and has_scale and n_blockers == 0

    def st(done: bool, ready: bool = False) -> str:
        return "done" if done else ("ready" if ready else "todo")

    return [
        {"key": "upload", "label": "Upload", "status": st(has_blueprint)},
        {"key": "annotate", "label": "Annotate", "status": st(has_geometry)},
        {"key": "settings", "label": "Settings", "status": st(has_targets)},
        {"key": "optimize", "label": "Optimize",
         "status": st("solve" in _CACHE, coverage_ready)},
        {"key": "validate", "label": "Validate",
         "status": st("mc" in _CACHE, "solve" in _CACHE)},
        {"key": "export", "label": "Export",
         "status": st(False, "solve" in _CACHE)},
    ]


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/overview")
def overview() -> dict[str, Any]:
    """Fast project snapshot: identity, composition, targets, pre-flight."""
    site, hardware, materials = _load_sample()

    candidates = generate_candidates(site, hardware)
    grid_points = sample_grid_points(site)
    report = run_preflight(site, hardware, materials, candidates, grid_points)
    by_sev = report.by_severity
    items = [
        {"severity": w.severity, "code": w.code, "message": w.message}
        for w in report.warnings
    ]
    n_blockers = len(by_sev.get("blocker", []))

    return {
        "project": {
            "id": _CACHE.get("active_id"),
            "name": site.project_name,
            "units": site.units,
            "schema_version": site.schema_version,
            "hardware_profile_id": site.hardware_profile_id,
            "hardware_name": hardware.display_name,
            "scale_real_per_px": _CACHE.get("scale_m_per_px", site.blueprint.scale.real_per_px),
            "blueprint_filename": site.blueprint.image_filename,
        },
        "composition": {
            "tracking_zones": len(site.tracking_zones),
            "walls": len(site.walls),
            "obstacles": len(site.obstacles),
            "columns": len(site.columns),
            "racks": len(site.racks),
            "manual_candidates": len(site.manual_candidates),
            "mount_points": len(site.columns) + len(site.manual_candidates),
        },
        "accuracy_targets": [
            {
                "percentile": t.percentile,
                "threshold_m": t.threshold_m,
                "required_area_pct": t.required_area_pct,
            }
            for t in site.settings.accuracy_targets
        ],
        "preflight": {
            "candidates": len(candidates),
            "grid_points": len(grid_points),
            "blockers": n_blockers,
            "warnings": len(by_sev.get("warning", [])),
            "info": len(by_sev.get("info", [])),
            "items": items,
        },
        "geometry": _geometry(site),
        "workflow": _workflow(site, n_blockers),
        "coverage_cached": "solve" in _CACHE,
    }


@app.get("/api/coverage")
def coverage() -> dict[str, Any]:
    """Live coverage KPIs + anchor placements from the cached coarse solve."""
    res, preview, elapsed = _solve()
    e = res.evaluation
    return {
        "anchors": e.num_anchors,
        "pass_pct": round(e.overall_pass_pct, 1),
        "outage_pct": round(e.outage_pct, 1),
        "visibility_pct": round(e.visibility_pass_pct, 1),
        "gdop_pct": round(e.gdop_pass_pct, 1),
        "cost": round(e.total_cost),
        "currency": e.currency,
        "site_pass": e.passes_site,
        "per_target": [
            {
                "percentile": t.percentile,
                "threshold_m": t.threshold_m,
                "required_area_pct": t.required_area_pct,
                "area_pct_passing": round(t.area_pct_passing, 1),
                "passes": t.target_passes_site,
            }
            for t in e.per_target
        ],
        "placements": [
            {
                "id": c.id,
                "x": round(c.x, 3),
                "y": round(c.y, 3),
                "z": round(c.z, 3),
                "mount_type": c.mount_type,
                "source": c.source_type,
            }
            for c in res.selected_candidates
        ],
        "grid_spacing_m": preview.settings.grid_spacing_m,
        "elapsed_s": round(elapsed, 1),
        "fidelity": "fast preview",
    }


@app.get("/api/results")
def results() -> dict[str, Any]:
    """Dense per-grid-point heatmap + clustered weak zones.

    The committed layout is re-evaluated on a FINE (1 m) grid. This is cheap
    because only the selected anchors are in the physics table — no re-optimize.
    Coverage KPIs (Workspace) stay on the optimizer's coarse grid; this is a
    higher-resolution picture of the same layout.
    """
    e, fine = _fine_eval()
    per_point = [
        {
            "x": round(p.x, 3),
            "y": round(p.y, 3),
            "overall_pass": p.overall_pass,
            "in_outage": p.in_outage,
            "detectable": p.detectable_count,
            "los": p.los_count,
            "gdop": _num(p.gdop, 3),
            "angular_spread": _num(p.angular_spread_deg, 1),
            "p90": _num(p.errors_at_targets_m[0], 4) if p.errors_at_targets_m else None,
            "p99": _num(p.errors_at_targets_m[1], 4) if len(p.errors_at_targets_m) > 1 else None,
        }
        for p in e.per_point
    ]
    zones = cluster_weak_zones(e.per_point, fine.settings.grid_spacing_m)
    weak_zones = [
        {
            "id": z.id,
            "severity": z.severity,
            "dominant_fail": z.dominant_fail_reason,
            "area_m2": round(z.area_m2, 1),
            "failing_points": z.failing_point_count,
            "suggested_fix": z.suggested_fix,
            "centroid": [round(z.centroid.x, 2), round(z.centroid.y, 2)],
            "polygon": [[round(p.x, 2), round(p.y, 2)] for p in z.polygon],
        }
        for z in zones
    ]
    return {
        "grid_spacing_m": fine.settings.grid_spacing_m,
        "bounds": _bounds(fine),
        "targets": [
            {"percentile": t.percentile, "threshold_m": t.threshold_m}
            for t in fine.settings.accuracy_targets
        ],
        "per_point": per_point,
        "weak_zones": weak_zones,
    }


@app.get("/api/montecarlo")
def montecarlo() -> dict[str, Any]:
    """Monte Carlo validation on the committed layout (cached after first run)."""
    res, preview, _ = _solve()
    if "mc" not in _CACHE:
        with _LOCK:
            if "mc" not in _CACHE:
                t0 = time.time()
                mc = monte_carlo_validate(
                    res.table, res.selected_candidate_ids, preview, n_trials=120
                )
                p90s = [p.p90_error_m for p in mc.per_point if math.isfinite(p.p90_error_m)]
                _CACHE["mc"] = {
                    "passes_site": mc.passes_site,
                    "outage_pct": round(mc.outage_pct, 1),
                    "n_trials": mc.n_trials,
                    "elapsed_s": round(time.time() - t0, 1),
                    "median_p90_cm": round(statistics.median(p90s) * 100) if p90s else None,
                    "worst_p90_cm": round(max(p90s) * 100) if p90s else None,
                    "per_target": [
                        {
                            "percentile": t.percentile,
                            "threshold_m": t.threshold_m,
                            "required_area_pct": t.required_area_pct,
                            "area_pct_passing": round(t.area_pct_passing, 1),
                            "passes": t.target_passes_site,
                        }
                        for t in mc.per_target
                    ],
                    "per_point": [
                        {
                            "x": round(p.x, 3),
                            "y": round(p.y, 3),
                            "mc_p90": _num(p.p90_error_m, 4),
                            "mc_worst": _num(p.worst_error_m, 4),
                        }
                        for p in mc.per_point
                    ],
                }
    return _CACHE["mc"]


@app.get("/api/whatif/remove")
def whatif_remove(anchor: int) -> dict[str, Any]:
    """What-if: drop one anchor and re-evaluate (fast — reuses the table)."""
    res, preview, _ = _solve()
    ids = list(res.selected_candidate_ids)
    if anchor < 0 or anchor >= len(ids):
        raise HTTPException(400, f"anchor index out of range: {anchor}")
    kept = [cid for j, cid in enumerate(ids) if j != anchor]
    base = res.evaluation
    e2 = evaluate_layout(kept, res.table, preview)
    return {
        "removed_index": anchor,
        "removed_id": ids[anchor],
        "pass_pct": round(e2.overall_pass_pct, 1),
        "delta_pass": round(e2.overall_pass_pct - base.overall_pass_pct, 1),
        "outage_pct": round(e2.outage_pct, 1),
        "delta_outage": round(e2.outage_pct - base.outage_pct, 1),
        "site_pass": e2.passes_site,
        "breaks": [] if e2.passes_site else list(e2.site_pass_reasons),
    }


@app.get("/api/optimize")
def run_optimize(
    grid: float = 4.0,
    cand: float = 10.0,
    max_anchors: int = 80,
    refine: bool = True,
    min_separation_m: float = 5.0,
) -> dict[str, Any]:
    """Run the real optimizer with the chosen grid/candidate spacing + params.

    Replaces the shared cached solve so Workspace/Results reflect the new run.
    This is the same ``optimize()`` the Streamlit speed presets call — only the
    spacing/cap inputs change.
    """
    site, hardware, materials = _load_sample()
    s = copy.deepcopy(site)
    s.settings.grid_spacing_m = grid
    s.settings.wall_candidate_spacing_m = cand
    cands = generate_candidates(s, hardware)
    grid_pts = sample_grid_points(s)
    report = run_preflight(s, hardware, materials, cands, grid_pts)

    t0 = time.time()
    res = optimize(
        s, hardware, materials,
        max_anchors=max_anchors, refine=refine, min_separation_m=min_separation_m,
    )
    elapsed = time.time() - t0
    e = res.evaluation
    if e is None:
        raise HTTPException(500, f"optimize halted: {res.termination_reason}")

    with _LOCK:
        _CACHE["solve"] = (res, s, elapsed)
        _CACHE.pop("results", None)
        _CACHE.pop("mc", None)

    return {
        "elapsed_s": round(elapsed, 1),
        "termination": str(res.termination_reason),
        "anchors": e.num_anchors,
        "pass_pct": round(e.overall_pass_pct, 1),
        "cost": round(e.total_cost),
        "currency": e.currency,
        "site_pass": e.passes_site,
        "outage_pct": round(e.outage_pct, 1),
        "visibility_pct": round(e.visibility_pass_pct, 1),
        "gdop_pct": round(e.gdop_pass_pct, 1),
        "angular_spread_pct": round(e.angular_spread_pass_pct, 1),
        "candidates": len(cands),
        "grid_points": len(grid_pts),
        "blockers": len(report.by_severity.get("blocker", [])),
        "warnings": len(report.by_severity.get("warning", [])),
        "timings": {
            "physics_table_s": round(res.physics_table_build_s, 2),
            "greedy_s": round(res.greedy_s, 2),
            "refine_s": round(res.refinement_s, 2),
            "redundancy_s": round(res.redundancy_s, 2),
        },
        "redundancy_verified": res.redundancy.verified if res.redundancy else None,
        "per_target": [
            {
                "percentile": t.percentile,
                "threshold_m": t.threshold_m,
                "required_area_pct": t.required_area_pct,
                "area_pct_passing": round(t.area_pct_passing, 1),
                "passes": t.target_passes_site,
            }
            for t in e.per_target
        ],
        "placements": [
            {"id": c.id, "x": round(c.x, 3), "y": round(c.y, 3), "z": round(c.z, 3),
             "mount_type": c.mount_type, "source": c.source_type}
            for c in res.selected_candidates
        ],
    }


def _slug(name: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in name).strip("_").lower() or "project"


def _settings_dict(s: Any) -> dict[str, Any]:
    return {
        "accuracy_targets": [
            {"percentile": t.percentile, "threshold_m": t.threshold_m, "required_area_pct": t.required_area_pct}
            for t in s.accuracy_targets
        ],
        "coverage_mode": s.coverage_mode,
        "max_outage_area_pct": s.max_outage_area_pct,
        "visibility_mode": s.visibility_mode,
        "required_detectable": s.required_detectable,
        "required_los": s.required_los,
        "gdop_threshold": s.gdop_threshold,
        "angular_spread_min_deg": s.angular_spread_min_deg,
        "redundancy_mode": s.redundancy_mode,
        "grid_spacing_m": s.grid_spacing_m,
        "wall_candidate_spacing_m": s.wall_candidate_spacing_m,
        "body_shadow_enabled": s.body_shadow_enabled,
        "ceiling_mount_enabled": s.ceiling_mount_enabled,
        "ceiling_candidate_spacing_m": s.ceiling_candidate_spacing_m,
        "ceiling_mount_height_m": s.ceiling_mount_height_m,
    }


@app.get("/api/settings")
def get_settings() -> dict[str, Any]:
    site, _hw, _mat = _load_sample()
    return _settings_dict(site.settings)


@app.put("/api/settings")
def put_settings(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Update the project's accuracy targets / thresholds and invalidate the
    cached solve. The same Settings object then feeds the next optimize()."""
    site, _hw, _mat = _load_sample()
    s = site.settings
    if "accuracy_targets" in payload:
        s.accuracy_targets = [AccuracyTarget(**t) for t in payload["accuracy_targets"]]
    for f in (
        "coverage_mode", "max_outage_area_pct", "visibility_mode", "required_detectable",
        "required_los", "gdop_threshold", "angular_spread_min_deg", "redundancy_mode",
        "body_shadow_enabled", "ceiling_mount_enabled", "ceiling_candidate_spacing_m",
        "ceiling_mount_height_m",
    ):
        if f in payload:
            setattr(s, f, payload[f])
    with _LOCK:
        for k in ("solve", "results", "mc"):
            _CACHE.pop(k, None)
    return _settings_dict(s)


@app.get("/api/detect")
def detect() -> dict[str, Any]:
    """Run classical (OpenCV Hough) wall detection on the blueprint. Returns
    proposed wall segments converted to meters so they overlay the canvas."""
    _load_sample()
    bp = _CACHE["blueprint_bytes"]
    scale = _CACHE.get("scale_m_per_px", 1.0)
    t0 = time.time()
    walls = detect_walls(bp)
    return {
        "count": len(walls),
        "ms": round((time.time() - t0) * 1000),
        "walls": [
            [w.p1.x * scale, w.p1.y * scale, w.p2.x * scale, w.p2.y * scale]
            for w in walls
        ],
    }


@app.get("/api/blueprint/meta")
def blueprint_meta() -> dict[str, Any]:
    _load_sample()
    im = Image.open(io.BytesIO(_CACHE["blueprint_bytes"]))
    scale = _CACHE.get("scale_m_per_px", 1.0)
    return {
        "w_px": im.size[0], "h_px": im.size[1], "scale": scale,
        "w_m": round(im.size[0] * scale, 3), "h_m": round(im.size[1] * scale, 3),
    }


@app.get("/api/export/project")
def export_project() -> FileResponse:
    site, _hw, _mat = _load_sample()
    name = _slug(site.project_name)
    path = _TMP / f"{name}.anchorproj"
    save_project(site, _CACHE["blueprint_bytes"], _CACHE["blueprint_ext"], path)
    return FileResponse(path, media_type="application/zip", filename=path.name)


@app.get("/api/export/anchors.csv")
def export_anchors_csv() -> Response:
    res, _preview, _ = _solve()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["label", "candidate_id", "x_m", "y_m", "z_m", "mount_type", "source"])
    for i, c in enumerate(res.selected_candidates, 1):
        w.writerow([f"A{i}", c.id, round(c.x, 3), round(c.y, 3), round(c.z, 3), c.mount_type, c.source_type])
    name = _slug(_CACHE["site"].project_name)
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{name}_anchors.csv"'},
    )


@app.get("/api/export/grid.csv")
def export_grid_csv() -> Response:
    e, _fine = _fine_eval()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["x_m", "y_m", "overall_pass", "in_outage", "detectable", "los", "gdop", "p90_m", "p99_m"])
    for p in e.per_point:
        w.writerow([
            round(p.x, 3), round(p.y, 3), int(p.overall_pass), int(p.in_outage),
            p.detectable_count, p.los_count,
            _num(p.gdop, 3),
            _num(p.errors_at_targets_m[0], 4) if p.errors_at_targets_m else "",
            _num(p.errors_at_targets_m[1], 4) if len(p.errors_at_targets_m) > 1 else "",
        ])
    name = _slug(_CACHE["site"].project_name)
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{name}_grid_points.csv"'},
    )


@app.get("/api/export/report.pdf")
def export_pdf() -> FileResponse:
    res, preview, _ = _solve()
    _site, hardware, materials = _load_sample()
    name = _slug(_CACHE["site"].project_name)
    path = _TMP / f"{name}.pdf"
    generate_pdf(preview, hardware, materials, res, None, _CACHE["blueprint_bytes"], path)
    return FileResponse(path, media_type="application/pdf", filename=path.name)


@app.get("/api/projects")
def list_projects() -> dict[str, Any]:
    """The stored project library."""
    _load_sample()  # seeds the store + ensures an active project
    items = [_proj_summary(p) for p in _STORE.glob("*.anchorproj")]
    active = _CACHE.get("active_id")
    for it in items:
        it["active"] = it["id"] == active
    items.sort(key=lambda x: (not x["active"], -x["created"]))
    return {"projects": items, "active_id": active}


@app.post("/api/projects/{pid}/open")
def open_project(pid: str) -> dict[str, Any]:
    with _LOCK:
        _open_into_cache(pid)
    return {"ok": True, "id": pid}


@app.delete("/api/projects/{pid}")
def delete_project(pid: str) -> dict[str, Any]:
    path = _proj_path(pid)
    if path.exists():
        path.unlink()
    with _LOCK:
        if _CACHE.get("active_id") == pid:
            for k in ("site", "active_id", "solve", "results", "mc"):
                _CACHE.pop(k, None)
            _load_sample()  # fall back to another stored project
    return {"ok": True, "active_id": _CACHE.get("active_id")}


@app.post("/api/projects/import")
async def import_project(file: UploadFile = File(...)) -> dict[str, Any]:
    """Add an existing ``.anchorproj`` to the library and open it."""
    data = await file.read()
    _ensure_store()
    pid = "import-" + uuid.uuid4().hex[:8]
    path = _proj_path(pid)
    path.write_bytes(data)
    try:
        with _LOCK:
            _open_into_cache(pid)
    except Exception as e:  # noqa: BLE001
        path.unlink(missing_ok=True)
        raise HTTPException(400, f"Could not open project: {e}")
    return {"ok": True, "id": pid}


@app.post("/api/projects/new")
async def new_project(
    file: UploadFile = File(...), name: str = Form("Untitled Project"),
) -> dict[str, Any]:
    """Start a fresh project from an uploaded blueprint (PDF / PNG / JPEG)."""
    raw = await file.read()
    fn = (file.filename or "blueprint").lower()
    try:
        if fn.endswith(".pdf"):
            bp_bytes, ext = render_pdf_to_png(raw), "png"
        else:
            bp_bytes = raw
            ext = "jpg" if fn.endswith((".jpg", ".jpeg")) else "png"
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Could not read blueprint: {e}")
    site = default_site()
    site.project_name = name.strip() or "Untitled Project"
    site.blueprint.image_filename = f"blueprint.{ext}"
    site.tracking_zones = []  # start empty — the user draws geometry in Annotate
    _ensure_store()
    pid = "new-" + uuid.uuid4().hex[:8]
    save_project(site, bp_bytes, ext, _proj_path(pid))
    with _LOCK:
        _open_into_cache(pid)
    return {"ok": True, "id": pid}


@app.post("/api/projects/new_pointcloud")
async def new_project_pointcloud(
    file: UploadFile = File(...), name: str = Form("Point cloud scan"),
) -> dict[str, Any]:
    """Start a fresh project from an uploaded LAS/LAZ point cloud.

    The scan is read, leveled (RANSAC floor), squared to the axes, and rendered
    as a top-down ortho raster that becomes the blueprint. Walls are
    auto-extracted with the SAME Hough detector the blueprint path uses, and the
    scanned floor footprint becomes the tracking zone. Because a scan is already
    metric, no scale-line calibration is needed — geometry lands in meters and
    the project opens in Annotate for review exactly like a blueprint import.
    """
    raw = await file.read()
    fn = (file.filename or "scan.las").lower()
    if not fn.endswith((".las", ".laz")):
        raise HTTPException(400, "expected a .las or .laz point cloud")
    try:
        result = import_pointcloud(raw, name=name.strip() or "Point cloud scan")
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Could not read point cloud: {e}")
    _ensure_store()
    pid = "pc-" + uuid.uuid4().hex[:8]
    save_project(result.site, result.blueprint_png, "png", _proj_path(pid))
    with _LOCK:
        _open_into_cache(pid)
    return {
        "ok": True,
        "id": pid,
        "pointcloud": {
            "points": result.n_points,
            "meters_per_pixel": round(result.meters_per_pixel, 4),
            "raster": [result.raster_w, result.raster_h],
            "floor_z": result.floor_z,
            "ceiling_z": result.ceiling_z,
            "storey_height_m": round(result.ceiling_z - result.floor_z, 2),
            "walls": result.n_walls,
            "footprint_area_m2": result.footprint_area_m2,
            "leveled_deg": result.leveled_deg,
            "squared_deg": result.squared_deg,
        },
    }


@app.get("/api/projects/{pid}/thumb")
def project_thumb(pid: str) -> Response:
    """Downscaled blueprint thumbnail for the library grid."""
    path = _proj_path(pid)
    if not path.exists():
        raise HTTPException(404, "project not found")
    with zipfile.ZipFile(path) as z:
        bp_name = next((n for n in z.namelist() if n.startswith("blueprint.")), None)
        if not bp_name:
            raise HTTPException(404, "no blueprint")
        data = z.read(bp_name)
    im = Image.open(io.BytesIO(data))
    im.thumbnail((480, 480))
    buf = io.BytesIO()
    im.convert("RGB").save(buf, "PNG")
    return Response(content=buf.getvalue(), media_type="image/png")


def _save_active() -> None:
    """Persist the active project to its store file + invalidate the solve."""
    pid = _CACHE.get("active_id")
    if pid:
        save_project(_CACHE["site"], _CACHE["blueprint_bytes"], _CACHE["blueprint_ext"], _proj_path(pid))
    for k in ("solve", "results", "mc"):
        _CACHE.pop(k, None)


def _rescale_site(site, f: float) -> None:
    for w in site.walls:
        w.p1.x *= f; w.p1.y *= f; w.p2.x *= f; w.p2.y *= f
    for o in site.obstacles:
        for p in o.polygon:
            p.x *= f; p.y *= f
    for z in site.tracking_zones:
        for p in z.polygon:
            p.x *= f; p.y *= f
    for c in site.columns:
        c.x *= f; c.y *= f
    for mc in site.manual_candidates:
        mc.x *= f; mc.y *= f
    if site.reference_point:
        site.reference_point.x *= f
        site.reference_point.y *= f


@app.post("/api/annotate/add")
def annotate_add(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Append a manually-drawn wall / obstacle / zone to the active project."""
    site, _hw, _mat = _load_sample()
    kind = payload.get("kind")
    pts = payload.get("points") or []
    with _LOCK:
        if kind == "wall" and len(pts) >= 2:
            site.walls.append(Wall(
                id=f"w_{uuid.uuid4().hex[:6]}",
                p1=Point2D(x=pts[0][0], y=pts[0][1]),
                p2=Point2D(x=pts[1][0], y=pts[1][1]),
            ))
        elif kind == "obstacle" and len(pts) >= 3:
            site.obstacles.append(Obstacle(
                id=f"o_{uuid.uuid4().hex[:6]}",
                polygon=[Point2D(x=p[0], y=p[1]) for p in pts],
                object_type=payload.get("object_type", "machine"),
            ))
        elif kind == "zone" and len(pts) >= 3:
            site.tracking_zones.append(TrackingZone(
                id=f"tz_{uuid.uuid4().hex[:6]}",
                polygon=[Point2D(x=p[0], y=p[1]) for p in pts],
                mount_height_default_m=3.0,
            ))
        elif kind == "no_ceiling" and len(pts) >= 3:
            site.no_ceiling_zones.append(NoCeilingZone(
                id=f"nc_{uuid.uuid4().hex[:6]}",
                polygon=[Point2D(x=p[0], y=p[1]) for p in pts],
            ))
        else:
            raise HTTPException(400, "wall needs 2 points; obstacle/zone/no_ceiling need 3+")
        _save_active()
    return {"ok": True, "walls": len(site.walls), "obstacles": len(site.obstacles),
            "tracking_zones": len(site.tracking_zones),
            "no_ceiling_zones": len(site.no_ceiling_zones)}


@app.post("/api/annotate/delete")
def annotate_delete(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Delete walls/obstacles/zones by their list index (from the marquee)."""
    site, _hw, _mat = _load_sample()
    wi = set(payload.get("walls") or [])
    oi = set(payload.get("obstacles") or [])
    zi = set(payload.get("zones") or [])
    with _LOCK:
        site.walls = [w for i, w in enumerate(site.walls) if i not in wi]
        site.obstacles = [o for i, o in enumerate(site.obstacles) if i not in oi]
        site.tracking_zones = [z for i, z in enumerate(site.tracking_zones) if i not in zi]
        _save_active()
    return {"ok": True, "walls": len(site.walls), "obstacles": len(site.obstacles),
            "tracking_zones": len(site.tracking_zones)}


@app.post("/api/annotate/walls")
def annotate_walls(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Commit a batch of wall segments [[x1,y1,x2,y2], ...] in one save
    (used by the Annotate 'Accept' button for detected walls)."""
    site, _hw, _mat = _load_sample()
    segs = payload.get("walls") or []
    with _LOCK:
        for s in segs:
            if len(s) >= 4:
                site.walls.append(Wall(
                    id=f"w_{uuid.uuid4().hex[:6]}",
                    p1=Point2D(x=s[0], y=s[1]),
                    p2=Point2D(x=s[2], y=s[3]),
                ))
        _save_active()
    return {"ok": True, "walls": len(site.walls)}


@app.post("/api/annotate/fit")
def annotate_fit() -> dict[str, Any]:
    """Salvage geometry drawn with the old (letterbox-compressed) pointer
    mapping: affine-fit the geometry's bounding box onto the blueprint's
    content (dark-pixel) bounding box so it lands back on the building."""
    site, _hw, _mat = _load_sample()
    scale = _CACHE.get("scale_m_per_px", 1.0)
    a = np.asarray(Image.open(io.BytesIO(_CACHE["blueprint_bytes"])).convert("L"))
    ys, xs = np.where(a < 200)
    if xs.size == 0:
        raise HTTPException(400, "blank blueprint")
    cminx, cmaxx = float(xs.min()) * scale, float(xs.max()) * scale
    cminy, cmaxy = float(ys.min()) * scale, float(ys.max()) * scale
    gxs: list[float] = []
    gys: list[float] = []
    for w in site.walls:
        gxs += [w.p1.x, w.p2.x]
        gys += [w.p1.y, w.p2.y]
    for o in site.obstacles:
        for p in o.polygon:
            gxs.append(p.x)
            gys.append(p.y)
    for z in site.tracking_zones:
        for p in z.polygon:
            gxs.append(p.x)
            gys.append(p.y)
    if not gxs:
        raise HTTPException(400, "no geometry to fit")
    gminx, gmaxx = min(gxs), max(gxs)
    gminy, gmaxy = min(gys), max(gys)
    sxf = (cmaxx - cminx) / max(gmaxx - gminx, 1e-6)
    syf = (cmaxy - cminy) / max(gmaxy - gminy, 1e-6)

    def fx(x: float) -> float:
        return cminx + (x - gminx) * sxf

    def fy(y: float) -> float:
        return cminy + (y - gminy) * syf

    with _LOCK:
        for w in site.walls:
            w.p1.x, w.p1.y = fx(w.p1.x), fy(w.p1.y)
            w.p2.x, w.p2.y = fx(w.p2.x), fy(w.p2.y)
        for o in site.obstacles:
            for p in o.polygon:
                p.x, p.y = fx(p.x), fy(p.y)
        for z in site.tracking_zones:
            for p in z.polygon:
                p.x, p.y = fx(p.x), fy(p.y)
        _save_active()
    return {"ok": True}


@app.post("/api/annotate/scale")
def annotate_scale(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Calibrate scale from a drawn line of known real length; rescales the
    geometry to true meters and marks the site metric."""
    site, _hw, _mat = _load_sample()
    p1, p2 = payload["p1"], payload["p2"]
    dist = float(payload["real_distance"])
    length = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
    if length <= 0 or dist <= 0:
        raise HTTPException(400, "measurement and distance must be positive")
    factor = dist / length
    with _LOCK:
        _rescale_site(site, factor)
        site.blueprint.scale.real_per_px = 1.0
        _CACHE["scale_m_per_px"] = 1.0
        _save_active()
    return {"ok": True, "factor": round(factor, 5)}


@app.post("/api/annotate/clear")
def annotate_clear(payload: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
    """Clear geometry from the active project. `what`: 'all' (default) wipes
    walls + obstacles + zones + no-ceiling zones; 'walls' wipes walls +
    obstacles; 'zones' wipes only tracking zones; 'no_ceiling' wipes only the
    no-ceiling exclusion zones."""
    what = (payload or {}).get("what", "all")
    site, _hw, _mat = _load_sample()
    with _LOCK:
        if what in ("all", "walls"):
            site.walls.clear()
            site.obstacles.clear()
        if what in ("all", "zones"):
            site.tracking_zones.clear()
        if what in ("all", "no_ceiling"):
            site.no_ceiling_zones.clear()
        _save_active()
    return {
        "ok": True, "walls": len(site.walls),
        "obstacles": len(site.obstacles), "tracking_zones": len(site.tracking_zones),
        "no_ceiling_zones": len(site.no_ceiling_zones),
    }


@app.get("/api/blueprint")
def blueprint() -> Response:
    """Raw blueprint image bytes (for a faithful raster preview if needed)."""
    _load_sample()
    bp = _CACHE.get("blueprint_bytes")
    if not bp:
        raise HTTPException(404, "no blueprint")
    ext = _CACHE.get("blueprint_ext", "png")
    media = "image/png" if ext == "png" else f"image/{ext}"
    return Response(content=bp, media_type=media)
