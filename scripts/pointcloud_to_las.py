"""Convert a binary PLY point cloud to ASPRS LAS (LiDAR format) via laspy.

XYZ goes into standard LAS fields (readable by CloudCompare, QGIS, PDAL,
lastools). If the PLY carries per-point normals, they are preserved as LAS
extra dimensions (nx, ny, nz) so nothing is lost.

Usage:
    python scripts/pointcloud_to_las.py cad_exports/office_pointcloud.ply
    python scripts/pointcloud_to_las.py cad_exports/office_pointcloud.ply --out office.las
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np


def read_binary_ply(path: Path):
    """Parse a little-endian binary PLY with float properties.

    Returns (columns_dict, n) where columns_dict maps property name -> 1-D array.
    """
    with path.open("rb") as f:
        header = b""
        while b"end_header\n" not in header:
            line = f.readline()
            if not line:
                raise ValueError("not a valid PLY header")
            header += line
        lines = header.decode().splitlines()

        if "format binary_little_endian 1.0" not in lines:
            raise ValueError("only binary_little_endian PLY is supported")

        n = 0
        props: list[str] = []
        for ln in lines:
            if ln.startswith("element vertex"):
                n = int(ln.split()[-1])
            elif ln.startswith("property"):
                parts = ln.split()
                if parts[1] != "float":
                    raise ValueError(f"unsupported property type: {ln!r}")
                props.append(parts[-1])

        data = np.frombuffer(f.read(n * len(props) * 4), dtype="<f4").reshape(n, len(props))

    return {name: data[:, i].astype(np.float64) for i, name in enumerate(props)}, n


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("ply", help="input binary PLY path")
    ap.add_argument("--out", help="output LAS path (default: <ply>.las)")
    ap.add_argument("--scale", type=float, default=0.001,
                    help="coordinate quantization, m (default 1 mm)")
    args = ap.parse_args()

    import laspy  # imported here so the install check can run first

    ply_path = Path(args.ply)
    out = Path(args.out) if args.out else ply_path.with_suffix(".las")

    cols, n = read_binary_ply(ply_path)
    x, y, z = cols["x"], cols["y"], cols["z"]
    has_normals = all(k in cols for k in ("nx", "ny", "nz"))

    # Point format 3 in LAS 1.2: a widely-compatible baseline (XYZ + RGB/GPS slots).
    header = laspy.LasHeader(point_format=3, version="1.2")
    header.scales = [args.scale] * 3
    header.offsets = [np.floor(x.min()), np.floor(y.min()), np.floor(z.min())]
    if has_normals:
        for axis in ("nx", "ny", "nz"):
            header.add_extra_dim(laspy.ExtraBytesParams(name=axis, type=np.float32))

    las = laspy.LasData(header)
    las.x, las.y, las.z = x, y, z
    if has_normals:
        las.nx, las.ny, las.nz = cols["nx"], cols["ny"], cols["nz"]
    las.write(out)

    import os
    print(f"Input    : {ply_path}  ({n:,} points)")
    print(f"Format   : LAS 1.2, point format 3, scale {args.scale} m")
    print(f"Normals  : {'preserved as extra dims nx/ny/nz' if has_normals else 'none in source'}")
    print(f"Bounds   : X {x.min():.2f}..{x.max():.2f}  Y {y.min():.2f}..{y.max():.2f}  Z {z.min():.2f}..{z.max():.2f}")
    print(f"Wrote    : {out.resolve()}  ({os.path.getsize(out) / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
