"""GridSampler tests."""
from __future__ import annotations

import pytest

from anchorplan.optimize import GridPoint, sample_grid_points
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
)


def _square_site(grid_spacing: float = 1.0, obstacles=None) -> SiteModel:
    return SiteModel(
        project_name="t",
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
                    Point2D(x=10, y=0),
                    Point2D(x=10, y=10),
                    Point2D(x=0, y=10),
                ],
                mount_height_default_m=3.0,
            )
        ],
        obstacles=obstacles or [],
        reference_point=ReferencePoint(x=0, y=0, label="SW"),
        settings={"grid_spacing_m": grid_spacing},
    )


def test_rectangular_zone_count():
    """10×10 zone at 1 m spacing → 11×11 grid = 121 candidate points, but
    shapely's `contains` is strict (excludes boundary), so only the strict
    interior points pass: 9×9 = 81."""
    site = _square_site(grid_spacing=1.0)
    pts = sample_grid_points(site)
    assert len(pts) == 81  # strict interior


def test_grid_points_carry_tag_height():
    site = _square_site(grid_spacing=2.0)
    pts = sample_grid_points(site)
    assert all(p.z == site.tag.height_m for p in pts)
    assert all(p.tracking_zone_id == "tz" for p in pts)


def test_grid_point_ids_are_unique():
    site = _square_site(grid_spacing=1.0)
    pts = sample_grid_points(site)
    assert len({p.id for p in pts}) == len(pts)


def test_obstacle_excluded():
    """A 4×4 obstacle in the center removes its covered grid points."""
    obstacles = [
        Obstacle(
            id="press",
            polygon=[
                Point2D(x=4, y=4),
                Point2D(x=7, y=4),
                Point2D(x=7, y=7),
                Point2D(x=4, y=7),
            ],
            material_id="metal",
            object_type="machine",
        )
    ]
    base = sample_grid_points(_square_site(grid_spacing=1.0))
    with_obs = sample_grid_points(_square_site(grid_spacing=1.0, obstacles=obstacles))
    diff = len(base) - len(with_obs)
    # The 3×3 grid of integer points {(4..7) × (4..7)} that lies on/inside
    # the rectangle should be excluded (16 points). Strict-interior is 4,
    # `covers` (boundary included) is 16 — we use covers, so 16.
    assert diff == 16


def test_returns_gridpoint_dataclass():
    pts = sample_grid_points(_square_site(grid_spacing=2.0))
    assert all(isinstance(p, GridPoint) for p in pts)
    p = pts[0]
    assert p.position_2d == (p.x, p.y)
    assert p.position_3d == (p.x, p.y, p.z)


def test_grid_excludes_boundary_of_zone():
    """Zone boundary points are excluded by shapely's strict contains."""
    pts = sample_grid_points(_square_site(grid_spacing=1.0))
    for p in pts:
        assert 0 < p.x < 10 and 0 < p.y < 10
