"""Voxel occupancy grid + 3D line-of-sight.

This is the geometry layer that replaces the blueprint's 2D wall model. The
scan is rasterized into a boolean 3D occupancy grid; a point-to-point
line-of-sight is evaluated by marching the segment through the grid and
measuring how many metres of *solid* it crosses. That obstruction length then
drives the link budget (more solid → more excess loss → lower SNR → undetectable
past a hard-block threshold), exactly mirroring how the blueprint path turns a
wall crossing into NLOS excess loss — only here it comes from the real 3D scan.

Roof synthesis: real scans rarely capture a complete ceiling, and the user
wants "wherever the height ends, assume a solid roof at that height." So we fill
the voxel layer at the detected ceiling height across the building footprint.
That roof (a) caps the coverage volume, (b) occludes upward LOS so signals don't
"escape" through gaps, and (c) gives ceiling-mounted anchors a surface to sit on
even where the scan saw nothing overhead.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
from scipy import ndimage


@dataclass
class VoxelGrid:
    """Boolean occupancy grid in a metric frame.

    occ[i, j, k] is True where the scan (or the synthesized roof) is solid.
    Voxel (i, j, k) spans world ``origin + (i, j, k) * size`` to
    ``origin + (i+1, j+1, k+1) * size``.
    """

    occ: np.ndarray  # bool (nx, ny, nz)
    origin: np.ndarray  # (3,) world coords of the (0,0,0) voxel corner
    size: float  # voxel edge length, metres
    footprint: np.ndarray  # bool (nx, ny) — filled building footprint
    floor_z: float
    ceiling_z: float
    roof_k: int  # z-index of the synthesized roof layer

    @property
    def dims(self) -> tuple[int, int, int]:
        return tuple(int(d) for d in self.occ.shape)  # type: ignore[return-value]

    @property
    def occupied_count(self) -> int:
        return int(self.occ.sum())

    def column_heights(self) -> np.ndarray:
        """(nx, ny) count of occupied voxels per vertical column (incl. roof)."""
        return self.occ.sum(axis=2)

    # ------------------------------------------------------------------ LOS

    def obstruction_batch(
        self,
        anchor: np.ndarray,
        tags: np.ndarray,
        skin_m: float = 0.25,
        chunk: int = 256,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Solid path length and occluded-sample count for one anchor → many tags.

        Samples each anchor→tag segment at half-voxel spacing and counts how many
        samples fall in occupied voxels (excluding a ``skin_m`` shell around each
        endpoint so an anchor mounted just off a wall doesn't occlude itself).

        Returns
        -------
        obstruction_m : (P,) float — metres of solid the ray crosses
        occ_count     : (P,) int   — occupied samples (0 ⇒ clear line of sight)
        """
        anchor = np.asarray(anchor, dtype=np.float64)
        tags = np.asarray(tags, dtype=np.float64)
        p = tags.shape[0]
        obstruction = np.zeros(p, dtype=np.float64)
        occ_count = np.zeros(p, dtype=np.int64)
        if p == 0:
            return obstruction, occ_count

        step = self.size * 0.5
        nx, ny, nz = self.occ.shape
        org = self.origin

        for s in range(0, p, chunk):
            blk = tags[s : s + chunk]  # (b, 3)
            diff = blk - anchor[None, :]  # (b, 3)
            length = np.linalg.norm(diff, axis=1)  # (b,)
            lmax = float(length.max()) if length.size else 0.0
            n = max(2, int(np.ceil(lmax / step)) + 1)
            t = np.linspace(0.0, 1.0, n)  # (n,)

            # Sample points (b, n, 3)
            pts = anchor[None, None, :] + t[None, :, None] * diff[:, None, :]
            # Distance from each endpoint along the ray, for the skin mask.
            dist_a = t[None, :] * length[:, None]  # (b, n)
            dist_b = (1.0 - t[None, :]) * length[:, None]
            skin = (dist_a >= skin_m) & (dist_b >= skin_m)

            idx = np.floor((pts - org[None, None, :]) / self.size).astype(np.int64)
            inb = (
                (idx[..., 0] >= 0)
                & (idx[..., 0] < nx)
                & (idx[..., 1] >= 0)
                & (idx[..., 1] < ny)
                & (idx[..., 2] >= 0)
                & (idx[..., 2] < nz)
            )
            valid = inb & skin
            ii = np.clip(idx[..., 0], 0, nx - 1)
            jj = np.clip(idx[..., 1], 0, ny - 1)
            kk = np.clip(idx[..., 2], 0, nz - 1)
            hit = self.occ[ii, jj, kk] & valid  # (b, n)

            cnt = hit.sum(axis=1)  # (b,)
            spacing = np.where(length > 0, length / (n - 1), 0.0)
            obstruction[s : s + chunk] = cnt * spacing
            occ_count[s : s + chunk] = cnt

        return obstruction, occ_count


def build_voxels(
    xyz: np.ndarray,
    floor_z: float,
    ceiling_z: float,
    size: float = 0.12,
    add_roof: bool = True,
) -> VoxelGrid:
    """Rasterize the cloud into a VoxelGrid and synthesize a roof.

    ``size`` is the voxel edge in metres (~12 cm is a good balance of wall
    fidelity vs. ray-march cost for building-scale scans).
    """
    org = xyz.min(axis=0).astype(np.float64)
    maxs = xyz.max(axis=0).astype(np.float64)
    # Make sure the grid reaches the (synthesized) ceiling even if the scan
    # didn't capture points that high.
    top = max(float(maxs[2]), float(ceiling_z))
    nx = int(np.ceil((maxs[0] - org[0]) / size)) + 1
    ny = int(np.ceil((maxs[1] - org[1]) / size)) + 1
    nz = int(np.ceil((top - org[2]) / size)) + 2

    occ = np.zeros((nx, ny, nz), dtype=bool)
    idx = np.floor((xyz - org[None, :]) / size).astype(np.int64)
    np.clip(idx[:, 0], 0, nx - 1, out=idx[:, 0])
    np.clip(idx[:, 1], 0, ny - 1, out=idx[:, 1])
    np.clip(idx[:, 2], 0, nz - 1, out=idx[:, 2])
    occ[idx[:, 0], idx[:, 1], idx[:, 2]] = True

    # Building footprint: any column that has a point, morphologically closed
    # and hole-filled so the interior reads as one solid region (the roof and
    # the coverage volume both live inside it).
    raw_fp = occ.any(axis=2).astype(np.uint8)
    k = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9))
    closed = cv2.morphologyEx(raw_fp, cv2.MORPH_CLOSE, k)
    footprint = ndimage.binary_fill_holes(closed > 0)

    roof_k = int(np.clip(round((ceiling_z - org[2]) / size), 0, nz - 1))
    if add_roof:
        # Lay a solid roof over the whole footprint at the ceiling height.
        occ[footprint, roof_k] = True

    return VoxelGrid(
        occ=occ,
        origin=org,
        size=size,
        footprint=footprint,
        floor_z=float(floor_z),
        ceiling_z=float(ceiling_z),
        roof_k=roof_k,
    )
