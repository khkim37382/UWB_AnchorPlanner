"""LAS/LAZ ingest for the 3D planner.

Reuses the robust preprocessing already written for the blueprint point-cloud
importer (``anchorplan.cv.pointcloud``): RANSAC floor leveling, yaw-to-axes
squaring, floor/ceiling detection. We deliberately do NOT run wall detection —
the 3D pipeline keeps the raw points and reasons about occlusion directly.

The result is a leveled, squared, XY-recentred point cloud plus the floor and
ceiling heights. Floor sits at z ≈ 0 (the leveler drops it there).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# Reuse the proven preprocessing primitives from the blueprint importer.
from anchorplan.cv.pointcloud import (
    _dominant_wall_yaw,
    _floor_ceiling,
    _level,
    _read_las,
    _rotate_z,
)


@dataclass
class IngestResult:
    """A cleaned point cloud ready to voxelize."""

    xyz: np.ndarray  # (N, 3) leveled + squared + XY-recentred, floor at z≈0
    floor_z: float
    ceiling_z: float
    n_points: int
    tilt_deg: float  # floor tilt corrected by leveling
    yaw_deg: float  # rotation applied to square walls to the axes
    bounds_min: np.ndarray  # (3,)
    bounds_max: np.ndarray  # (3,)


def ingest_las(data: bytes) -> IngestResult:
    """Decode + level + square + recentre raw .las/.laz bytes."""
    xyz = _read_las(data)
    n_points = int(xyz.shape[0])

    # 1. Level — rotate the RANSAC floor plane flat and drop it to z≈0.
    xyz, tilt_deg = _level(xyz)
    floor_z, ceiling_z = _floor_ceiling(xyz)

    # 2. Square — find the dominant wall direction and rotate it onto the axes
    #    so the building isn't skewed in the voxel grid.
    band = xyz[(xyz[:, 2] > floor_z + 0.3) & (xyz[:, 2] < ceiling_z - 0.3)]
    yaw_deg = _dominant_wall_yaw(band[:, :2]) if len(band) > 100 else 0.0
    if abs(yaw_deg) > 0.5:
        xyz = _rotate_z(xyz, -yaw_deg)
        floor_z, ceiling_z = _floor_ceiling(xyz)

    # 3. Recentre XY so the building's min corner sits at the origin. Keeps the
    #    voxel grid compact and the 3D scene centred near (0, 0).
    xyz = xyz.copy()
    mins = xyz.min(axis=0)
    xyz[:, 0] -= mins[0]
    xyz[:, 1] -= mins[1]
    # Floor already ≈ 0 from leveling; pin it exactly so heights read cleanly.
    xyz[:, 2] -= floor_z
    ceiling_z = float(ceiling_z - floor_z)
    floor_z = 0.0

    return IngestResult(
        xyz=xyz,
        floor_z=floor_z,
        ceiling_z=ceiling_z,
        n_points=n_points,
        tilt_deg=round(float(tilt_deg), 2),
        yaw_deg=round(float(yaw_deg), 2),
        bounds_min=xyz.min(axis=0),
        bounds_max=xyz.max(axis=0),
    )
