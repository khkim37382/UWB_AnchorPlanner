"""Coverage-grid sampler.

What needs locating are UWB tags, and tags ride near the floor — worn by people,
mounted on carts, forklifts, assets. So coverage only has to hold on a single
horizontal **tracking plane** at tag height, exactly like the 2D blueprint
planner. That's the default here.

Scoring a full vertical *volume* (the old behaviour, still available via
``coverage_volume=True``) is both wrong and slow for this problem: it penalises
points up near the ceiling that no tag ever occupies and that are the hardest to
give three clear lines-of-sight, and it multiplies the grid-point count by the
number of height layers — and greedy cost scales with grid points. One plane is
faster and matches reality.

Either way an XY grid runs over the footprint; points inside solid voxels (a
wall, a machine) are dropped — no tag stands inside structure. Every point
carries a real ``z`` so the reused ``evaluate_layout`` measures 3D distance and
the table carries 3D LOS.
"""
from __future__ import annotations

import numpy as np

from anchorplan.optimize.grid import GridPoint

from .voxel import VoxelGrid


def sample_volume(
    vg: VoxelGrid,
    *,
    xy_spacing_m: float = 2.0,
    z_spacing_m: float = 1.0,
    tag_height_m: float = 1.2,
    coverage_volume: bool = False,
    z_floor_clearance_m: float = 0.6,
    z_roof_clearance_m: float = 0.4,
) -> list[GridPoint]:
    """Sample the coverage grid over the footprint.

    Default (``coverage_volume=False``): a single ground tracking plane at
    ``floor + tag_height_m`` — where tags actually are. ``coverage_volume=True``
    restores the full vertical sweep, from ``floor + z_floor_clearance`` up to
    ``ceiling - z_roof_clearance`` every ``z_spacing_m``. XY runs over the
    footprint every ``xy_spacing_m``; solid voxels are skipped.
    """
    occ = vg.occ
    nx, ny, nz = occ.shape
    size = vg.size
    org = vg.origin

    if coverage_volume:
        z_lo = vg.floor_z + z_floor_clearance_m
        z_hi = vg.ceiling_z - z_roof_clearance_m
        if z_hi <= z_lo:
            z_hi = z_lo + 0.01
        zs = np.arange(z_lo, z_hi + 1e-6, z_spacing_m)
        if zs.size == 0:
            zs = np.array([z_lo])
    else:
        # Single ground tracking plane at tag height, clamped into the interior
        # in case tag_height exceeds the storey.
        z = vg.floor_z + tag_height_m
        z = min(z, vg.ceiling_z - z_roof_clearance_m)
        z = max(z, vg.floor_z + 0.05)
        zs = np.array([z])

    xy_step = max(1, int(round(xy_spacing_m / size)))

    points: list[GridPoint] = []
    pid = 0
    for z in zs:
        kv = int(np.clip(round((z - org[2]) / size), 0, nz - 1))
        for i in range(0, nx, xy_step):
            for j in range(0, ny, xy_step):
                if not vg.footprint[i, j]:
                    continue
                if occ[i, j, kv]:
                    continue  # inside a wall / structure / under the roof layer
                points.append(
                    GridPoint(
                        id=pid,
                        x=float(org[0] + (i + 0.5) * size),
                        y=float(org[1] + (j + 0.5) * size),
                        z=float(z),
                        tracking_zone_id="vol",
                    )
                )
                pid += 1
    return points
