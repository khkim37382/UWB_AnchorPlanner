"""Phase 15 — programmatic end-to-end walkthrough on the sample blueprint.

Runs the entire v1 pipeline on `legacy_mvp/sample_factory_blueprint.png`
without any UI interaction:

    blueprint upload      → load PNG bytes
    CV wall detection     → detect_walls(...)
    annotate site model   → tracking zone + obstacles for machines/racks
    pre-flight            → run_preflight(...)
    optimize              → optimize(site, ...)
    Monte Carlo validate  → monte_carlo_validate(...)
    PDF report            → generate_pdf(...)
    save project          → save_project(...)

The script prints per-stage stats and writes the artifacts to
`samples/sample_project.anchorproj` + `samples/sample_report.pdf`. It
also doubles as an integration test — if any stage breaks, this script
breaks first.

Run with:
    .venv/bin/python -m samples.walkthrough
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np

from anchorplan.cv import WallDetectParams, detect_walls
from anchorplan.feasibility import run_preflight
from anchorplan.optimize import optimize
from anchorplan.persistence import save_project
from anchorplan.reports import generate_pdf
from anchorplan.schema import (
    Blueprint,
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
from anchorplan.validate import monte_carlo_validate

ROOT = Path(__file__).resolve().parent.parent
BLUEPRINT_PATH = ROOT / "legacy_mvp" / "sample_factory_blueprint.png"
SAMPLES_DIR = ROOT / "samples"

# Blueprint coordinates after visual inspection of the sample PNG
# (1200 × 800 px, "Example scale line: 100 ft" near the bottom).
#
# IMPORTANT CONVENTION (locked v1 schema): geometry coords (Wall.p1.x,
# Obstacle.polygon[i].y, etc.) are in **METERS** regardless of the
# `site.units` field, which controls display only. We multiply pixel
# coords by `M_PER_PX` before building the SiteModel.
M_PER_PX = (100.0 * 0.3048) / 452.0  # 100 ft / 452 px → m/px ≈ 0.0674

# Pixel-space coordinates from visual inspection. Converted to meters
# below via `_p()`.
TRACKING_ZONE_PX = [
    (80, 70),
    (1135, 70),
    (1135, 720),
    (80, 720),
]

# Obstacles (rooms + machines + racks) in pixel coordinates.
OBSTACLES_PX = [
    # (id, object_type, material_id, polygon_pixels)
    ("office", "room", "drywall", [(95, 95), (290, 95), (290, 270), (95, 270)]),
    ("storage", "room", "drywall", [(95, 285), (290, 285), (290, 425), (95, 425)]),
    ("machine_1", "machine", "metal",
     [(395, 150), (560, 150), (560, 310), (395, 310)]),
    ("machine_2", "machine", "metal",
     [(640, 150), (820, 150), (820, 310), (640, 310)]),
    ("rack_top", "rack", "metal",
     [(875, 175), (1040, 175), (1040, 335), (875, 335)]),
    ("rack_bottom", "rack", "metal",
     [(430, 470), (595, 470), (595, 630), (430, 630)]),
    ("machine_3", "machine", "metal",
     [(670, 470), (855, 470), (855, 630), (670, 630)]),
]


def _p(x_px: float, y_px: float) -> Point2D:
    """Pixel coordinates → meters (the schema convention for geometry)."""
    return Point2D(x=x_px * M_PER_PX, y=y_px * M_PER_PX)


def _poly_px_to_m(poly_px: list[tuple[float, float]]) -> list[Point2D]:
    return [_p(x, y) for x, y in poly_px]


def _build_site() -> SiteModel:
    obstacles = []
    for oid, obj_type, mat_id, poly_px in OBSTACLES_PX:
        obstacles.append(
            Obstacle(
                id=oid,
                polygon=_poly_px_to_m(poly_px),
                object_type=obj_type,
                material_id=mat_id,
            )
        )
    return SiteModel(
        project_name="Sample One-Story Factory",
        units="m",  # display label; geometry is already in meters
        blueprint=Blueprint(
            image_filename="sample_factory_blueprint.png",
            scale=Scale(
                real_per_px=M_PER_PX,
                scale_line=ScaleLine(
                    x1=180, y1=755, x2=632, y2=755,
                    real_distance=100.0 * 0.3048,  # 100 ft in meters
                ),
            ),
        ),
        tag=Tag(type="worker-worn", height_m=1.2),
        tracking_zones=[
            TrackingZone(
                id="floor",
                polygon=_poly_px_to_m(TRACKING_ZONE_PX),
                mount_height_default_m=3.0,
            )
        ],
        obstacles=obstacles,
        reference_point=ReferencePoint(
            x=80 * M_PER_PX, y=720 * M_PER_PX, label="SW corner"
        ),
        settings={
            "grid_spacing_m": 2.0,
            "wall_candidate_spacing_m": 8.0,
            "body_shadow_enabled": False,
            # Slightly relaxed defaults — the sample blueprint has lots of
            # metal obstacles which create hard-NLOS pockets. A real
            # deployment would either accept these as out-of-spec or move
            # the obstacles. We document this in the walkthrough.
            "accuracy_targets": [
                {"percentile": 90, "threshold_m": 0.5, "required_area_pct": 90},
                {"percentile": 99, "threshold_m": 1.5, "required_area_pct": 95},
            ],
            "max_outage_area_pct": 5.0,
        },
    )


def _section(title: str) -> None:
    print(f"\n{'─' * 70}\n  {title}\n{'─' * 70}")


def main() -> None:
    print(f"AnchorPlan v1 — end-to-end walkthrough on {BLUEPRINT_PATH.name}")

    # ---- 1. Load blueprint -----------------------------------------------
    _section("1. Load blueprint")
    blueprint_bytes = BLUEPRINT_PATH.read_bytes()
    print(f"   {len(blueprint_bytes):,} bytes")

    # ---- 2. CV wall detection -------------------------------------------
    _section("2. CV wall detection")
    t0 = time.time()
    proposed = detect_walls(
        blueprint_bytes,
        params=WallDetectParams(min_length_px=80, hough_threshold=80),
    )
    print(
        f"   detected {len(proposed)} wall segments in "
        f"{(time.time() - t0) * 1000:.0f} ms"
    )
    for i, w in enumerate(proposed[:8], 1):
        print(
            f"     #{i}: ({w.p1.x:>4.0f}, {w.p1.y:>4.0f}) → "
            f"({w.p2.x:>4.0f}, {w.p2.y:>4.0f})  "
            f"length={w.length_px:5.1f}  conf={w.confidence:.2f}"
        )
    if len(proposed) > 8:
        print(f"     ... and {len(proposed) - 8} more")

    # ---- 3. Build SiteModel ---------------------------------------------
    _section("3. Build SiteModel")
    site = _build_site()
    # Inject the detected walls into the model (converting CV's pixel-space
    # output to meters using the same M_PER_PX scale).
    for i, p in enumerate(proposed, 1):
        site.walls.append(
            Wall(
                id=f"wall_{i}",
                p1=_p(p.p1.x, p.p1.y),
                p2=_p(p.p2.x, p.p2.y),
                material_id="concrete",
            )
        )
    print(
        f"   {len(site.walls)} walls • {len(site.obstacles)} obstacles • "
        f"{len(site.tracking_zones)} tracking zone(s) • "
        f"scale {site.blueprint.scale.real_per_px:.4f} m/px"
    )
    print(
        f"   tracking zone extent: "
        f"{1135 * M_PER_PX:.1f} × {(720 - 70) * M_PER_PX:.1f} m"
    )

    # ---- 4. Pre-flight ---------------------------------------------------
    _section("4. Pre-flight feasibility")
    hardware = load_hardware_profile()
    materials = load_material_library()

    from anchorplan.optimize import generate_candidates, sample_grid_points

    candidates = generate_candidates(site, hardware)
    grid_points = sample_grid_points(site)
    feasibility = run_preflight(
        site, hardware, materials, candidates=candidates, grid_points=grid_points
    )
    by_sev = feasibility.by_severity
    print(
        f"   {len(candidates)} candidates • {len(grid_points)} grid points • "
        f"{len(by_sev['blocker'])} blockers, {len(by_sev['warning'])} warnings, "
        f"{len(by_sev['info'])} info"
    )
    for w in feasibility.warnings:
        prefix = {"blocker": "[BLOCKER]", "warning": "[warn]", "info": "[info]"}[w.severity]
        print(f"     {prefix} {w.code}: {w.message[:90]}")

    # ---- 5. Optimize -----------------------------------------------------
    _section("5. Optimize")
    t0 = time.time()
    result = optimize(site, hardware, materials, max_anchors=80, refine=True)
    print(f"   total time: {time.time() - t0:.1f} s")
    if result.halted_by_preflight:
        print("   HALTED by pre-flight — aborting walkthrough.")
        return
    ev = result.evaluation
    print(
        f"   selected {ev.num_anchors} anchors • cost "
        f"{ev.total_cost:.0f} {ev.currency} • "
        f"site {'PASSES' if ev.passes_site else 'FAILS'}"
    )
    print(
        f"   overall {ev.overall_pass_pct:.1f}% • outage {ev.outage_pct:.1f}% • "
        f"visibility {ev.visibility_pass_pct:.1f}% • GDOP {ev.gdop_pass_pct:.1f}%"
    )
    for t in ev.per_target:
        flag = "PASS" if t.target_passes_site else "FAIL"
        print(
            f"     p{int(t.percentile)}≤{t.threshold_m}{site.units}: "
            f"{t.area_pct_passing:.1f}% (need ≥{t.required_area_pct:.0f}%) → {flag}"
        )
    print(
        f"   greedy {result.greedy_s * 1000:.0f} ms • "
        f"refine {result.refinement_s * 1000:.0f} ms"
    )

    # ---- 6. Monte Carlo --------------------------------------------------
    _section("6. Monte Carlo validation")
    t0 = time.time()
    mc = monte_carlo_validate(
        result.table,
        result.selected_candidate_ids,
        site,
        n_trials=100,
        rng=np.random.default_rng(0),
    )
    print(f"   {mc.n_trials} trials × {mc.n_grid_points} grid points in "
          f"{time.time() - t0:.1f} s")
    print(
        f"   site (MC) {'PASSES' if mc.passes_site else 'FAILS'} • "
        f"outage {mc.outage_pct:.1f}%"
    )
    finite_p90 = mc.p90_array[np.isfinite(mc.p90_array)]
    if finite_p90.size:
        print(
            f"   median p90 {np.median(finite_p90) * 100:.0f} cm • "
            f"worst p90 {np.max(finite_p90) * 100:.0f} cm"
        )

    # ---- 7. PDF report --------------------------------------------------
    _section("7. PDF report")
    pdf_path = SAMPLES_DIR / "sample_report.pdf"
    t0 = time.time()
    generate_pdf(
        site,
        hardware,
        materials,
        optimization=result,
        mc=mc,
        blueprint_bytes=blueprint_bytes,
        output_path=pdf_path,
    )
    print(
        f"   {pdf_path.name} written ({pdf_path.stat().st_size:,} bytes) "
        f"in {time.time() - t0:.1f} s"
    )

    # ---- 8. Save .anchorproj --------------------------------------------
    _section("8. Save .anchorproj")
    proj_path = SAMPLES_DIR / "sample_project.anchorproj"
    save_project(site, blueprint_bytes, "png", proj_path)
    print(f"   {proj_path.name} written ({proj_path.stat().st_size:,} bytes)")

    _section("DONE — v1 walkthrough complete")
    print(f"   PDF       : samples/{pdf_path.name}")
    print(f"   Project   : samples/{proj_path.name}")
    print(f"   Anchors   : {ev.num_anchors}")
    print(
        f"   Pass rate : {ev.overall_pass_pct:.1f}% (CRLB), "
        f"{mc.per_target[0].area_pct_passing:.1f}% (MC p90)"
        if mc.per_target else ""
    )


if __name__ == "__main__":
    main()
