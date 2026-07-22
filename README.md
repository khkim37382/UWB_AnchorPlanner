# UWB AnchorPlanner

**A physics-grounded planner that decides where to mount UWB anchors so an indoor
positioning system actually hits its accuracy targets — before anyone climbs a ladder.**

You give it a floor plan (or a raw 3D scan) of a factory, warehouse, or office.
You mark the area you want to track and the things that block radio (walls, racking,
columns). You set an accuracy target. It runs a real UWB link-budget + positioning
model over a grid of the space and returns the **minimum-cost set of anchor mounting
positions** that meets the target — plus a coverage heatmap, weak-zone analysis, a
Monte-Carlo validation of the committed layout, and a customer-ready PDF/CSV deliverable.

The predictions use real Ultra-Wideband (UWB) physics for the Qorvo **DWM3000**
module: free-space path loss, antenna pattern, material-specific non-line-of-sight
(NLOS) loss, body shadowing, and the Cramér–Rao lower bound (CRLB) on
time-of-arrival ranging. The fast inner loop scores candidate layouts with the CRLB;
the final committed layout is re-checked with a 200-trial Monte-Carlo simulation
before the report is generated.

```
~300 backend tests · Python 3.12 · FastAPI + React/Vite frontends
Hardware model: Qorvo DWM3000 (datasheet Rev B)
```

---

## What's in this repo

This is a workspace of related tools that share one physics/optimizer core
(`anchorplan/`). Pick the one that matches your input data:

| App | You start from | UI | Use it when |
|---|---|---|---|
| **AnchorPlanner (web)** | a 2D blueprint (PNG/PDF) **or** a `.las` scan | React + FastAPI | The main tool. Plan anchors on a floor plan with full annotate → optimize → validate → export workflow. |
| **AnchorPlanner (Streamlit)** | same as above | Streamlit | The original app shell. Same engine, denser single-process UI, custom React/Konva blueprint editor. |
| **pointcloud_app** | a 3D `.las`/`.laz` scan | React + FastAPI (3D) | You have a point cloud and want true-3D line-of-sight (voxel ray-march) instead of vectorized 2D walls. |
| **denoise_app** | a raw `.las`/`.laz`/`.ply` scan | browser upload / CLI | Clean speckle and flying-pixel noise out of a scan before planning. Position-preserving. |
| **legacy_mvp** | a blueprint | Streamlit | The original proof-of-concept (geometric LOS + hand-rolled GDOP). Kept for reference only. |

All Python apps share **one virtual environment** and **one `requirements.txt`** at the
repo root. Each frontend has its own `npm` dependencies.

---

## Prerequisites

- **Python 3.12** (the project is developed and tested on 3.12)
- **Node.js 18+** and **npm** (for the React frontends)
- macOS or Linux (Windows should work but is untested)

---

## One-time setup

From the repository root:

```bash
# 1. Create and populate the shared Python environment
python3.12 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
```

> **Note:** always install with `.venv/bin/python -m pip …`, not `.venv/bin/pip …`.

Optional — only if you want the **AI/vision wall-detection** feature in the Annotate
step (an LLM-vision alternative to the built-in OpenCV detector):

```bash
cp .env.example .env
# then edit .env and add an OPENAI_API_KEY or XAI_API_KEY
```

Everything else — the optimizer, Monte-Carlo validation, OpenCV wall detection,
and all exports — works with no API keys.

---

## Running the main app (web)

The web app is a React frontend that talks to a FastAPI backend. You need **two
terminals**.

**Terminal 1 — backend (port 8000):**

```bash
# from the repo root
.venv/bin/uvicorn anchorplan.api.main:app --reload --port 8000
```

**Terminal 2 — frontend (port 5173):**

```bash
cd web
npm install        # first time only
npm run dev
```

Then open **http://localhost:5173**. The Vite dev server proxies all `/api/*`
requests to the backend on port 8000, so you only ever open the frontend URL.

To ship a production build of the frontend: `npm run build` (output in `web/dist/`).

### The workflow

The web UI is organized as a left icon rail. A typical session moves through it
top to bottom:

1. **Project** — Create a new project by uploading a blueprint (PNG/PDF/JPEG) or a
   `.las`/`.laz` point cloud, import an existing `.anchorproj`, or open a saved one.
2. **Annotate** — On the blueprint canvas: set the pixel→meter **scale** by drawing a
   line of known length, draw the **tracking zone**, and mark **walls / obstacles /
   columns / no-ceiling areas**. Walls can be auto-detected (OpenCV Hough, or optional
   AI vision) and then accepted/edited.
3. **Settings** — Set **accuracy targets** (default: p90 ≤ 0.5 m over 90% of the area,
   p99 ≤ 1.0 m over 99%), material/hardware thresholds, grid spacing, and mount options.
4. **Optimize** — Run the solver at a speed preset (Fast / Medium / Slow, which trades
   grid & candidate spacing for accuracy), with optional max-anchor and minimum-separation
   constraints and a local-search refine pass.
5. **Results** — Inspect the per-grid-point **coverage heatmap** (switch metrics),
   **weak-zone** clusters, anchor placements, the **Monte-Carlo** validation, and run
   **what-if** analysis (drop an anchor and see the impact).
6. **Export** — Download the `.anchorproj` archive, an anchor schedule CSV, a per-grid
   CSV, and the 9-section **PDF report**.

---

## Running the Streamlit app (alternative UI)

Same engine, single process, no separate backend. The blueprint editor is a custom
React/Konva component whose bundle is built from source (not committed), so build it
once before the first run:

```bash
cd anchorplan/editor/frontend && npm install && npm run build && cd ../../..
```

Then launch the app:

```bash
# from the repo root
.venv/bin/streamlit run anchorplan/app/main.py
```

Re-run the build step above whenever you change the editor's TypeScript.

---

## Running the 3D point-cloud planner (`pointcloud_app`)

Plans anchors directly in 3D on a scan: it builds a voxel occupancy grid from the
cloud and ray-marches true line-of-sight, rather than vectorizing 2D walls. It reuses
the same optimizer core fed a voxel-LOS physics table.

**Terminal 1 — backend (port 8001):**

```bash
# from the repo root
.venv/bin/uvicorn pointcloud_app.backend.main:app --reload --port 8001
```

**Terminal 2 — frontend (port 5174):**

```bash
cd pointcloud_app/frontend
npm install        # first time only
npm run dev
```

Open **http://localhost:5174**, upload a scan (e.g. `cad_exports/office.las`), and
click **Run optimization**. Coverage is scored on a horizontal plane at tag height
(floor + 1.2 m) by default.

---

## Running the point-cloud denoiser (`denoise_app`)

Removes flying-pixel/speckle noise from a scan using statistical outlier removal (the
same idea as MATLAB's `pcdenoise`). It is **position-preserving** — surviving points
keep their exact scanned coordinates; nothing is smoothed or reconstructed. Detected
floor and ceiling planes are protected from removal by default.

**Interactive browser app** (drop a file, tune the parameters, preview in 3D):

```bash
# from the repo root
.venv/bin/python -m denoise_app.cli --serve --port 8010
```

Then open **http://localhost:8010**, drag in a `.las`/`.laz`/`.ply` file, adjust
neighbours (`-k`) and threshold (`--std`), and download the cleaned cloud.

**Batch mode** (write results to disk):

```bash
.venv/bin/python -m denoise_app.cli cad_exports/office_scan.las -o denoise_app/out
```

Outputs written to the `-o` directory:

- `clean_cloud.las` — the denoised survivors
- `removed_noise.las` — just the dropped points, for inspection
- `denoise.json` — manifest (counts, removed %, and the parameters used)
- `preview.html` — a self-contained interactive 3D viewer

Key options: `-k/--neighbors` (default 6), `--std` (default 1.5), `--radius` +
`--min-neighbors` (optional radius-outlier pass), `--no-floor` / `--no-ceiling` to
disable plane protection.

---

## How it works (the engine)

The `anchorplan/` package is the shared core behind every app:

- **`schema/`** — Pydantic v2 models: `SiteModel`, `HardwareProfile`, `MaterialProfile`,
  `CostModel`. Everything is validated and versioned; a project serializes to a portable
  `.anchorproj` zip.
- **`physics/`** — the 2.5D link model. Distances are 3D; walls are 2D segments treated
  as floor-to-ceiling. Computes the CRLB ranging standard deviation from the SNR and
  bandwidth, adds material-specific NLOS bias, body shadowing, and calibration residual.
- **`optimize/`** — the solver. A pure `evaluate_layout(selected) → EvaluationResult`
  scoring function is the seam used by greedy construction, local-search refinement, and
  n-1 redundancy verify/patch. The objective is lexicographic: **minimize anchor count
  first**, then installation cost.
- **`validate/`** — 200-trial Monte-Carlo simulation of the committed layout plus
  weak-zone clustering, used as the final ground-truth check before export.
- **`feasibility/`** — a pre-flight pass that flags blockers/warnings (no tracking zone,
  candidate density too low, …) with severity tags.
- **`cv/`** — OpenCV Hough-based wall detection with segment merging and confidence
  scoring; also the LAS point-cloud ingest.
- **`reports/`** — matplotlib figures + ReportLab → the 9-section PDF deliverable.
- **`api/`** — the FastAPI service the web frontend calls.
- **`app/`** and **`editor/`** — the Streamlit shell and its React/Konva editor component.

Why CRLB in the loop but Monte-Carlo at the end? The CRLB score is cheap enough
(microseconds) to evaluate thousands of candidate layouts during optimization; the
Monte-Carlo pass is expensive but faithful, so it runs once on the final layout to
confirm the prediction holds.

---

## Tests

```bash
# core engine (~300 tests: schema, physics, optimizer, Monte-Carlo, CV, PDF, vision)
.venv/bin/python -m pytest anchorplan/tests -q

# sub-app tests
.venv/bin/python -m pytest pointcloud_app/backend/tests -q
.venv/bin/python -m pytest denoise_app/tests -q
```

---

## Repository layout

```
anchorplan/            Shared core (physics, optimizer, schema, CV, reports)
  api/                 FastAPI backend for the web app          (port 8000)
  app/  editor/        Streamlit app + React/Konva editor component
  optimize/ physics/   The solver and the UWB link model
  schema/ validate/    Models + Monte-Carlo validation
  cv/ feasibility/     Wall detection + pre-flight checks
  reports/ persistence/ PDF/CSV export + .anchorproj format
  tests/               ~300 pytest cases
web/                   React + Vite frontend for the web app    (port 5173)
pointcloud_app/        3D voxel-LOS planner (backend + frontend) (ports 8001 / 5174)
denoise_app/           Point-cloud denoiser (CLI + browser app)  (port 8010)
legacy_mvp/            Original proof-of-concept (reference only)
scripts/               Data utilities (floorplan→STL, STL→cloud, LAS conversion, …)
samples/               Demo walkthrough, sample project + report
cad_exports/           Sample blueprints and point-cloud scans (office.las, …)
requirements.txt       Shared Python dependencies
CLAUDE.md              Frontend/UI conventions for this project
HANDOFF.md             Full design rationale and continuation guide
CONTEXT_SNAPSHOT.md    Current build-state summary
```

---

## Sample data

The `cad_exports/` directory contains a synthetic office scan used as ground truth
throughout development:

- `office.las` — clean synthetic point cloud (good input for `pointcloud_app`)
- `office_scan.las` / `office_scan_noisy.las` — realistic scan + a noised version
  (good inputs for `denoise_app`)
- `office.stl`, `office_pointcloud.ply`, `*_preview.png` — supporting mesh/preview files

`samples/` contains a scripted end-to-end walkthrough plus a pre-generated
`sample_project.anchorproj` and `sample_report.pdf`.

---

## Design decisions & scope

This is an internal engineering tool: the UI is intentionally dense and assumes RF
familiarity. v1 targets the DWM3000 only, though `HardwareProfile` is a first-class
object so more modules can be added later. Deferred items (multi-floor 3D, DWG/DXF
import, cable/PoE routing, MILP/simulated-annealing optimizers, multi-hardware
libraries, and more) and the full list of locked design decisions are documented in
[`HANDOFF.md`](HANDOFF.md). For a quick current-state summary, see
[`CONTEXT_SNAPSHOT.md`](CONTEXT_SNAPSHOT.md).
