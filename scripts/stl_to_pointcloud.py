"""Sample a point cloud from an STL mesh — pure stdlib + numpy, no CAD libs.

Points are drawn uniformly over the mesh *surface*: each triangle is selected
with probability proportional to its area, then a point is placed at a uniformly
random barycentric position on it. Per-point normals are taken from the source
triangle. Output is a binary PLY (x, y, z, nx, ny, nz).

Usage:
    python scripts/stl_to_pointcloud.py cad_exports/office.stl
    python scripts/stl_to_pointcloud.py cad_exports/office.stl --points 300000
    python scripts/stl_to_pointcloud.py cad_exports/office.stl --density 80   # pts / m^2
    python scripts/stl_to_pointcloud.py cad_exports/office.stl --noise 0.01   # 1 cm scan noise
"""

from __future__ import annotations

import argparse
import struct
from pathlib import Path

import numpy as np


def read_binary_stl(path: Path) -> np.ndarray:
    """Return triangles as an (T, 3, 3) float array from a binary STL."""
    with path.open("rb") as f:
        f.read(80)
        (count,) = struct.unpack("<I", f.read(4))
        data = f.read(count * 50)
    tris = np.empty((count, 3, 3), dtype=np.float64)
    for i in range(count):
        base = i * 50
        # bytes 0..11 are the normal; vertices start at offset 12.
        vals = struct.unpack_from("<9f", data, base + 12)
        tris[i] = np.array(vals, dtype=np.float64).reshape(3, 3)
    return tris


def sample_surface(tris: np.ndarray, n_points: int, rng: np.random.Generator):
    """Area-weighted uniform surface sampling. Returns (points, normals)."""
    v0, v1, v2 = tris[:, 0], tris[:, 1], tris[:, 2]
    face_normals = np.cross(v1 - v0, v2 - v0)
    areas = 0.5 * np.linalg.norm(face_normals, axis=1)
    total_area = areas.sum()

    probs = areas / total_area
    idx = rng.choice(len(tris), size=n_points, p=probs)

    # Uniform barycentric sampling on each chosen triangle.
    r1 = rng.random(n_points)
    r2 = rng.random(n_points)
    sq = np.sqrt(r1)
    a = (1.0 - sq)[:, None]
    b = (sq * (1.0 - r2))[:, None]
    c = (sq * r2)[:, None]
    points = a * v0[idx] + b * v1[idx] + c * v2[idx]

    norms = face_normals[idx]
    lens = np.linalg.norm(norms, axis=1, keepdims=True)
    lens[lens < 1e-12] = 1.0
    normals = norms / lens
    return points, normals, total_area


def write_binary_ply(points: np.ndarray, normals: np.ndarray, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    n = len(points)
    header = (
        "ply\n"
        "format binary_little_endian 1.0\n"
        f"element vertex {n}\n"
        "property float x\nproperty float y\nproperty float z\n"
        "property float nx\nproperty float ny\nproperty float nz\n"
        "end_header\n"
    ).encode()
    buf = np.empty((n, 6), dtype="<f4")
    buf[:, 0:3] = points
    buf[:, 3:6] = normals
    with out.open("wb") as f:
        f.write(header)
        f.write(buf.tobytes())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("stl", help="input STL path")
    ap.add_argument("--out", help="output PLY path (default: <stl>_pointcloud.ply)")
    ap.add_argument("--points", type=int, default=200_000, help="total points to sample")
    ap.add_argument("--density", type=float, help="points per m^2 (overrides --points)")
    ap.add_argument("--noise", type=float, default=0.0,
                    help="Gaussian noise stdev along normal, m (e.g. 0.01 = 1 cm)")
    ap.add_argument("--seed", type=int, default=0, help="RNG seed for reproducibility")
    args = ap.parse_args()

    stl_path = Path(args.stl)
    out = Path(args.out) if args.out else stl_path.with_name(stl_path.stem + "_pointcloud.ply")
    rng = np.random.default_rng(args.seed)

    tris = read_binary_stl(stl_path)

    # First pass to get area if density-based count is requested.
    fn = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    area = 0.5 * np.linalg.norm(fn, axis=1).sum()
    n_points = int(round(args.density * area)) if args.density else args.points

    points, normals, total_area = sample_surface(tris, n_points, rng)

    if args.noise > 0:
        points = points + normals * rng.normal(0.0, args.noise, size=(n_points, 1))

    write_binary_ply(points, normals, out)

    import os
    print(f"Input    : {stl_path}  ({len(tris)} triangles, {total_area:.1f} m^2 surface)")
    print(f"Points   : {n_points:,}  ({n_points / total_area:.1f} pts/m^2)")
    if args.noise:
        print(f"Noise    : {args.noise} m Gaussian along normals")
    print(f"Wrote    : {out.resolve()}  ({os.path.getsize(out) / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
