"""Derive anchor mount candidates from the voxel grid (no wall vectorization).

Two kinds of candidate, produced in a stable order (walls first, then ceiling)
so the reused greedy solver tie-breaks deterministically:

  - **surface mounts** — tall columns of occupied voxels are walls/columns.
    For each (sampled) tall cell we place the anchor just *off* the surface,
    offset into open interior space, so it doesn't sit buried inside the wall.
    Heights default to a typical mounting height.
  - **ceiling mounts** — a grid over the footprint at the (synthesized) roof
    height, facing down. These are what give an enclosed volume clear sightlines
    from above, just like ceiling candidates do in the blueprint optimizer.

Each candidate is the schema ``Candidate`` the optimizer already understands —
nothing here is point-cloud-specific downstream.
"""
from __future__ import annotations

import numpy as np

from anchorplan.optimize.candidates import Candidate
from anchorplan.schema.hardware import HardwareProfile

from .voxel import VoxelGrid

# Cardinal offsets used to step off a wall surface into the room.
_DIRS = [(1, 0), (-1, 0), (0, 1), (0, -1)]


def derive_candidates(
    vg: VoxelGrid,
    hardware: HardwareProfile,
    *,
    wall_spacing_m: float = 4.0,
    ceiling_spacing_m: float = 5.0,
    wall_heights_m: tuple[float, ...] = (1.6, 2.6),
    tall_frac: float = 0.45,
    surface_offset_m: float = 0.4,
) -> list[Candidate]:
    """Build the 3D candidate set. See module docstring."""
    occ = vg.occ
    nx, ny, nz = occ.shape
    size = vg.size
    org = vg.origin
    hw_id = hardware.id

    col = vg.column_heights()  # (nx, ny), includes the +1 roof voxel
    floor_to_ceiling_vox = max(1, vg.roof_k)
    tall = col >= max(4, int(tall_frac * floor_to_ceiling_vox))
    # Open interior: inside the footprint, but not a tall structure (just floor
    # + roof in that column).
    interior_open = vg.footprint & (col <= 3)

    off = max(1, int(round(surface_offset_m / size)))
    wall_step = max(1, int(round(wall_spacing_m / size)))

    def world(i: int, j: int, z: float) -> tuple[float, float, float]:
        return (
            float(org[0] + (i + 0.5) * size),
            float(org[1] + (j + 0.5) * size),
            float(z),
        )

    candidates: list[Candidate] = []
    wi = 0
    for i in range(0, nx, wall_step):
        for j in range(0, ny, wall_step):
            if not tall[i, j]:
                continue
            # Step off the surface into the first open interior direction.
            mount_ij: tuple[int, int] | None = None
            for dx, dy in _DIRS:
                ni, nj = i + dx * off, j + dy * off
                if 0 <= ni < nx and 0 <= nj < ny and interior_open[ni, nj]:
                    mount_ij = (ni, nj)
                    break
            if mount_ij is None:
                continue  # buried junction; a neighbouring cell will cover it
            mi, mj = mount_ij
            for h in wall_heights_m:
                z = vg.floor_z + h
                if z >= vg.ceiling_z - 0.1:
                    continue
                x, y, zz = world(mi, mj, z)
                candidates.append(
                    Candidate(
                        id=f"w_{wi:04d}",
                        source_type="wall",
                        source_id=f"surf_{i}_{j}",
                        x=x,
                        y=y,
                        z=zz,
                        mount_type="wall",
                        antenna_orientation="wall_horizontal",
                        hardware_profile_id=hw_id,
                    )
                )
                wi += 1

    # Ceiling grid over the footprint, just below the synthesized roof.
    ceil_step = max(1, int(round(ceiling_spacing_m / size)))
    z_ceiling = vg.ceiling_z - 0.15
    ci = 0
    for i in range(0, nx, ceil_step):
        for j in range(0, ny, ceil_step):
            if not vg.footprint[i, j]:
                continue
            x, y, zz = world(i, j, z_ceiling)
            candidates.append(
                Candidate(
                    id=f"c_{ci:04d}",
                    source_type="ceiling",
                    source_id=f"ceil_{i}_{j}",
                    x=x,
                    y=y,
                    z=zz,
                    mount_type="ceiling",
                    antenna_orientation="ceiling_downward",
                    hardware_profile_id=hw_id,
                )
            )
            ci += 1

    return candidates
