"""Generate a 3D STL model from an AnchorPlan floor plan.

The floor plan specifies only plan (X/Y) geometry — wall centerlines and the
zone outline, in meters. A 3D model also needs wall HEIGHT and THICKNESS, which
the plan does not contain; these are supplied as parameters (sensible office
defaults below).

Each wall centerline is extruded into a rectangular box (thickness across,
height up). The zone polygon is extruded downward into a floor slab. Everything
is emitted as a single binary STL — no third-party CAD libraries required
(pure stdlib + numpy).

Usage:
    # Pull the project currently open in the running app (default):
    python scripts/floorplan_to_stl.py --out cad_exports/office.stl

    # Or read a saved overview JSON instead of the live API:
    python scripts/floorplan_to_stl.py --overview office_overview.json --out office.stl

    # Override the assumed dimensions:
    python scripts/floorplan_to_stl.py --wall-height 3.5 --wall-thickness 0.15
"""

from __future__ import annotations

import argparse
import json
import struct
import urllib.request
from pathlib import Path

import numpy as np

DEFAULT_API = "http://localhost:8000/api/overview"


def load_geometry(overview_path: str | None, api_url: str) -> dict:
    """Return the `geometry` block from a saved overview JSON or the live API."""
    if overview_path:
        data = json.loads(Path(overview_path).read_text())
    else:
        with urllib.request.urlopen(api_url, timeout=10) as resp:
            data = json.loads(resp.read())
    return data


def _tris_from_polygon(poly: np.ndarray, z_bot: float, z_top: float) -> list[np.ndarray]:
    """Triangulate a prism: a convex polygon extruded from z_bot to z_top.

    Returns a list of (3, 3) vertex arrays. Caps use fan triangulation (valid
    for the convex rectangles we feed it); side walls are two triangles per edge.
    """
    n = len(poly)
    tris: list[np.ndarray] = []
    top = [np.array([x, y, z_top]) for x, y in poly]
    bot = [np.array([x, y, z_bot]) for x, y in poly]

    # Top cap (normal +Z), bottom cap (normal -Z, reversed winding).
    for i in range(1, n - 1):
        tris.append(np.array([top[0], top[i], top[i + 1]]))
        tris.append(np.array([bot[0], bot[i + 1], bot[i]]))

    # Side walls: one quad per edge -> two triangles.
    for i in range(n):
        j = (i + 1) % n
        tris.append(np.array([bot[i], bot[j], top[j]]))
        tris.append(np.array([bot[i], top[j], top[i]]))
    return tris


def wall_box(x1: float, y1: float, x2: float, y2: float,
             thickness: float, height: float) -> list[np.ndarray]:
    """Extrude a wall centerline segment into a box (12 triangles)."""
    p1 = np.array([x1, y1])
    p2 = np.array([x2, y2])
    d = p2 - p1
    length = np.hypot(*d)
    if length < 1e-9:
        return []
    # Unit normal perpendicular to the wall, in plan.
    nx, ny = -d[1] / length, d[0] / length
    off = np.array([nx, ny]) * (thickness / 2.0)
    rect = np.array([p1 + off, p2 + off, p2 - off, p1 - off])  # CCW-ish quad
    return _tris_from_polygon(rect, 0.0, height)


def build_model(geom: dict, wall_thickness: float, wall_height: float,
                slab_thickness: float) -> list[np.ndarray]:
    tris: list[np.ndarray] = []

    for w in geom.get("walls", []):
        tris.extend(wall_box(w[0], w[1], w[2], w[3], wall_thickness, wall_height))

    # Floor slab from each zone polygon, extruded below z=0.
    for zone in geom.get("zones", []):
        poly = np.array(zone, dtype=float)
        if len(poly) >= 3:
            tris.extend(_tris_from_polygon(poly, -slab_thickness, 0.0))

    return tris


def write_binary_stl(tris: list[np.ndarray], out_path: Path, name: str = "anchorplan") -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("wb") as f:
        header = f"AnchorPlan STL: {name}".encode()[:80]
        f.write(header.ljust(80, b"\0"))
        f.write(struct.pack("<I", len(tris)))
        for t in tris:
            v0, v1, v2 = t
            n = np.cross(v1 - v0, v2 - v0)
            norm = np.linalg.norm(n)
            n = n / norm if norm > 1e-12 else np.zeros(3)
            f.write(struct.pack("<3f", *n))
            for v in (v0, v1, v2):
                f.write(struct.pack("<3f", *v))
            f.write(struct.pack("<H", 0))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--overview", help="path to a saved /api/overview JSON (default: live API)")
    ap.add_argument("--api", default=DEFAULT_API, help="overview endpoint URL")
    ap.add_argument("--out", default="cad_exports/office.stl", help="output STL path")
    ap.add_argument("--wall-height", type=float, default=3.0, help="wall height, m")
    ap.add_argument("--wall-thickness", type=float, default=0.2, help="wall thickness, m")
    ap.add_argument("--slab-thickness", type=float, default=0.15, help="floor slab thickness, m")
    args = ap.parse_args()

    data = load_geometry(args.overview, args.api)
    geom = data["geometry"]
    name = data.get("project", {}).get("name", "floor plan")

    tris = build_model(geom, args.wall_thickness, args.wall_height, args.slab_thickness)
    out = Path(args.out)
    write_binary_stl(tris, out, name=name)

    b = geom["bounds"]
    print(f"Project : {name}")
    print(f"Walls   : {len(geom.get('walls', []))}  |  zones: {len(geom.get('zones', []))}")
    print(f"Footprint: {b['maxx'] - b['minx']:.2f} m  x  {b['maxy'] - b['miny']:.2f} m")
    print(f"Assumed : wall height {args.wall_height} m, thickness {args.wall_thickness} m, "
          f"slab {args.slab_thickness} m")
    print(f"Triangles: {len(tris)}")
    print(f"Wrote   : {out.resolve()}")


if __name__ == "__main__":
    main()
