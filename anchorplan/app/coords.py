"""Coordinate-system conversion at the app boundary.

The editor stores geometry in **canvas pixel** coordinates (because Konva
gives mouse events in stage pixels). The optimizer and physics layers
expect geometry in **meters** (max_range_m, grid_spacing_m, etc. are all
meter-based). `Blueprint.scale.real_per_px` bridges the two.

This module converts between the two representations:
  - `site_in_meters(site)` — multiply every coord by `real_per_px`
  - `site_in_pixels(site, real_per_px)` — divide by `real_per_px`

The app calls `site_in_meters(site)` before running optimize / MC / PDF
generation. The editor never sees the meter-form site — it always works
in pixel space.

When opening a saved `.anchorproj`, the SiteModel is in pixel space (as
the editor saved it). When loading the `samples/sample_project.anchorproj`
shipped by `walkthrough.py`, the SiteModel is in METER space (the
walkthrough pre-converted before saving). Conversion is idempotent in
practice as long as `real_per_px == 1.0` for the latter — the walkthrough
sets `real_per_px = M_PER_PX`, so calling `site_in_meters` on it would
double-convert. To handle that cleanly, the walkthrough should set
`scale.real_per_px = 1.0` after pre-conversion. (Documented in
HANDOFF.md "Known things to clean up".)
"""
from __future__ import annotations

from anchorplan.schema import (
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
    SiteModel,
    TrackingZone,
    Wall,
)


def _scale_point(p: Point2D, factor: float) -> Point2D:
    return Point2D(x=p.x * factor, y=p.y * factor)


def _scale_polygon(poly: list[Point2D], factor: float) -> list[Point2D]:
    return [_scale_point(p, factor) for p in poly]


def _scale_site(site: SiteModel, factor: float, new_real_per_px: float) -> SiteModel:
    """Return a SiteModel with every geometry coord multiplied by `factor`.

    `new_real_per_px` becomes the resulting blueprint scale (so callers
    can convert back later via `site_in_pixels`).
    """
    next_site = site.model_copy(deep=True)

    next_site.tracking_zones = [
        TrackingZone(
            id=z.id,
            polygon=_scale_polygon(z.polygon, factor),
            mount_height_default_m=z.mount_height_default_m,
            allowed_mount_types=list(z.allowed_mount_types),
        )
        for z in site.tracking_zones
    ]
    next_site.walls = [
        Wall(
            id=w.id,
            p1=_scale_point(w.p1, factor),
            p2=_scale_point(w.p2, factor),
            height_m=w.height_m,
            material_id=w.material_id,
            blocks_los=w.blocks_los,
            reflection_risk=w.reflection_risk,
        )
        for w in site.walls
    ]
    next_site.obstacles = [
        Obstacle(
            id=o.id,
            polygon=_scale_polygon(o.polygon, factor),
            object_type=o.object_type,
            material_id=o.material_id,
            blocks_los=o.blocks_los,
            reflection_risk=o.reflection_risk,
        )
        for o in site.obstacles
    ]
    next_site.columns = [
        Column(
            id=c.id,
            x=c.x * factor,
            y=c.y * factor,
            material_id=c.material_id,
            mountable=c.mountable,
            mount_height_m=c.mount_height_m,
        )
        for c in site.columns
    ]
    next_site.racks = [
        Rack(
            id=r.id,
            polygon=_scale_polygon(r.polygon, factor),
            material_id=r.material_id,
            mountable_endcaps=[_scale_point(p, factor) for p in r.mountable_endcaps],
        )
        for r in site.racks
    ]
    next_site.ceiling_zones = [
        CeilingZone(
            id=z.id,
            polygon=_scale_polygon(z.polygon, factor),
            grid_spacing_m=z.grid_spacing_m,
            mount_height_m=z.mount_height_m,
        )
        for z in site.ceiling_zones
    ]
    next_site.no_mount_zones = [
        NoMountZone(
            id=z.id,
            polygon=_scale_polygon(z.polygon, factor),
        )
        for z in site.no_mount_zones
    ]
    next_site.manual_candidates = [
        ManualCandidate(
            id=m.id,
            x=m.x * factor,
            y=m.y * factor,
            mount_type=m.mount_type,
            mount_height_m=m.mount_height_m,
            antenna_orientation=m.antenna_orientation,
            preferred=m.preferred,
        )
        for m in site.manual_candidates
    ]
    if site.reference_point is not None:
        next_site.reference_point = ReferencePoint(
            x=site.reference_point.x * factor,
            y=site.reference_point.y * factor,
            label=site.reference_point.label,
        )

    # Update blueprint scale so the conversion is reversible.
    sl = site.blueprint.scale.scale_line
    next_site.blueprint = site.blueprint.model_copy(
        update={
            "scale": Scale(
                real_per_px=new_real_per_px,
                scale_line=ScaleLine(
                    x1=sl.x1 * factor,
                    y1=sl.y1 * factor,
                    x2=sl.x2 * factor,
                    y2=sl.y2 * factor,
                    real_distance=sl.real_distance,
                ),
            )
        }
    )
    return next_site


def site_in_meters(site: SiteModel) -> SiteModel:
    """Return a copy of `site` with all geometry coordinates in meters.

    Uses `site.blueprint.scale.real_per_px` as the per-pixel conversion.
    If the scale is already 1.0 (i.e. the SiteModel is already in meters,
    as produced by `samples/walkthrough.py`), returns the input unchanged.
    """
    factor = site.blueprint.scale.real_per_px
    if factor == 1.0:
        return site
    return _scale_site(site, factor=factor, new_real_per_px=1.0)


def site_in_pixels(site: SiteModel, real_per_px: float) -> SiteModel:
    """Return a copy of `site` with geometry converted from meters back to
    pixel space (used by the PDF's annotated-blueprint figure when an
    image is embedded).

    `real_per_px` should match the value that was used in `site_in_meters`
    — i.e. the editor's original blueprint scale.
    """
    if real_per_px == 0 or real_per_px == 1.0:
        return site
    return _scale_site(site, factor=1.0 / real_per_px, new_real_per_px=real_per_px)
