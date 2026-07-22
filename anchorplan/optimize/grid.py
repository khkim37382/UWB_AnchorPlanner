"""Grid sampler for tracking zones.

Produces the floor-grid points the optimizer scores against. Each point
inherits the tag's height (planner is 2.5D). Points inside an obstacle are
excluded because no tag stands inside a machine; points inside a
no_mount_zone are KEPT because that constraint applies to anchors, not tags.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from shapely.geometry import Point as ShapelyPoint
from shapely.geometry import Polygon as ShapelyPolygon
from shapely.prepared import prep  # noqa: F401  — kept for future zone prep

from anchorplan.schema.site import Point2D, SiteModel


@dataclass(frozen=True)
class GridPoint:
    id: int
    x: float
    y: float
    z: float
    tracking_zone_id: str

    @property
    def position_2d(self) -> tuple[float, float]:
        return (self.x, self.y)

    @property
    def position_3d(self) -> tuple[float, float, float]:
        return (self.x, self.y, self.z)


def _to_polygon(points: list[Point2D]) -> ShapelyPolygon:
    return ShapelyPolygon([(p.x, p.y) for p in points])


def sample_grid_points(site: SiteModel) -> list[GridPoint]:
    """Sample tracking-zone interiors at site.settings.grid_spacing_m.

    Grid origin per zone is the bounding-box min corner. Points are kept iff
    they're strictly inside the zone polygon and strictly outside every
    obstacle polygon.
    """
    spacing = site.settings.grid_spacing_m
    tag_z = site.tag.height_m

    # `covers` is closed-containment (interior + boundary) — a point on an
    # obstacle edge counts as inside it.
    obstacles_raw = [_to_polygon(o.polygon) for o in site.obstacles]

    out: list[GridPoint] = []
    point_id = 0

    for zone in site.tracking_zones:
        poly = _to_polygon(zone.polygon)
        prepared = prep(poly)
        minx, miny, maxx, maxy = poly.bounds
        xs = np.arange(minx, maxx + spacing * 0.5, spacing)
        ys = np.arange(miny, maxy + spacing * 0.5, spacing)
        for x in xs:
            for y in ys:
                p = ShapelyPoint(float(x), float(y))
                if not prepared.contains(p):
                    continue
                if any(op.covers(p) for op in obstacles_raw):
                    continue
                out.append(
                    GridPoint(
                        id=point_id,
                        x=float(x),
                        y=float(y),
                        z=tag_z,
                        tracking_zone_id=zone.id,
                    )
                )
                point_id += 1

    return out
