"""End-to-end smoke check: build a SiteModel, save, load, assert equal.

Run with:  python -m anchorplan.smoke
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from anchorplan.persistence import load_project, save_project
from anchorplan.schema import (
    Blueprint,
    CeilingZone,
    Column,
    Constraints,
    HardwareProfile,
    ManualCandidate,
    MaterialLibrary,
    NoMountZone,
    Obstacle,
    Point2D,
    Rack,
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


def build_demo_site() -> SiteModel:
    return SiteModel(
        project_name="Smoke Demo Factory",
        units="m",
        blueprint=Blueprint(
            image_filename="placeholder.png",
            scale=Scale(
                real_per_px=0.025,
                scale_line=ScaleLine(x1=0, y1=0, x2=200, y2=0, real_distance=5.0),
            ),
        ),
        tag=Tag(type="worker-worn", height_m=1.2),
        tracking_zones=[
            TrackingZone(
                id="tz_main",
                polygon=[
                    Point2D(x=0, y=0),
                    Point2D(x=50, y=0),
                    Point2D(x=50, y=30),
                    Point2D(x=0, y=30),
                ],
                mount_height_default_m=4.5,
            )
        ],
        walls=[
            Wall(
                id="w_north",
                p1=Point2D(x=0, y=30),
                p2=Point2D(x=50, y=30),
                material_id="concrete",
                reflection_risk="high",
            ),
            Wall(id="w_east", p1=Point2D(x=50, y=0), p2=Point2D(x=50, y=30)),
        ],
        obstacles=[
            Obstacle(
                id="press",
                polygon=[
                    Point2D(x=10, y=10),
                    Point2D(x=14, y=10),
                    Point2D(x=14, y=14),
                    Point2D(x=10, y=14),
                ],
                object_type="machine",
                material_id="metal",
                reflection_risk="high",
            )
        ],
        columns=[Column(id="col_a", x=25, y=15, material_id="concrete", mount_height_m=4.5)],
        racks=[
            Rack(
                id="rack_1",
                polygon=[
                    Point2D(x=30, y=4),
                    Point2D(x=45, y=4),
                    Point2D(x=45, y=8),
                    Point2D(x=30, y=8),
                ],
                material_id="metal",
                mountable_endcaps=[Point2D(x=30, y=6), Point2D(x=45, y=6)],
            )
        ],
        ceiling_zones=[
            CeilingZone(
                id="ceiling_main",
                polygon=[
                    Point2D(x=0, y=15),
                    Point2D(x=50, y=15),
                    Point2D(x=50, y=30),
                    Point2D(x=0, y=30),
                ],
                grid_spacing_m=8.0,
                mount_height_m=5.5,
            )
        ],
        no_mount_zones=[
            NoMountZone(
                id="hot_zone",
                polygon=[
                    Point2D(x=20, y=20),
                    Point2D(x=24, y=20),
                    Point2D(x=24, y=24),
                    Point2D(x=20, y=24),
                ],
            )
        ],
        manual_candidates=[
            ManualCandidate(
                id="wall_pref_1",
                x=2,
                y=5,
                mount_type="wall",
                mount_height_m=3.0,
                preferred=True,
            )
        ],
        reference_point=ReferencePoint(x=0, y=0, label="SW corner"),
        constraints=Constraints(forced_candidate_ids=["wall_pref_1"]),
    )


def main() -> None:
    print("AnchorPlan schema + persistence smoke test")
    print("-" * 50)

    materials: MaterialLibrary = load_material_library()
    print(f"materials  : loaded {len(materials.materials)} ({', '.join(materials.ids())})")

    hardware: HardwareProfile = load_hardware_profile("dwm3000")
    print(
        f"hardware   : {hardware.id} — {hardware.bandwidth_hz/1e6:.0f} MHz @ "
        f"{hardware.center_frequency_hz/1e9:.1f} GHz, "
        f"anchor h={hardware.default_anchor_height_m} m, tag h={hardware.default_tag_height_m} m"
    )

    site = build_demo_site()
    print(
        f"site built : {site.project_name} | "
        f"{len(site.walls)} walls, {len(site.obstacles)} obstacles, "
        f"{len(site.columns)} columns, {len(site.racks)} racks, "
        f"{len(site.ceiling_zones)} ceiling zones, "
        f"{len(site.no_mount_zones)} no-mount zones, "
        f"{len(site.manual_candidates)} manual candidates"
    )
    print(
        f"settings   : visibility={site.settings.visibility_mode}, "
        f"detectable={site.settings.required_detectable} / LOS={site.settings.required_los}, "
        f"redundancy={site.settings.redundancy_mode}, grid={site.settings.grid_spacing_m} m"
    )
    print(
        f"accuracy   : "
        + "; ".join(
            f"p{int(t.percentile)}≤{t.threshold_m}m @ {int(t.required_area_pct)}% area"
            for t in site.settings.accuracy_targets
        )
        + f"; outage<{site.settings.max_outage_area_pct}%"
    )
    print(
        f"cost       : {site.cost_model.currency}, "
        f"hardware={site.cost_model.hardware_unit_cost}, "
        f"labor={site.cost_model.mount_labor_cost_by_type}, "
        f"manual_bonus={site.cost_model.manual_preference_bonus}"
    )

    png = b"\x89PNG\r\n\x1a\n" + b"placeholder blueprint payload"
    with tempfile.TemporaryDirectory() as td:
        out = save_project(site, png, "png", Path(td) / "smoke")
        size = out.stat().st_size
        site2, bp, ext, artifacts = load_project(out)

        expected = site.model_copy(
            update={
                "blueprint": site.blueprint.model_copy(
                    update={"image_filename": "blueprint.png"}
                )
            }
        )
        assert site2.model_dump() == expected.model_dump(), "round trip mismatch"
        assert bp == png and ext == "png" and artifacts == {}
        print(f"persistence: {out.name} ({size} bytes) — round trip OK")

    print("-" * 50)
    print("smoke OK")


if __name__ == "__main__":
    main()
