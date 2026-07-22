"""Command-line entry point.

    # interactive: upload a scan from the browser
    python -m denoise_app.cli --serve

    # batch: denoise one file and write the results
    python -m denoise_app.cli cad_exports/office_scan.las -o denoise_app/out --serve

Reads a .las/.laz/.ply scan, removes the noise (statistical outlier removal),
writes the cleaned cloud plus an interactive 3D viewer, and can serve it in a browser.
With no input file, ``--serve`` (implied) launches an upload app instead.
"""
from __future__ import annotations

import argparse
import json
import sys
import webbrowser
from pathlib import Path

from .denoise import DenoiseParams, run
from .denoise.io import write_las
from .denoise.preview import write_preview
from .server import serve_upload


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="denoise",
        description="Remove noise from a point cloud and view what was stripped. "
                    "With no input file, launches a browser upload app.",
    )
    p.add_argument("input", type=Path, nargs="?", default=None,
                   help="path to a .las/.laz/.ply scan (omit to launch the upload app)")
    p.add_argument("-o", "--out", type=Path, default=Path("denoise_out"),
                   help="output directory (default: ./denoise_out)")
    p.add_argument("-k", "--neighbors", type=int, default=6,
                   help="neighbours per point for outlier removal "
                        "(pcdenoise NumNeighbors; default: 6)")
    p.add_argument("--std", type=float, default=1.5,
                   help="std-dev multiplier (pcdenoise Threshold); lower removes "
                        "more, higher removes less (default: 1.5)")
    p.add_argument("--radius", type=float, default=None,
                   help="optional radius (m) for a follow-up radius-outlier pass")
    p.add_argument("--min-neighbors", type=int, default=0,
                   help="min neighbours within --radius to survive the radius pass")
    p.add_argument("--no-floor", action="store_true",
                   help="don't detect and protect the floor (it may then be "
                        "stripped as noise where the ground is sparse)")
    p.add_argument("--floor-tol", type=float, default=0.08,
                   help="floor slab thickness in metres to protect (default: 0.08)")
    p.add_argument("--no-ceiling", action="store_true",
                   help="don't detect and protect the ceiling (it may then be "
                        "stripped as noise where the overhead scan is sparse)")
    p.add_argument("--ceiling-tol", type=float, default=0.08,
                   help="ceiling slab thickness in metres to protect (default: 0.08)")
    p.add_argument("--serve", action="store_true",
                   help="serve the output dir and open the viewer in a browser")
    p.add_argument("--port", type=int, default=0,
                   help="port for --serve (default: an OS-chosen free port)")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    # No input file → interactive browser upload app.
    if args.input is None:
        serve_upload(port=args.port)
        return 0

    if not args.input.exists():
        print(f"error: input not found: {args.input}", file=sys.stderr)
        return 1

    params = DenoiseParams(
        k=args.neighbors,
        std_ratio=args.std,
        radius=args.radius,
        min_neighbors=args.min_neighbors,
        protect_floor=not args.no_floor,
        floor_tol=args.floor_tol,
        protect_ceiling=not args.no_ceiling,
        ceiling_tol=args.ceiling_tol,
    )

    print(f"Reading {args.input} …")
    result = run(args.input.read_bytes(), params)
    protect_parts = []
    if result.n_floor:
        protect_parts.append(f"{result.n_floor:,} floor")
    if result.n_ceiling:
        protect_parts.append(f"{result.n_ceiling:,} ceiling")
    protect_note = f" · {' + '.join(protect_parts)} points protected" if protect_parts else ""
    print(
        f"  {result.n_raw:,} points → removed {result.n_removed:,} "
        f"({result.removed_pct:.1f}%) as noise · "
        f"{result.n_clean:,} kept (unmoved){protect_note}"
    )

    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    write_las(out / "clean_cloud.las", result.clean_xyz, result.clean_intensity)
    write_las(out / "removed_noise.las", result.removed_xyz)
    _write_manifest(result, out / "denoise.json")
    preview = write_preview(result, out / "preview.html")
    print(
        f"Wrote clean_cloud.las ({result.n_clean:,} pts), "
        f"removed_noise.las ({result.n_removed:,} pts), manifest, and viewer to {out}/"
    )

    if args.serve:
        _serve(out, preview.name, args.port)
    else:
        print(f"View it with:  python -m denoise_app.cli {args.input} -o {out} --serve")
    return 0


def _write_manifest(result, path: Path) -> Path:
    manifest = {
        "raw_points": result.n_raw,
        "clean_points": result.n_clean,
        "removed_noise": result.n_removed,
        "floor_protected": result.n_floor,
        "ceiling_protected": result.n_ceiling,
        "removed_pct": round(result.removed_pct, 2),
        "params": {
            "k": result.params.k,
            "std_ratio": result.params.std_ratio,
            "radius": result.params.radius,
            "min_neighbors": result.params.min_neighbors,
            "protect_floor": result.params.protect_floor,
            "floor_tol": result.params.floor_tol,
            "protect_ceiling": result.params.protect_ceiling,
            "ceiling_tol": result.params.ceiling_tol,
        },
    }
    path.write_text(json.dumps(manifest, indent=2) + "\n")
    return path


def _serve(directory: Path, page: str, port: int = 0) -> None:
    """Serve ``directory`` on ``port`` (0 = free) and open ``page`` (sidesteps file:// CORS)."""
    import functools
    import http.server
    import socketserver

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(directory))
    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(("127.0.0.1", port), handler) as httpd:
        port = httpd.server_address[1]
        url = f"http://127.0.0.1:{port}/{page}"
        print(f"Serving {directory}/ at {url}  (Ctrl+C to stop)", flush=True)
        try:
            webbrowser.open(url)
        except Exception:
            pass  # headless / no browser — the URL above is enough
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.")


if __name__ == "__main__":
    raise SystemExit(main())
