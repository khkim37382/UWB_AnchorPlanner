"""Candidate generation.

Walks every mountable source in the SiteModel and produces a flat list of
anchor candidates the optimizer can choose from. Each Candidate carries
enough metadata to (a) compute its install cost via CostModel.cost_of and
(b) be looked up later as a SelectedAnchor in a Scenario.

Candidates are NOT filtered by accuracy here — that's evaluate_layout's job.
They ARE filtered by hard placement constraints: no_mount_zones, banned IDs,
and (for columns) `mountable=False`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from shapely.geometry import Point as ShapelyPoint
from shapely.geometry import Polygon as ShapelyPolygon

from anchorplan.schema.cost import MountType
from anchorplan.schema.hardware import HardwareProfile
from anchorplan.schema.site import AntennaOrientation, Point2D, SiteModel

CandidateSource = MountType  # one of: wall, column, ceiling, rack, manual


@dataclass(frozen=True)
class Candidate:
    """One anchor placement option the optimizer can pick.

    Coordinates are real-world (same units as the SiteModel). Heights live
    in z for the 2.5D model. Mount/antenna metadata feeds the physics layer.
    """

    id: str
    source_type: CandidateSource
    source_id: str  # id of the parent geometry object (wall_w1, col_a, ...)
    x: float
    y: float
    z: float
    mount_type: MountType
    antenna_orientation: AntennaOrientation
    hardware_profile_id: str
    preferred: bool = False

    @property
    def position_2d(self) -> tuple[float, float]:
        return (self.x, self.y)

    @property
    def position_3d(self) -> tuple[float, float, float]:
        return (self.x, self.y, self.z)


# ----- helpers ----------------------------------------------------------


def _to_shapely_polygon(points: list[Point2D]) -> ShapelyPolygon:
    return ShapelyPolygon([(p.x, p.y) for p in points])


def _inside_any(no_mount_polys: list[ShapelyPolygon], x: float, y: float) -> bool:
    """Boundary-inclusive: a candidate exactly on a no-mount edge is excluded."""
    if not no_mount_polys:
        return False
    pt = ShapelyPoint(x, y)
    return any(p.covers(pt) for p in no_mount_polys)


def _wall_length(p1: Point2D, p2: Point2D) -> float:
    return float(((p2.x - p1.x) ** 2 + (p2.y - p1.y) ** 2) ** 0.5)


def _wall_interpolate(p1: Point2D, p2: Point2D, fraction: float) -> tuple[float, float]:
    t = max(0.0, min(1.0, fraction))
    return (p1.x + (p2.x - p1.x) * t, p1.y + (p2.y - p1.y) * t)


# ----- per-source generators --------------------------------------------


def _wall_candidates(
    site: SiteModel,
    hardware: HardwareProfile,
    no_mount: list[ShapelyPolygon],
) -> list[Candidate]:
    spacing = site.settings.wall_candidate_spacing_m
    height = hardware.default_anchor_height_m
    out: list[Candidate] = []
    for w in site.walls:
        length = _wall_length(w.p1, w.p2)
        if length <= 1e-9:
            continue
        # Positions at i·spacing for i = 0..⌊length/spacing⌋, then one extra
        # at the endpoint if the remainder is more than half a step.
        n_full = int(length // spacing)
        positions: list[float] = [i * spacing for i in range(n_full + 1)]
        if (length - positions[-1]) > spacing / 2.0:
            positions.append(length)
        for i, dist_along in enumerate(positions):
            x, y = _wall_interpolate(w.p1, w.p2, dist_along / length)
            if _inside_any(no_mount, x, y):
                continue
            out.append(
                Candidate(
                    id=f"wall_{w.id}_{i}",
                    source_type="wall",
                    source_id=w.id,
                    x=x,
                    y=y,
                    z=height,
                    mount_type="wall",
                    antenna_orientation="wall_horizontal",
                    hardware_profile_id=site.hardware_profile_id,
                )
            )
    return out


def _column_candidates(
    site: SiteModel,
    no_mount: list[ShapelyPolygon],
) -> list[Candidate]:
    out: list[Candidate] = []
    for c in site.columns:
        if not c.mountable:
            continue
        if _inside_any(no_mount, c.x, c.y):
            continue
        out.append(
            Candidate(
                id=f"col_{c.id}",
                source_type="column",
                source_id=c.id,
                x=c.x,
                y=c.y,
                z=c.mount_height_m,
                mount_type="column",
                antenna_orientation="pole_omni",
                hardware_profile_id=site.hardware_profile_id,
            )
        )
    return out


def _ceiling_candidates(
    site: SiteModel,
    no_mount: list[ShapelyPolygon],
) -> list[Candidate]:
    out: list[Candidate] = []
    for cz in site.ceiling_zones:
        poly = _to_shapely_polygon(cz.polygon)
        minx, miny, maxx, maxy = poly.bounds
        step = cz.grid_spacing_m
        # Snap to grid origin at the zone's min corner
        nx = max(1, int((maxx - minx) // step) + 1)
        ny = max(1, int((maxy - miny) // step) + 1)
        idx = 0
        for i in range(nx):
            x = minx + (i + 0.5) * step
            if x > maxx:
                break
            for j in range(ny):
                y = miny + (j + 0.5) * step
                if y > maxy:
                    break
                if not poly.contains(ShapelyPoint(x, y)):
                    continue
                if _inside_any(no_mount, x, y):
                    continue
                out.append(
                    Candidate(
                        id=f"ceiling_{cz.id}_{idx}",
                        source_type="ceiling",
                        source_id=cz.id,
                        x=float(x),
                        y=float(y),
                        z=cz.mount_height_m,
                        mount_type="ceiling",
                        antenna_orientation="ceiling_downward",
                        hardware_profile_id=site.hardware_profile_id,
                    )
                )
                idx += 1
    return out


def _auto_ceiling_candidates(
    site: SiteModel,
    no_mount: list[ShapelyPolygon],
    no_ceiling: list[ShapelyPolygon],
) -> list[Candidate]:
    """Ceiling-mount candidates on a grid over the tracking area.

    Generated when ``settings.ceiling_mount_enabled`` is True. This is what
    lets the optimizer cover enclosed rooms under strict line-of-sight — a
    ceiling anchor looks straight down into its room, which a perimeter wall
    anchor can't. Points inside any no_ceiling_zone (or no_mount_zone) are
    skipped, so the user can carve out areas where ceiling mounting isn't
    possible (skylights, atria, open-to-below, high bays).
    """
    s = site.settings
    step = s.ceiling_candidate_spacing_m
    z = s.ceiling_mount_height_m
    out: list[Candidate] = []
    for tz in site.tracking_zones:
        poly = _to_shapely_polygon(tz.polygon)
        minx, miny, maxx, maxy = poly.bounds
        nx = max(1, int((maxx - minx) // step) + 1)
        ny = max(1, int((maxy - miny) // step) + 1)
        idx = 0
        for i in range(nx):
            x = minx + (i + 0.5) * step
            if x > maxx:
                break
            for j in range(ny):
                y = miny + (j + 0.5) * step
                if y > maxy:
                    break
                if not poly.contains(ShapelyPoint(x, y)):
                    continue
                if _inside_any(no_mount, x, y) or _inside_any(no_ceiling, x, y):
                    continue
                out.append(
                    Candidate(
                        id=f"ceiling_auto_{tz.id}_{idx}",
                        source_type="ceiling",
                        source_id=tz.id,
                        x=float(x),
                        y=float(y),
                        z=z,
                        mount_type="ceiling",
                        antenna_orientation="ceiling_downward",
                        hardware_profile_id=site.hardware_profile_id,
                    )
                )
                idx += 1
    return out


def _rack_candidates(
    site: SiteModel,
    hardware: HardwareProfile,
    no_mount: list[ShapelyPolygon],
) -> list[Candidate]:
    height = hardware.default_anchor_height_m
    out: list[Candidate] = []
    for r in site.racks:
        for i, ep in enumerate(r.mountable_endcaps):
            if _inside_any(no_mount, ep.x, ep.y):
                continue
            out.append(
                Candidate(
                    id=f"rack_{r.id}_endcap_{i}",
                    source_type="rack",
                    source_id=r.id,
                    x=ep.x,
                    y=ep.y,
                    z=height,
                    mount_type="rack",
                    antenna_orientation="wall_horizontal",
                    hardware_profile_id=site.hardware_profile_id,
                )
            )
    return out


def _manual_candidates(
    site: SiteModel,
    no_mount: list[ShapelyPolygon],
) -> list[Candidate]:
    out: list[Candidate] = []
    for m in site.manual_candidates:
        if _inside_any(no_mount, m.x, m.y):
            continue
        out.append(
            Candidate(
                id=f"manual_{m.id}",
                source_type="manual",
                source_id=m.id,
                x=m.x,
                y=m.y,
                z=m.mount_height_m,
                mount_type=m.mount_type,
                antenna_orientation=m.antenna_orientation,
                hardware_profile_id=site.hardware_profile_id,
                preferred=m.preferred,
            )
        )
    return out


# ----- top-level generator ----------------------------------------------


def generate_candidates(
    site: SiteModel, hardware: HardwareProfile
) -> list[Candidate]:
    """Produce all mount candidates for the site.

    Order is stable per source: walls (in declaration order), columns,
    ceiling-zone grids, rack endcaps, manual candidates. This stability
    matters because greedy tie-breaking on cost is deterministic.

    Banned candidates (in `site.constraints.banned_candidate_ids`) are
    filtered out. Candidates inside any no_mount_zone are filtered out.
    """
    no_mount = [_to_shapely_polygon(z.polygon) for z in site.no_mount_zones]
    no_ceiling = [_to_shapely_polygon(z.polygon) for z in site.no_ceiling_zones]

    out: list[Candidate] = []
    out.extend(_wall_candidates(site, hardware, no_mount))
    out.extend(_column_candidates(site, no_mount))
    if site.settings.ceiling_mount_enabled:
        # Explicit ceiling zones win if the user drew them; otherwise fall back
        # to an auto grid over the tracking area. Both honour no_ceiling_zones
        # so the user can carve out areas where ceiling mounting isn't possible.
        if site.ceiling_zones:
            out.extend(_ceiling_candidates(site, no_mount + no_ceiling))
        else:
            out.extend(_auto_ceiling_candidates(site, no_mount, no_ceiling))
    out.extend(_rack_candidates(site, hardware, no_mount))
    out.extend(_manual_candidates(site, no_mount))

    banned = set(site.constraints.banned_candidate_ids)
    if banned:
        out = [c for c in out if c.id not in banned]

    return out


def filter_iterable_by_ids(
    candidates: Iterable[Candidate], allowed_ids: set[str]
) -> list[Candidate]:
    """Convenience for greedy/refinement passes that need a candidate subset."""
    return [c for c in candidates if c.id in allowed_ids]
