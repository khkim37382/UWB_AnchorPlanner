"""Position-preserving noise reduction for scanned point clouds.

Strips outliers — flying pixels, isolated speckle, sparse volumetric noise —
*without moving any surviving point*. This is deliberately **not** smoothing:
nothing here changes a coordinate. The kept points are exactly as scanned; only
the noise is dropped. That is what makes the cleaned cloud a faithful input for
RF / UWB propagation prediction, which depends on where surfaces really are.

Method: statistical outlier removal (Rusu et al. 2008), optionally followed by a
radius pass. Both run on one :class:`scipy.spatial.cKDTree`, so there is no
Open3D / PCL dependency. This is the same algorithm as MATLAB's ``pcdenoise``
(``NumNeighbors`` -> ``k``, ``Threshold`` -> ``std_ratio``).
"""
from __future__ import annotations

import numpy as np
from scipy.spatial import cKDTree


def statistical_outlier_mask(
    xyz: np.ndarray, k: int = 6, std_ratio: float = 1.5
) -> np.ndarray:
    """Keep-mask from statistical outlier removal.

    For each point, take the mean distance to its ``k`` nearest neighbours. On a
    clean surface those means cluster tightly; points whose mean neighbour
    distance exceeds ``global_mean + std_ratio · global_std`` sit in unusually
    sparse neighbourhoods — noise — and are dropped. A larger ``std_ratio`` is
    gentler (removes less); a smaller one is more aggressive.
    """
    n = len(xyz)
    if n <= k + 1:
        return np.ones(n, dtype=bool)
    tree = cKDTree(xyz)
    # k+1 neighbours because the nearest is the point itself (distance 0).
    dists, _ = tree.query(xyz, k=k + 1, workers=-1)
    mean_d = dists[:, 1:].mean(axis=1)
    thresh = float(mean_d.mean() + std_ratio * mean_d.std())
    return mean_d <= thresh


def radius_outlier_mask(
    xyz: np.ndarray, radius: float, min_neighbors: int
) -> np.ndarray:
    """Keep-mask from radius outlier removal: drop points with fewer than
    ``min_neighbors`` other points within ``radius``. Catches small floating
    clusters and dust that statistical removal — tuned to the *global* density —
    can miss."""
    n = len(xyz)
    if n == 0 or min_neighbors <= 0:
        return np.ones(n, dtype=bool)
    tree = cKDTree(xyz)
    counts = tree.query_ball_point(xyz, r=radius, return_length=True)
    return counts - 1 >= min_neighbors  # subtract the point's own hit


def _horizontal_plane_mask(
    xyz: np.ndarray,
    tol: float,
    up_axis: int,
    side: str,
    search_fraction: float,
    min_fraction: float,
) -> np.ndarray:
    """Boolean mask of the dominant horizontal plane at one end of the cloud.

    ``side="low"`` finds the floor; ``side="high"`` finds the ceiling. Both share
    the same logic — a floor and a ceiling are the same problem mirrored top to
    bottom (see :func:`floor_mask` / :func:`ceiling_mask` for the why).

    The plane is the strongest horizontal layer in the chosen band: bin the
    up-axis coordinate, pick the fullest bin within ``search_fraction`` of that
    end of the height range (walls spread across every bin, so a single dense
    layer at one extreme is a floor or ceiling), then fit a slightly tilted plane
    ``z = a·x + b·y + c`` to that slab so a non-level surface is followed rather
    than clipped. Points within ``tol`` metres of the plane are the surface.

    Returns an all-False mask when there is no convincing surface — a
    flat/degenerate cloud, or a best layer holding fewer than ``min_fraction`` of
    all points. Protection only ever *keeps* points, so a spurious detection is
    harmless.
    """
    n = len(xyz)
    if n == 0:
        return np.zeros(0, dtype=bool)
    up = xyz[:, up_axis]
    lo, hi = float(up.min()), float(up.max())
    if hi - lo < tol:  # a single sheet — no surface to distinguish from the rest
        return np.zeros(n, dtype=bool)

    # Coarsely locate the surface: the fullest histogram bin in the target band.
    nbins = max(4, int(np.ceil((hi - lo) / max(tol, 1e-6))))
    hist, edges = np.histogram(up, bins=nbins)
    if side == "low":
        in_band = edges[:-1] < lo + search_fraction * (hi - lo)
        fallback = 0
    else:  # "high" — the ceiling lives in the upper band
        in_band = edges[1:] > hi - search_fraction * (hi - lo)
        fallback = -1
    if not in_band.any():
        in_band[fallback] = True
    peak = int(np.where(in_band, hist, -1).argmax())
    level = 0.5 * (edges[peak] + edges[peak + 1])

    # Refine into a real plane: fit the slab twice so a gently sloped surface is
    # tracked. Reject a wildly tilted fit (walls crept in) and keep the flat cut.
    ax = [i for i in range(3) if i != up_axis]
    slab = np.abs(up - level) <= tol
    for _ in range(2):
        if int(slab.sum()) < 3:
            break
        pts = xyz[slab]
        design = np.column_stack([pts[:, ax[0]], pts[:, ax[1]], np.ones(len(pts))])
        coef, *_ = np.linalg.lstsq(design, pts[:, up_axis], rcond=None)
        if np.hypot(coef[0], coef[1]) > 0.5:  # > ~27° from level — not horizontal
            slab = np.abs(up - level) <= tol
            break
        fitted = coef[0] * xyz[:, ax[0]] + coef[1] * xyz[:, ax[1]] + coef[2]
        slab = np.abs(up - fitted) <= tol

    if int(slab.sum()) < max(3, int(min_fraction * n)):
        return np.zeros(n, dtype=bool)
    return slab


def floor_mask(
    xyz: np.ndarray,
    tol: float = 0.08,
    up_axis: int = 2,
    search_fraction: float = 0.45,
    min_fraction: float = 0.02,
) -> np.ndarray:
    """Boolean mask of the points that lie on the dominant floor plane.

    Why this exists: statistical outlier removal judges every point against the
    cloud's *global* density. A large floor scanned at a grazing angle is real
    but comparatively sparse, so a global threshold can flag big patches of it as
    noise — the ground quietly disappears. Detecting the floor lets the pipeline
    exempt it, so denoising strips flyers without eating the ground.

    The floor is the strongest horizontal layer in the *lower* band of the cloud
    (the fullest bin below ``search_fraction`` of the height range), refined into
    a possibly-tilted plane. Assumes the up axis is +Z (index 2), which LAS scans
    use. See :func:`_horizontal_plane_mask` for the details.
    """
    return _horizontal_plane_mask(xyz, tol, up_axis, "low", search_fraction, min_fraction)


def ceiling_mask(
    xyz: np.ndarray,
    tol: float = 0.08,
    up_axis: int = 2,
    search_fraction: float = 0.45,
    min_fraction: float = 0.02,
) -> np.ndarray:
    """Boolean mask of the points that lie on the dominant ceiling plane.

    The mirror image of :func:`floor_mask`: a ceiling scanned at a grazing angle
    is just as real-but-sparse as a grazing floor, so the same global outlier
    test can eat it. This finds the strongest horizontal layer in the *upper*
    band (the fullest bin above ``search_fraction`` of the height range from the
    top) and refines it into a possibly-tilted plane, so the pipeline can exempt
    it from removal. Assumes the up axis is +Z (index 2).
    """
    return _horizontal_plane_mask(xyz, tol, up_axis, "high", search_fraction, min_fraction)


def denoise(
    xyz: np.ndarray,
    k: int = 6,
    std_ratio: float = 1.5,
    radius: float | None = None,
    min_neighbors: int = 0,
    protect: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Remove outliers and return ``(clean_xyz, keep_mask)``.

    Position-preserving: ``clean_xyz`` is exactly ``xyz[keep_mask]`` — every
    surviving point keeps its scanned coordinates; nothing is averaged or
    projected. Runs statistical outlier removal, then an optional radius pass
    when both ``radius`` and ``min_neighbors`` are given.

    ``protect`` is an optional boolean mask (aligned to ``xyz``) of points that
    must never be dropped — e.g. the detected floor or ceiling (see
    :func:`floor_mask` / :func:`ceiling_mask`). Those points are re-added to the
    keep-mask after every removal pass.
    """
    keep = statistical_outlier_mask(xyz, k, std_ratio)
    if radius and min_neighbors > 0:
        sub = radius_outlier_mask(xyz[keep], radius, min_neighbors)
        keep[np.where(keep)[0][~sub]] = False
    if protect is not None:
        keep = keep | protect
    return xyz[keep], keep
