# denoise_app — clean a point cloud, see what was removed

Takes a raw scan (a cloud of dots), removes the noise, and gives you back a
cleaner point cloud — nothing more. No walls, floors, or meshes are
reconstructed; the point cloud is the input and a cleaner point cloud is the
output. An interactive 3D viewer lets you overlay the original scan so you can
see exactly which points were stripped.

The cleanup is **position-preserving**: every point that survives keeps its
exact scanned coordinates. Noise is *removed*, never *smoothed* — no point is
averaged, projected, or nudged onto an idealised surface. That is what makes the
result a faithful input for UWB / RF propagation prediction, which depends on
where surfaces actually are.

## How it works

1. **Read** — decode `.las`/`.laz` (via laspy) or `.ply` (ascii or binary,
   decoded with a small built-in numpy reader — no extra dependency) into XYZ
   (plus intensity, if the scan has it). The format is detected from the file's
   contents, not its name. Coordinates are left in the frame they were scanned
   in — no leveling, squaring, or recentring.
2. **Denoise** — statistical outlier removal: for each point, compare its mean
   distance to its `k` nearest neighbours against the cloud-wide average; points
   in unusually sparse neighbourhoods (flying pixels, speckle, sparse volumetric
   noise) are dropped. This is the same algorithm as MATLAB's `pcdenoise`
   (`NumNeighbors` → `-k`, `Threshold` → `--std`), so no MATLAB / Computer
   Vision Toolbox is required. An optional radius pass (`--radius` +
   `--min-neighbors`) can additionally drop small floating clusters.
   - **Floor & ceiling protection (on by default).** Outlier removal judges
     every point against the cloud's *global* density, so a large floor or
     ceiling scanned at a grazing angle — real, but comparatively sparse — can
     be flagged as noise and partly vanish. So the floor plane (the dominant
     horizontal layer low in the cloud) and the ceiling plane (the dominant one
     high in the cloud) are detected first, each fitted to a possibly-tilted
     plane, and exempted from removal. Turn them off with `--no-floor` /
     `--no-ceiling`; set the protected slab thickness with `--floor-tol` /
     `--ceiling-tol` (default 0.08 m each).
3. **Write** — `clean_cloud.las` (the denoised cloud), `removed_noise.las` (just
   the dropped points, for inspection), a small `denoise.json` manifest, and an
   interactive `preview.html`. Output is always LAS regardless of the input
   format — the survivors keep their exact scanned coordinates.

## Usage

### Upload a scan from the browser (no file path needed)

```bash
# from the repo root, using the project venv
.venv/bin/python -m denoise_app.cli --serve --port 8010
# (or the direct entry) python -m denoise_app.server --port 8010
```

Opens an upload app: drop or browse a `.las` / `.laz` / `.ply` file, adjust the
neighbours / threshold and the **Protect the floor** / **Protect the ceiling**
toggles if you like, and the cleaned cloud appears in the 3D viewer. Buttons let you download the cleaned
cloud and the removed noise. The server denoises in Python (the same engine as
the CLI) and is bound to `127.0.0.1` only — it accepts uploads, so it is not
exposed to the network.

### Batch: denoise a file on disk

```bash
.venv/bin/python -m denoise_app.cli cad_exports/office_scan.las -o denoise_app/out

# ...and serve the resulting static viewer
.venv/bin/python -m denoise_app.cli cad_exports/office_scan.las -o denoise_app/out --serve --port 8010
```

Options: `-k` / `--neighbors` (neighbours per point, default 6), `--std`
(std-dev multiplier; lower removes more, default 1.5) — these map 1:1 to
`pcdenoise`'s `NumNeighbors` / `Threshold`; `--radius` and `--min-neighbors`
(optional radius-outlier pass); `--no-floor` / `--floor-tol` and `--no-ceiling`
/ `--ceiling-tol` (floor & ceiling protection, on by default at 0.08 m);
`--serve`, `--port`.

More aggressive: `--std 1.0` (≈ pcdenoise defaults at `-k 4`). Gentler:
`--std 2.0`.

## The viewer

Both the upload app and the static `preview.html` use the same viewer (defined
once in `denoise/viewer.py`). Three.js loads from a CDN, so it needs a network
connection — `--serve` / the upload server avoid file:// CORS issues:

- **View switch** — *Denoised* shows the clean cloud (a height-shaded ramp);
  *Overlay* puts the original scan back with the removed points highlighted in
  red on top of it — so you can see precisely what was stripped; *Removed* shows
  only the noise that was dropped; *Floor* highlights the detected ground (in
  blue) and *Ceiling* highlights the detected overhead plane (in amber) that
  were protected from removal, so you can confirm they caught the real surfaces.
- **Dot size** slider, drag to orbit, scroll to zoom **toward the cursor**.
- Live counts: original, kept, removed, the removed percentage, and how many
  floor and ceiling points were protected.
- In the upload app: **Download clean cloud** / **Download removed noise**
  buttons, and **Denoise another scan** to go back to the drop zone.

## Library API

```python
from denoise_app import run, DenoiseParams

result = run(open("cad_exports/office_scan.las", "rb").read(),
             DenoiseParams(k=6, std_ratio=1.5, protect_floor=True, protect_ceiling=True))
result.clean_xyz     # (C, 3) — survivors, exact scanned coordinates
result.removed_xyz   # (R, 3) — the noise that was dropped
result.floor_xyz     # (F, 3) — the detected floor that was protected (⊆ clean)
result.ceiling_xyz   # (E, 3) — the detected ceiling that was protected (⊆ clean)
result.removed_pct   # percentage removed
```

## Tests

```bash
.venv/bin/python -m pytest denoise_app/tests -q
```

The suite covers the position-preserving guarantee (survivors are unmoved), the
LAS round-trip, the end-to-end run, and that the viewer renders to valid,
self-contained HTML.
