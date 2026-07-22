"""Shared pytest fixtures."""
from __future__ import annotations

import pytest

from anchorplan.schema import (
    Blueprint,
    CeilingZone,
    Column,
    ManualCandidate,
    NoMountZone,
    Obstacle,
    Point2D,
    Rack,
    ReferencePoint,
    Scale,
    ScaleLine,
    Scenario,
    ScenarioEvaluation,
    SelectedAnchor,
    SiteModel,
    Tag,
    TrackingZone,
    Wall,
)


@pytest.fixture
def png_bytes() -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"fake blueprint payload for tests"


@pytest.fixture
def minimal_site() -> SiteModel:
    """The smallest valid SiteModel — one tracking zone, one wall, no result."""
    return SiteModel(
        project_name="Minimal Site",
        units="m",
        blueprint=Blueprint(
            image_filename="placeholder.png",
            scale=Scale(
                real_per_px=0.05,
                scale_line=ScaleLine(x1=0, y1=0, x2=100, y2=0, real_distance=5.0),
            ),
        ),
        tag=Tag(type="worker-worn", height_m=1.2),
        tracking_zones=[
            TrackingZone(
                id="tz1",
                polygon=[
                    Point2D(x=0, y=0),
                    Point2D(x=20, y=0),
                    Point2D(x=20, y=15),
                    Point2D(x=0, y=15),
                ],
                mount_height_default_m=3.0,
            )
        ],
        walls=[Wall(id="w1", p1=Point2D(x=0, y=0), p2=Point2D(x=20, y=0))],
        reference_point=ReferencePoint(x=0, y=0, label="NW corner"),
    )


@pytest.fixture
def full_site() -> SiteModel:
    """A SiteModel exercising every geometry type and a sample scenario."""
    return SiteModel(
        project_name="Full Site Fixture",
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
                id="tz_warehouse",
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
            Wall(
                id="w_internal",
                p1=Point2D(x=25, y=0),
                p2=Point2D(x=25, y=12),
                material_id="drywall",
                blocks_los=False,
                reflection_risk="low",
            ),
        ],
        obstacles=[
            Obstacle(
                id="machine_a",
                polygon=[
                    Point2D(x=10, y=10),
                    Point2D(x=13, y=10),
                    Point2D(x=13, y=13),
                    Point2D(x=10, y=13),
                ],
                object_type="machine",
                material_id="metal",
                reflection_risk="high",
            )
        ],
        columns=[
            Column(id="col_a", x=12, y=20, material_id="concrete", mount_height_m=4.5),
            Column(id="col_b", x=38, y=20, material_id="concrete", mount_height_m=4.5),
        ],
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
                id="manual_preferred",
                x=5,
                y=5,
                mount_type="wall",
                mount_height_m=3.0,
                preferred=True,
            )
        ],
        reference_point=ReferencePoint(x=0, y=0, label="SW corner"),
        scenarios=[
            Scenario(
                id="baseline",
                label="Baseline (greedy)",
                created_at_iso="2026-06-10T14:00:00Z",
                selected_anchors=[
                    SelectedAnchor(
                        id="A1",
                        candidate_id="wall_w_north_0",
                        x=10,
                        y=30,
                        z=4.5,
                        mount_type="wall",
                        antenna_orientation="wall_horizontal",
                    ),
                    SelectedAnchor(
                        id="A2",
                        candidate_id="col_a",
                        x=12,
                        y=20,
                        z=4.5,
                        mount_type="column",
                        antenna_orientation="pole_omni",
                    ),
                ],
                evaluation=ScenarioEvaluation(
                    passes_site=True,
                    num_anchors=2,
                    total_cost=350.0,
                    currency="USD",
                    per_target_area_pct=[97.0, 100.0],
                    outage_pct=0.0,
                    visibility_pass_pct=100.0,
                    gdop_pass_pct=99.0,
                    angular_spread_pass_pct=100.0,
                ),
            )
        ],
        active_scenario_id="baseline",
    )
