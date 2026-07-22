"""Minimal SiteModel construction for the 3D planner.

The reused optimizer functions (``evaluate_layout`` / ``greedy_construct`` /
``local_search`` / ``patch_for_redundancy``) read only ``site.settings``,
``site.cost_model`` and ``site.constraints`` — never the 2D geometry. So we
build a schema-valid SiteModel carrying the right *settings*, with the footprint
outline recorded as the (single) tracking zone for provenance and so the scene
can draw the floor/roof extent. The blueprint fields are filled with a nominal
scale to satisfy the schema; nothing in the 3D path renders a 2D raster.
"""
from __future__ import annotations

import cv2
import numpy as np

from anchorplan.schema import (
    Blueprint,
    Point2D,
    Scale,
    ScaleLine,
    SiteModel,
    Tag,
    TrackingZone,
)
from anchorplan.schema.site import AccuracyTarget, ReferencePoint, Settings

from .voxel import VoxelGrid


def footprint_polygon(vg: VoxelGrid) -> list[Point2D]:
    """Outer outline of the building footprint, in metres.

    The user's rule from the 2D app carries over: the outermost walls ARE the
    tracking region. Here that's the outer contour of the voxel footprint.
    """
    mask = (vg.footprint.astype(np.uint8) * 255).T  # (ny, nx) for cv2 (row=y)
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        # Fall back to the grid bbox.
        nx, ny, _ = vg.occ.shape
        ox, oy = float(vg.origin[0]), float(vg.origin[1])
        w, h = nx * vg.size, ny * vg.size
        return [
            Point2D(x=ox, y=oy),
            Point2D(x=ox + w, y=oy),
            Point2D(x=ox + w, y=oy + h),
            Point2D(x=ox, y=oy + h),
        ]
    c = max(cnts, key=cv2.contourArea)
    eps = 0.01 * cv2.arcLength(c, True)
    approx = cv2.approxPolyDP(c, eps, True).reshape(-1, 2)
    return [
        Point2D(
            x=float(vg.origin[0] + col * vg.size),
            y=float(vg.origin[1] + row * vg.size),
        )
        for col, row in approx
    ]


def build_site_3d(
    name: str,
    vg: VoxelGrid,
    tag_height_m: float = 1.2,
    *,
    coverage_mode: str = "no_outage",
    visibility_mode: str = "mixed",
    required_detectable: int = 4,
    required_los: int = 3,
    gdop_threshold: float = 4.0,
    angular_spread_min_deg: float = 20.0,
    redundancy_mode: str = "none",
    accuracy_targets: list[AccuracyTarget] | None = None,
) -> SiteModel:
    """Assemble a schema-valid SiteModel that carries 3D-appropriate settings.

    Defaults mirror the blueprint optimizer's criteria, with two deliberate
    choices for a full 3D volume: ``coverage_mode="no_outage"`` (every voxel of
    the volume must be locatable by ≥3 anchors — a meaningful "no blind spots"
    target, vs. the stricter blueprint ``full_pass``) and a slightly looser
    angular-spread floor since vertical anchor diversity helps geometry.
    """
    poly = footprint_polygon(vg)
    settings = Settings(
        coverage_mode=coverage_mode,  # type: ignore[arg-type]
        visibility_mode=visibility_mode,  # type: ignore[arg-type]
        required_detectable=required_detectable,
        required_los=required_los,
        gdop_threshold=gdop_threshold,
        angular_spread_min_deg=angular_spread_min_deg,
        redundancy_mode=redundancy_mode,  # type: ignore[arg-type]
        ceiling_mount_height_m=round(max(2.5, vg.ceiling_z - 0.15), 2),
    )
    if accuracy_targets:
        settings.accuracy_targets = accuracy_targets

    mount_default = round(max(2.2, vg.ceiling_z - 0.3), 2)
    return SiteModel(
        project_name=name,
        units="m",
        blueprint=Blueprint(
            image_filename="scan.png",
            scale=Scale(
                real_per_px=vg.size,
                scale_line=ScaleLine(x1=0.0, y1=0.0, x2=1.0, y2=0.0, real_distance=vg.size),
            ),
        ),
        tag=Tag(type="worker-worn", height_m=tag_height_m),
        settings=settings,
        tracking_zones=[
            TrackingZone(id="vol", polygon=poly, mount_height_default_m=mount_default)
        ],
        reference_point=ReferencePoint(x=0.0, y=0.0, label="scan origin"),
    )
