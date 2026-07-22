"""Turn a clean synthetic point cloud into a realistic terrestrial-laser scan.

The repo's ``cad_exports/office.las`` is a *perfect* export: it was sampled
uniformly over the STL surface, so it is dense everywhere, dead level, exactly
axis-aligned and noise-free. A real scan from a tripod LiDAR (Leica BLK360 /
Faro / NavVis-class instrument) looks nothing like that. This script re-derives
a believable scan from the clean cloud by simulating the physics of how a laser
scanner actually acquires points:

  1. **Multiple setups.** A building this size is captured from several tripod
     positions. We place a grid of scanner origins at instrument height and
     measure the cloud independently from each, tagging every point with the
     setup that saw it (``point_source_id``) — exactly like a registered
     multi-scan project.

  2. **Line-of-sight occlusion (scan shadows).** From each setup we keep only
     the *nearest* surface along each laser direction (a spherical depth
     buffer) and only surfaces whose normal faces the scanner. Everything
     behind a wall or a desk from that setup is shadowed — the holes you always
     see in real data. Overlapping setups fill each other's shadows.

  3. **Density falloff.** Because each setup samples on a fixed angular grid,
     points thin out with range as ~1/r^2 and at grazing incidence, giving the
     characteristic dense-near / sparse-far texture and the bald rings on the
     floor under each tripod.

  4. **Range noise.** Each kept point is jittered *along the beam* by Gaussian
     noise that grows with range and incidence angle (a few mm near, cm-scale
     far / grazing) — real ranging error, not the surface-normal noise the
     clean exporter used.

  5. **Registration error.** Each setup is nudged by a small rigid offset, so
     surfaces seen by two setups split slightly — the faint "double wall" of an
     imperfect registration.

  6. **Glass / specular dropout.** A few window-shaped panels are punched out of
     vertical surfaces (glass and mirrors return nothing to the scanner).

  7. **Flying pixels & strays.** A sprinkle of mixed-pixel artifacts smeared
     along the beam at depth edges, plus a few volumetric outliers (dust, people
     mid-scan, stray reflections).

  8. **Not level, not square.** Finally the whole cloud is given a small tilt
     and yaw so it is *not* pre-leveled or axis-aligned — this is the messiness
     the importer's RANSAC-level / yaw-square steps exist to undo.

Intensity is synthesised from incidence and range (16-bit, as real scanners
store it). Normals are dropped — a raw scan does not ship computed normals.

Usage:
    python scripts/scan_realism.py
    python scripts/scan_realism.py --in cad_exports/office.las --out cad_exports/office_scan.las
    python scripts/scan_realism.py --tilt-deg 2.5 --yaw-deg 9 --range-noise-mm 3
    python scripts/scan_realism.py --preview cad_exports/scan_preview.png
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import numpy as np


# ----------------------------------------------------------------- IO

def read_las(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Read XYZ (meters) and per-point unit normals from a LAS file."""
    import laspy

    las = laspy.read(str(path))
    xyz = np.column_stack(
        [np.asarray(las.x), np.asarray(las.y), np.asarray(las.z)]
    ).astype(np.float64)
    names = set(las.point_format.dimension_names)
    if {"nx", "ny", "nz"} <= names:
        nrm = np.column_stack(
            [np.asarray(las.nx), np.asarray(las.ny), np.asarray(las.nz)]
        ).astype(np.float64)
        lens = np.linalg.norm(nrm, axis=1, keepdims=True)
        lens[lens < 1e-9] = 1.0
        nrm /= lens
    else:
        # No normals: approximate from a coarse k-nearest PCA would be heavy;
        # fall back to "everything faces up" so the pipeline still runs.
        nrm = np.tile([0.0, 0.0, 1.0], (len(xyz), 1))
    return xyz, nrm


def write_las(
    path: Path,
    xyz: np.ndarray,
    intensity: np.ndarray,
    source_id: np.ndarray,
    scale: float = 0.001,
) -> None:
    """Write a raw-scan-style LAS 1.2 (point format 3): XYZ + intensity + source id."""
    import laspy

    header = laspy.LasHeader(point_format=3, version="1.2")
    header.scales = [scale] * 3
    header.offsets = [
        float(np.floor(xyz[:, 0].min())),
        float(np.floor(xyz[:, 1].min())),
        float(np.floor(xyz[:, 2].min())),
    ]
    las = laspy.LasData(header)
    las.x, las.y, las.z = xyz[:, 0], xyz[:, 1], xyz[:, 2]
    las.intensity = np.clip(intensity, 0, 65535).astype(np.uint16)
    las.point_source_id = np.clip(source_id, 0, 65535).astype(np.uint16)
    las.return_number = np.ones(len(xyz), dtype=np.uint8)
    las.number_of_returns = np.ones(len(xyz), dtype=np.uint8)
    las.write(str(path))


# ----------------------------------------------------------------- geometry

def rot_z(deg: float) -> np.ndarray:
    t = np.radians(deg)
    c, s = np.cos(t), np.sin(t)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])


def rot_axis(axis: np.ndarray, deg: float) -> np.ndarray:
    """Rodrigues rotation about a unit ``axis`` by ``deg`` degrees."""
    axis = axis / (np.linalg.norm(axis) + 1e-12)
    t = np.radians(deg)
    c, s = np.cos(t), np.sin(t)
    x, y, z = axis
    return np.array([
        [c + x * x * (1 - c), x * y * (1 - c) - z * s, x * z * (1 - c) + y * s],
        [y * x * (1 - c) + z * s, c + y * y * (1 - c), y * z * (1 - c) - x * s],
        [z * x * (1 - c) - y * s, z * y * (1 - c) + x * s, c + z * z * (1 - c)],
    ])


def scanner_grid(xyz: np.ndarray, spacing: float, height: float,
                 rng: np.random.Generator) -> np.ndarray:
    """Lay tripod positions on an interior grid at instrument height.

    Positions are jittered off the regular lattice so the coverage pattern
    doesn't look mechanical, and kept inset from the walls.
    """
    xmin, ymin = xyz[:, 0].min(), xyz[:, 1].min()
    xmax, ymax = xyz[:, 0].max(), xyz[:, 1].max()
    inset = 2.0
    nx = max(2, int(round((xmax - xmin - 2 * inset) / spacing)) + 1)
    ny = max(2, int(round((ymax - ymin - 2 * inset) / spacing)) + 1)
    xs = np.linspace(xmin + inset, xmax - inset, nx)
    ys = np.linspace(ymin + inset, ymax - inset, ny)
    pts = []
    for x in xs:
        for y in ys:
            jx = rng.uniform(-spacing * 0.18, spacing * 0.18)
            jy = rng.uniform(-spacing * 0.18, spacing * 0.18)
            jz = rng.uniform(-0.08, 0.08)
            pts.append([x + jx, y + jy, height + jz])
    return np.asarray(pts)


# ----------------------------------------------------------------- acquisition

def scan_from_setup(
    origin: np.ndarray,
    xyz: np.ndarray,
    nrm: np.ndarray,
    ang_res_rad: float,
    max_range: float,
    min_range: float,
    graze_cos_min: float,
):
    """Acquire the clean cloud from one tripod position.

    Returns the indices of points this setup measures (nearest front-facing
    surface per angular bin) plus their range, incidence cosine and beam
    direction. This is the occlusion + density-falloff core: one point per
    angular bin means coverage thins as 1/r^2 automatically.
    """
    d = xyz - origin
    r = np.linalg.norm(d, axis=1)
    in_range = (r > min_range) & (r < max_range)
    dirn = d / r[:, None]
    cos_inc = -np.einsum("ij,ij->i", nrm, dirn)  # 1 = head-on, →0 grazing
    front = cos_inc > graze_cos_min
    cand = np.nonzero(in_range & front)[0]
    if cand.size == 0:
        return cand, np.empty(0), np.empty(0), np.empty((0, 3))

    az = np.arctan2(dirn[cand, 1], dirn[cand, 0])           # [-pi, pi]
    el = np.arcsin(np.clip(dirn[cand, 2], -1.0, 1.0))       # [-pi/2, pi/2]
    n_az = int(np.ceil(2 * np.pi / ang_res_rad)) + 1
    abin = np.floor((az + np.pi) / ang_res_rad).astype(np.int64)
    ebin = np.floor((el + np.pi / 2) / ang_res_rad).astype(np.int64)
    binid = ebin * n_az + abin

    rr = r[cand]
    order = np.lexsort((rr, binid))            # sort by bin, then range ascending
    sb = binid[order]
    first = np.ones(sb.shape, dtype=bool)
    first[1:] = sb[1:] != sb[:-1]              # first row of each bin = nearest hit
    sel = cand[order[first]]
    return sel, r[sel], cos_inc[sel], dirn[sel]


def add_range_noise(pts, dirn, r, cos_inc, base_mm, per_m_mm, lateral_mm, rng):
    """Jitter along the beam (grows with range / grazing) + slight lateral spread."""
    cos_eff = np.clip(cos_inc, 0.15, 1.0)
    sigma = (base_mm + per_m_mm * r) / 1000.0 / cos_eff
    along = rng.normal(0.0, 1.0, size=len(pts)) * sigma
    out = pts + dirn * along[:, None]
    if lateral_mm > 0:
        # two arbitrary axes perpendicular to the beam
        ref = np.tile([0.0, 0.0, 1.0], (len(pts), 1))
        flip = np.abs(dirn[:, 2]) > 0.9
        ref[flip] = [1.0, 0.0, 0.0]
        t1 = np.cross(dirn, ref)
        t1 /= np.linalg.norm(t1, axis=1, keepdims=True) + 1e-12
        t2 = np.cross(dirn, t1)
        ls = lateral_mm / 1000.0
        out = out + t1 * rng.normal(0, ls, len(pts))[:, None] \
                  + t2 * rng.normal(0, ls, len(pts))[:, None]
    return out


def synth_intensity(r, cos_inc, rng):
    """Plausible 16-bit return intensity from incidence + range, with noise."""
    base = np.clip(cos_inc, 0.0, 1.0) / (1.0 + (r / 8.0) ** 2)
    base *= rng.uniform(0.85, 1.0)                      # surface albedo spread
    base *= np.exp(rng.normal(0.0, 0.12, size=len(r)))  # speckle
    base = base / (base.max() + 1e-9)
    return (np.clip(base, 0, 1) * 58000 + 1500).astype(np.float64)


# ----------------------------------------------------------------- artifacts

def punch_glass(xyz, nz, source_id, n_panels, rng):
    """Remove window/mirror-shaped panels from vertical surfaces.

    Returns a boolean keep-mask. Panels sit on vertical surfaces (small |nz|)
    inside a typical glazing height band and extend along the wall.
    """
    keep = np.ones(len(xyz), dtype=bool)
    vertical = np.abs(nz) < 0.30
    band = (xyz[:, 2] > 0.85) & (xyz[:, 2] < 2.25)
    seed_pool = np.nonzero(vertical & band)[0]
    if seed_pool.size == 0 or n_panels <= 0:
        return keep
    for _ in range(n_panels):
        s = xyz[rng.choice(seed_pool)]
        half_w = rng.uniform(0.8, 1.8)      # along-wall half width
        plane = rng.uniform(0.10, 0.20)     # thickness across the wall
        zlo = rng.uniform(0.85, 1.05)
        zhi = zlo + rng.uniform(0.9, 1.3)
        # Glass is on a vertical plane; remove points close to the seed in two
        # of the three axes (whichever spans the wall) within the height band.
        dx, dy, dz = (xyz[:, 0] - s[0]), (xyz[:, 1] - s[1]), xyz[:, 2]
        # decide wall orientation from local spread isn't available cheaply;
        # punch an axis-aligned vertical box around the seed in both lateral axes
        box = (np.abs(dx) < max(half_w, plane)) & (np.abs(dy) < max(half_w, plane)) \
            & (dz > zlo) & (dz < zhi) & vertical
        keep &= ~box
    return keep


def make_flying_pixels(xyz, dirn, frac, rng):
    """Mixed-pixel artifacts smeared along the beam (depth-edge fuzz)."""
    n = int(len(xyz) * frac)
    if n <= 0:
        return np.empty((0, 3)), np.empty(0, dtype=np.int64)
    idx = rng.choice(len(xyz), size=n, replace=False)
    push = rng.uniform(-0.45, 0.25, size=n)            # mostly pulled toward scanner
    ghosts = xyz[idx] + dirn[idx] * push[:, None]
    ghosts += rng.normal(0.0, 0.02, size=ghosts.shape)
    return ghosts, idx


def make_outliers(xyz, n, rng):
    """A few volumetric strays (dust / people / reflections) in the scan volume."""
    if n <= 0:
        return np.empty((0, 3))
    lo = xyz.min(axis=0) - 0.3
    hi = xyz.max(axis=0) + 0.3
    pts = rng.uniform(lo, hi, size=(n, 3))
    pts[:, 2] = rng.uniform(0.1, xyz[:, 2].max(), size=n)
    return pts


# ----------------------------------------------------------------- preview

def save_preview(clean_xyz, scan_xyz, scan_int, out: Path) -> None:
    """Top-down density comparison (clean | realistic scan) as a PNG via cv2."""
    try:
        import cv2
    except Exception:
        return

    def topdown(xyz, w=900, color_by=None):
        x, y = xyz[:, 0], xyz[:, 1]
        xmin, ymin, xmax, ymax = x.min(), y.min(), x.max(), y.max()
        mpp = max(xmax - xmin, ymax - ymin) / w
        W = int((xmax - xmin) / mpp) + 1
        H = int((ymax - ymin) / mpp) + 1
        col = np.clip(((x - xmin) / mpp), 0, W - 1).astype(int)
        row = np.clip(((ymax - y) / mpp), 0, H - 1).astype(int)
        dens = np.zeros((H, W), np.float64)
        np.add.at(dens, (row, col), 1.0)
        dens = np.log1p(dens)
        img = (255 - dens / (dens.max() or 1) * 235).astype(np.uint8)
        return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)

    a = topdown(clean_xyz)
    b = topdown(scan_xyz)
    h = max(a.shape[0], b.shape[0])

    def pad(img):
        out_img = np.full((h, img.shape[1], 3), 255, np.uint8)
        out_img[: img.shape[0]] = img
        return out_img

    a, b = pad(a), pad(b)
    gap = np.full((h, 12, 3), 200, np.uint8)
    combo = np.hstack([a, gap, b])
    cv2.putText(combo, "clean export", (12, 28), cv2.FONT_HERSHEY_SIMPLEX,
                0.8, (40, 40, 40), 2, cv2.LINE_AA)
    cv2.putText(combo, "realistic scan", (a.shape[1] + 24, 28),
                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (40, 40, 40), 2, cv2.LINE_AA)
    cv2.imwrite(str(out), combo)


# ----------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--in", dest="inp", default="cad_exports/office.las")
    ap.add_argument("--out", default="cad_exports/office_scan.las")
    ap.add_argument("--preview", default="cad_exports/scan_preview.png",
                    help="top-down clean-vs-scan PNG; '' to skip")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--setup-spacing", type=float, default=11.0,
                    help="meters between tripod positions")
    ap.add_argument("--scanner-height", type=float, default=1.55)
    ap.add_argument("--ang-res-deg", type=float, default=0.17,
                    help="angular sample spacing (beam pitch)")
    ap.add_argument("--max-range", type=float, default=40.0)
    ap.add_argument("--min-range", type=float, default=0.6)
    ap.add_argument("--graze-deg", type=float, default=82.0,
                    help="max incidence angle that still returns a point")
    ap.add_argument("--range-noise-mm", type=float, default=2.2,
                    help="base range sigma at the instrument")
    ap.add_argument("--range-noise-per-m", type=float, default=0.35,
                    help="extra range sigma per meter (mm)")
    ap.add_argument("--lateral-noise-mm", type=float, default=1.5)
    ap.add_argument("--reg-noise-mm", type=float, default=3.0,
                    help="per-setup registration offset sigma")
    ap.add_argument("--tilt-deg", type=float, default=1.8)
    ap.add_argument("--yaw-deg", type=float, default=7.0)
    ap.add_argument("--glass-panels", type=int, default=7)
    ap.add_argument("--flying-frac", type=float, default=0.004)
    ap.add_argument("--outlier-frac", type=float, default=0.0015)
    ap.add_argument("--target-points", type=int, default=420_000,
                    help="cap output via uniform subsample (0 = no cap)")
    args = ap.parse_args()

    rng = np.random.default_rng(args.seed)
    inp, out = Path(args.inp), Path(args.out)

    clean_xyz, nrm = read_las(inp)
    print(f"Input    : {inp}  ({len(clean_xyz):,} points)")

    origins = scanner_grid(clean_xyz, args.setup_spacing, args.scanner_height, rng)
    ang = np.radians(args.ang_res_deg)
    graze_cos_min = np.cos(np.radians(args.graze_deg))

    pieces_xyz, pieces_int, pieces_src, pieces_dir, pieces_nz = [], [], [], [], []
    for sid, origin in enumerate(origins, start=1):
        sel, r, cos_inc, dirn = scan_from_setup(
            origin, clean_xyz, nrm, ang, args.max_range, args.min_range, graze_cos_min)
        if sel.size == 0:
            continue
        # grazing-angle dropout (weaker returns get lost in the noise floor)
        pkeep = np.clip(cos_inc, 0, 1) ** 0.6
        m = rng.random(sel.size) < pkeep
        sel, r, cos_inc, dirn = sel[m], r[m], cos_inc[m], dirn[m]

        pts = add_range_noise(clean_xyz[sel], dirn, r, cos_inc,
                              args.range_noise_mm, args.range_noise_per_m,
                              args.lateral_noise_mm, rng)
        # per-setup registration error (small rigid translation)
        pts = pts + rng.normal(0.0, args.reg_noise_mm / 1000.0, size=3)

        pieces_xyz.append(pts)
        pieces_int.append(synth_intensity(r, cos_inc, rng))
        pieces_src.append(np.full(len(pts), sid, np.int64))
        pieces_dir.append(dirn)
        pieces_nz.append(nrm[sel, 2])
        print(f"  setup {sid:2d} @ ({origin[0]:5.1f},{origin[1]:5.1f}): "
              f"{len(pts):>7,} pts")

    xyz = np.vstack(pieces_xyz)
    inten = np.concatenate(pieces_int)
    src = np.concatenate(pieces_src)
    dirn = np.vstack(pieces_dir)
    nz = np.concatenate(pieces_nz)
    print(f"Acquired : {len(xyz):,} measurements across {len(origins)} setups")

    # glass / mirror dropout
    keep = punch_glass(xyz, nz, src, args.glass_panels, rng)
    n_glass = int((~keep).sum())
    xyz, inten, src, dirn = xyz[keep], inten[keep], src[keep], dirn[keep]

    # flying pixels (depth-edge mixed pixels)
    ghosts, gidx = make_flying_pixels(xyz, dirn, args.flying_frac, rng)
    if len(ghosts):
        xyz = np.vstack([xyz, ghosts])
        inten = np.concatenate([inten, inten[gidx] * rng.uniform(0.2, 0.6, len(gidx))])
        src = np.concatenate([src, src[gidx]])

    # volumetric outliers
    n_out = int(len(xyz) * args.outlier_frac)
    outl = make_outliers(xyz, n_out, rng)
    if len(outl):
        xyz = np.vstack([xyz, outl])
        inten = np.concatenate([inten, rng.uniform(500, 8000, len(outl))])
        src = np.concatenate([src, np.zeros(len(outl), np.int64)])

    # optional subsample to cap file size (preserves relative density)
    if args.target_points and len(xyz) > args.target_points:
        pick = rng.choice(len(xyz), size=args.target_points, replace=False)
        xyz, inten, src = xyz[pick], inten[pick], src[pick]

    # finally: make it NOT level and NOT square
    axis = np.array([np.cos(rng.uniform(0, 2 * np.pi)),
                     np.sin(rng.uniform(0, 2 * np.pi)), 0.0])
    R = rot_z(args.yaw_deg) @ rot_axis(axis, args.tilt_deg)
    centroid = xyz.mean(axis=0)
    xyz = (xyz - centroid) @ R.T + centroid

    write_las(out, xyz, inten, src)

    print(f"\nGlass    : {n_glass:,} pts removed in {args.glass_panels} panels")
    print(f"Tilt/yaw : {args.tilt_deg} deg tilt, {args.yaw_deg} deg yaw applied")
    print(f"Output   : {len(xyz):,} points")
    print(f"Bounds   : X {xyz[:,0].min():.2f}..{xyz[:,0].max():.2f}  "
          f"Y {xyz[:,1].min():.2f}..{xyz[:,1].max():.2f}  "
          f"Z {xyz[:,2].min():.2f}..{xyz[:,2].max():.2f}")
    print(f"Wrote    : {out.resolve()}  ({os.path.getsize(out)/1024:.0f} KB)")

    if args.preview:
        save_preview(clean_xyz, xyz, inten, Path(args.preview))
        print(f"Preview  : {Path(args.preview).resolve()}")


if __name__ == "__main__":
    main()
