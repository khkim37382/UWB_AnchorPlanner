# AnchorPlan — Handoff & Continuation Guide

**Purpose**: this document is the single source of truth for picking up the
AnchorPlan build in a future Claude session at full speed. It captures
locked design decisions, completed phases, what's next, and the gotchas
that have already been resolved.

---

## Quick start

```bash
cd /Users/kyuhyunkim/anchorplan_mvp
.venv/bin/python -m pytest anchorplan/tests -q     # 168 tests in ~22 s
.venv/bin/python -m anchorplan.smoke               # round-trip schema smoke
```

Simulator dependency: `/Users/kyuhyunkim/simulator` (added to sys.path by
`anchorplan/physics/_sim_bridge.py`). Override via `ANCHORPLAN_SIMULATOR_PATH`.

Python: 3.12 (in `.venv/`). Key deps: pydantic 2.x, shapely 2.x, scipy,
PyYAML, pytest, reportlab.

---

## Status

| Phase | Status | Key modules |
|-------|--------|-------------|
| 0 — Repo restructure | ✅ | `anchorplan/{schema,physics,optimize,validate,feasibility,persistence,libraries,tests}/` |
| 1 — Schema + persistence | ✅ | `schema/{site,hardware,material,cost}.py`, `persistence/project_file.py` |
| 2 — Physics layer (2.5D) | ✅ | `physics/{_sim_bridge,link,sigma,crlb}.py` |
| 3 — Candidates / grid / table | ✅ | `optimize/{candidates,grid,physics_table}.py` |
| 4 — `evaluate_layout()` | ✅ | `optimize/evaluation.py` |
| 5 — Greedy + local-search | ✅ | `optimize/{greedy,refine,solver}.py` |
| 6 — Monte Carlo + weak zones | ✅ | `validate/{monte_carlo,weak_zones}.py` |
| 7 — n-1 redundancy | ✅ | `optimize/redundancy.py` |
| 8 — Feasibility pre-flight | ✅ | `feasibility/preflight.py` |
| 9.1 — Editor scaffolding | ✅ | `editor/{component,demo,__init__}.py`, `editor/frontend/{package.json,vite.config.ts,tsconfig.json,index.html,src/{main,App,types}.tsx,dist/}` |
| 9.2 — Scale tool + image background | ✅ | + `editor/frontend/src/{store.ts,components/{Toolbar,ScaleOverlay,ScaleInput}.tsx,tools/ScaleTool.ts}` |
| 9.3 — Geometry tools | ✅ | + `editor/frontend/src/{tools/{WallTool,PolygonTool,PointTool}.ts,components/{GeometryLayer,InProgressOverlay}.tsx}` |
| 9.4 — Property panel + edit/delete | ✅ | + `editor/frontend/src/components/{PropertyPanel,fields}.tsx`, store extended with selection + updateObject + deleteObject |
| 9.5 — Transform + undo/redo + rack endcaps | ✅ | store: history + moveObject + moveVertex + rack-endcap actions; GeometryLayer: draggable + VertexHandles |
| 9.6 — Lock / force / ban controls | ✅ | + `editor/frontend/src/components/ContextMenu.tsx`, store flag actions, FlagOverlay in GeometryLayer, FlagToggles in PropertyPanel |
| 10 — CV wall detection | ✅ | `anchorplan/cv/{__init__,wall_detect}.py` + `tests/test_wall_detect.py` + demo review section |
| 11 — Streamlit app shell | ✅ | `anchorplan/app/{main,state}.py` + `anchorplan/app/tabs/{project,annotate,settings,optimize,results,export}.py` |
| 12 — Interactive heatmap + sensitivity | ✅ | `anchorplan/app/heatmap.py` (Plotly) + remove-one / ban-and-reoptimize in `tabs/results.py` |
| 13 — Scenario comparison | (deferred to v1.5) | schema ready; UI deferred per locked design |
| 14 — PDF report | ✅ | `anchorplan/reports/{pdf,figures,styles}.py` + `tests/test_pdf.py` + Generate-PDF button in Export tab |
| 15 — Polish + E2E on sample blueprint | ✅ | `samples/walkthrough.py` + `samples/sample_walkthrough.md` + project `README.md` |

**v1 is complete.** All 15 phases done; Phase 13 deferred per locked design. See "Open questions for v1.5+" below for future work.

**245 tests passing, ~15,300 LOC Python + ~3,960 LOC TypeScript, ~22 s test runtime.** **v1 is complete**; post-v1 additions: brand redesign, PDF upload, auto-crop, AI hybrid detection + Annotate UX overhaul.

---

## Locked design decisions (do not relitigate without explicit user input)

These were each settled across rounds of clarifying questions before any
code was written. They're authoritative.

### Product framing
- **User**: internal team only; dense UI OK; RF knowledge assumed
- **Objective**: minimize anchor count (lexicographic), then install cost
- **Fidelity**: honest cm-level prediction — CRLB inner loop + Monte Carlo
  validation pass on the committed layout
- **Geometry**: 2.5D (anchor + tag heights in 3D, walls floor-to-ceiling 2D)
- **Tag scenario**: worker-worn only for v1; body shadow opt-in
- **Hardware**: DWM3000 only in v1; HardwareProfile is a first-class object
  passed everywhere — no module-level constants in optimizer code

### Accuracy constraints (per grid point, AND'd)
- Visibility (mode-aware: `mixed` default with `required_detectable=4`,
  `required_los=3`)
- CRLB solvable (≥3 detectable anchors)
- GDOP ≤ `gdop_threshold` (default 4.0)
- Angular spread ≥ `angular_spread_min_deg` (default 30°)
- ∀ accuracy_target T: `error_at_percentile(T.percentile, bias) ≤ T.threshold_m`

### Site-level constraints
- Outage: `detectable_count < 3` is outage; `outage_pct ≤ max_outage_area_pct`
  (default 2%)
- Per-target: `area_pct_passing ≥ T.required_area_pct`
- Default targets: `[(p90, 0.50m, 90%), (p99, 1.00m, 99%)]`

### Cost model
- First-class `CostModel` (versioned, currency-tagged, default USD)
- Three components: `hardware_unit_cost` (per profile), `mount_labor_cost_by_type`,
  `manual_preference_bonus`
- `CostModel.cost_of(mount_type, hw_id, preferred) = hw + labor − bonus`
- No cable/PoE routing, no labor-rate input, no geometry penalty in v1
- No live currency conversion; just metadata

### Redundancy
- `redundancy_mode = "none" | "n_minus_1"`, default `"none"`
- Two-pass: normal greedy+LS, then verify every `selected - {a}` subset,
  patch by adding the candidate that repairs the most failing subsets
- Does NOT multiply inner-loop cost

### Manual control
- Candidate-level flags via `Constraints`: `forced_candidate_ids`,
  `banned_candidate_ids`, `locked_anchor_ids`
- `forced ∩ banned = ∅` enforced by Pydantic validator
- Greedy defensively filters unknown forced IDs (preflight warns separately)

### Materials
- 6 shipped: drywall, wood, glass, concrete, metal, default. Values seeded
  from `simulator/environment.py`
- Global `default_material_id` + per-object `material_id` override
- Per-wall annotation supported by schema (`Wall.material_id`) but UI deferred
- `blocks_los` on Wall/Obstacle is `bool | None = None` → None inherits the
  material's flag; explicit True/False overrides (handles cases like armored
  doors behind drywall or glass curtains in concrete frames)

### Mounting (candidate sources)
- Wall (spaced at `wall_candidate_spacing_m`, default 5 m, endpoint added
  only when remainder > spacing/2)
- Column (only if `mountable=True`)
- Ceiling (grid inside `ceiling_zone.polygon` at `zone.grid_spacing_m`)
- Rack (one candidate per `mountable_endcap`)
- Manual (preserves all metadata including `preferred`)
- All filtered by `no_mount_zones` (`covers` semantics — boundary excluded)

### Scenarios
- `SiteModel.scenarios: list[Scenario]`, capped at `max_saved_scenarios_per_project`
  (default 10)
- Each scenario carries `selected_anchors`, `evaluation`, `weak_zones`,
  `monte_carlo_results_filename`
- UI for scenario diff/comparison is **deferred to v1.5** — save/load schema
  is ready

### Persistence (`.anchorproj`)
- Zip: `project.json` + `blueprint.<png|jpg|jpeg|pdf>` + `artifacts/<files>`
- `schema_version: 1` at the top of `project.json`; loader rejects unknown
  versions
- `save_project()` canonicalizes `blueprint.<ext>` filename to avoid the
  model and the zip getting out of sync

### Tech stack (planned)
- Streamlit shell + custom React/Konva annotation editor (custom component)
- Editor outputs `SiteModel` JSON; Python optimizer consumes only that JSON
- PDF via matplotlib + ReportLab (Phase 14)

---

## Architecture seam

The single entry point is:

```python
from anchorplan.optimize import optimize

result = optimize(site, hardware, materials,
                   cost_model=None,       # defaults to site.cost_model
                   max_anchors=None,      # hard safety cap
                   refine=True,           # local-search after greedy
                   halt_on_blockers=True) # pre-flight gate
```

`OptimizationResult` carries:
- `selected_candidates`, `selected_candidate_ids` (canonical layout)
- `evaluation: EvaluationResult | None` (None iff halted by pre-flight)
- `feasibility: FeasibilityReport` (always present)
- `greedy / refinement / redundancy` — per-stage detail (each `| None`)
- Stage timings (`physics_table_build_s`, `greedy_s`, `refinement_s`, `redundancy_s`)
- `halted_by_preflight: bool`, `notes: list[str]`

The **scoring seam** that all future optimizers (MILP, SA, …) must use:

```python
from anchorplan.optimize import evaluate_layout
result: EvaluationResult = evaluate_layout(
    selected_candidate_ids, table, site, cost_model=None
)
```

`evaluate_layout` is pure and reads only from `PhysicsTable` + `Settings`.
The optimizer never touches `compute_link_state` directly.

For MC validation post-optimization:

```python
from anchorplan.validate import monte_carlo_validate, cluster_weak_zones
mc = monte_carlo_validate(table, selected_ids, site, n_trials=200, rng=...)
zones = cluster_weak_zones(
    eval_result.per_point,
    grid_spacing_m=site.settings.grid_spacing_m,
    mc_worst_errors={p.point_id: p.worst_error_m for p in mc.per_point},
)
```

---

## Per-phase quick reference

### Phase 1 — Schemas (`anchorplan/schema/`)

`site.py` (513 lines) — every Pydantic v2 model with `model_config = ConfigDict(extra="forbid")` and a `_cross_checks` model_validator on SiteModel (unique IDs across collections, scenarios ≤ cap, active_scenario_id resolves, parent_scenario_id resolves).

`hardware.py` — `HardwareProfile` loaded from `libraries/hardware/dwm3000.yaml`.

`material.py` — `MaterialProfile` + `MaterialLibrary` loaded from `libraries/materials.yaml`. Values seeded from `simulator/environment.py` (DRYWALL 5dB/0.30, CONCRETE 20dB/0.50, METAL 40dB/0.95, etc).

`cost.py` — versioned `CostModel` with `currency` (ISO 4217 3-letter validator) + `cost_of(mount_type, hardware_profile_id, preferred)`.

`persistence/project_file.py` — `save_project / load_project` + `ProjectFileError`. Tests cover JSON malformations, missing blueprint, unknown schema_version, unsupported extensions.

### Phase 2 — Physics (`anchorplan/physics/`)

`_sim_bridge.py` — injects simulator path; aliases `"omnidirectional"` and `"omni"` → `"isotropic"` in antenna registry.

`link.py` — `LinkState` dataclass + `compute_link_state(...)`. `traverse_path()` walks walls (segment crossings) and obstacles (polygon traversals — one event each via boundary edges OR endpoint-inside test). 2.5D distance, 2D LOS.

`sigma.py` — `RangeNoise` + `sigma_range()`. CRLB ToA formula: `σ_toa = 0.5 / (BW · √SNR_lin)`, calibrated to ~3 cm at 20 dB SNR / 500 MHz (matches `simulator/measurement.py:snr_to_sigma_toa`). Combines thermal + calibration_residual + range_sigma_floor in quadrature. NLOS bias is aggregated mean + variance across crossed materials.

`crlb.py` — `position_crlb_2d()` weighted Fisher info → covariance. `error_at_percentile()` uses Rayleigh approximation: `σ_r · √(-2·ln(1-p/100)) + bias`. `_angular_spread_deg()` = `360 − largest_gap`.

**Verified against simulator**: FSPL bit-exact; LOS SNR within 0.05 dB; NLOS scenario matches `excess_db` + `snr_db` + materials_crossed; body-shadow zero/max bounds match; CRLB Monte Carlo within [0.3×, 3×] of empirical p90 at >95% of grid points.

### Phase 3 — Candidates / grid / table (`anchorplan/optimize/`)

`candidates.py` — `Candidate(id, source_type, source_id, x, y, z, mount_type, antenna_orientation, hardware_profile_id, preferred)`. Generators: wall (with endpoint heuristic), column (`mountable=True`), ceiling (grid in zone polygon, center-of-cell sampling), rack (endcaps), manual. All filtered by `no_mount_zones.covers(point)`.

`grid.py` — `GridPoint(id, x, y, z=tag.height_m, tracking_zone_id)`. `sample_grid_points()` is strict-interior to zone but `covers`-exclude (boundary-inclusive) for obstacles.

`physics_table.py` — `PhysicsTable` holds dense `(C, P)` numpy arrays: `detectable`, `los_clear`, `sigma_m`, `bias_mean_m`, `bias_sigma_m`, `snr_db` + id→row/col indices. Built once per optimize() call; consumed read-only thereafter.

### Phase 4 — `evaluate_layout()` (`anchorplan/optimize/evaluation.py`)

The optimizer's seam. Pure function. Per-point pass = AND of visibility (mode-aware), CRLB-solvable, GDOP, angular_spread, and every accuracy target. Outage = `detectable_count < 3`, gates the site via `max_outage_area_pct`. Site passes iff outage OK AND every target hits its area_pct.

Per-point `failure_reasons` are root-cause: `outage`, `visibility`, `crlb_unsolvable`, `gdop`, `angular_spread`, `target_p90`, etc.

### Phase 5 — Optimizer (`anchorplan/optimize/`)

`greedy.py` — `_site_quality_score = 1e6·passes + 10·n_pass + sum(detectable) − 0.01·cost`. Monotone in adding anchors. Termination reasons: `site_pass`, `no_improvement`, `max_anchors`, `empty_candidates`. Defensively filters unknown forced IDs.

`refine.py` — only runs on passing layouts. Remove pass (loop-until-no-drop) then swap pass (only with strictly cheaper unselected). Skips forced + locked.

`solver.py` — orchestrator. `OptimizationResult` carries every per-stage detail.

### Phase 6 — Validation (`anchorplan/validate/`)

`monte_carlo.py` — vectorized over trials (rolls T×N noise samples per grid point in one call). Uses `solve_multilateration_2d_huber` from simulator. Per-point: mean / p90 / p99 / worst / n_solved / n_outage_trials. Dense `(P,)` arrays for heatmap.

`weak_zones.py` — shapely buffer-union with `0.55 · grid_spacing_m` radius. Each connected polygon becomes a `WeakZone` (schema.WeakZone — Scenario-ready). Severity rule: outage/visibility → high; else bucketed by MC worst-error. Suggested fix per dominant failure reason.

### Phase 7 — Redundancy (`anchorplan/optimize/redundancy.py`)

`verify_n_minus_1` — for each selected anchor (except forced), evaluate the n-1 subset; collect failures.

`patch_for_redundancy` — greedy patch picking the candidate that repairs the most subsets per iteration. Outer-loop only; never multiplies inner-loop cost.

Only runs when site already passes (refusing to patch a failing layout for redundancy is intentional).

### Phase 8 — Feasibility (`anchorplan/feasibility/preflight.py`)

`run_preflight(site, hw, materials, candidates?, grid_points?)` runs site-only + post-candidate checks. Returns `FeasibilityReport` with severity-tagged `Warning`s. `optimize(halt_on_blockers=True)` aborts on any blocker.

Codes (stable identifiers for UI/PDF lookup):
- `no_tracking_zone`, `unknown_hardware_profile`, `unknown_default_material`,
  `referenced_material_missing`, `obstacle_dominates_tracking_zone`
- `no_candidates_generated`, `no_grid_points_sampled`,
  `forced_id_not_in_candidates`, `banned_id_not_in_candidates`,
  `candidate_count_below_visibility_floor`, `candidate_density_low`,
  `unreachable_grid_points`

---

## What's next

### Phase 9 — React/Konva annotation editor (LARGEST piece)

**Goal**: replace `streamlit-drawable-canvas` with a custom React + Konva
(or Fabric.js) editor embedded as a Streamlit component.

**Editor must produce**: a valid `SiteModel` JSON document (the schema is
already locked — see `anchorplan/schema/site.py`). The Python side never
parses raw pixels; the editor is the only thing that touches them.

**Required features**:
1. Image upload (PDF rendered to PNG via PyMuPDF on the Python side; result
   passed to the editor)
2. Scale tool — drag a line, type real distance, sets `Blueprint.scale.real_per_px`
3. Tool palette — Tracking Zone | Wall | Obstacle | Column | Rack |
   Ceiling Zone | No-Mount Zone | Manual Mount Point | Reference Point
4. Per-object property panel — material, object_type, blocks_los override,
   mount height, mount type, antenna orientation, preferred flag
5. Selection / move / resize / delete; snap-to-grid; snap-to-endpoint;
   undo/redo
6. Layer toggles per object type
7. Lock / force / ban candidate controls (right-click on a candidate)
8. Save/load that round-trips through `.anchorproj`
9. Output: complete `SiteModel` JSON via the Streamlit component bridge

**Suggested tech**: Vite + React + Konva, Streamlit Components API
(`streamlit.components.v1.declare_component`), bidirectional JSON messages.

**Reference**: the streamlit-drawable-canvas source is a good starting
template; ditch its limitations.

**Sub-phases**:
- ✅ 9.1: Component scaffolding (Vite + Konva + Streamlit bridge)
- ✅ 9.2: Scale tool + Zustand store + toolbar
- ✅ 9.3: Geometry tools (wall + 5 polygon-based zones + 3 point tools)
- ✅ 9.4: Property panel + selection + per-object edit + delete
- ✅ 9.5: Drag-to-move + vertex handles + undo/redo + rack endcaps
- ✅ 9.6: Lock / force / ban controls (context menu + flag overlays + panel toggles)
- 9.4: Property panel + material/object-type editor
- 9.5: Selection + transform + undo/redo
- 9.6: Lock/force/ban controls
- 9.7: Save/load round-trip
- 9.8: Component tests + Python adapter tests

### Phase 9.1 — DONE

Working dev loop verified end-to-end:

```bash
# Production mode (default — uses pre-built bundle)
.venv/bin/streamlit run anchorplan/editor/demo.py

# Dev mode (live-reload via Vite, in two terminals)
cd anchorplan/editor/frontend && npm run dev          # terminal 1
ANCHORPLAN_EDITOR_DEV=1 \
  .venv/bin/streamlit run anchorplan/editor/demo.py    # terminal 2
```

Stack: Vite 5 + React 18 + TypeScript + react-konva + streamlit-component-lib.
Bundle 616 KB / 178 KB gzipped. Production build at `anchorplan/editor/frontend/dist/`.

**API contract** between Python and the React side:

```
Python → React (component args)
    site_model_json:    str   # JSON-serialized SiteModel
    blueprint_data_url: str   # "data:image/png;base64,..." or None
    width / height:     int   # canvas pixels

React → Python (Streamlit.setComponentValue)
    str   # JSON-serialized SiteModel — caller validates via model_validate_json
```

The 9.1 scaffold renders the blueprint as a Konva Image and increments
`project_name` on each canvas click — proves the bidirectional round trip.
**This is throwaway interaction** — 9.2 replaces it with the scale tool.

### Phase 9.2 — DONE

Drag-a-line scale tool. User selects "Set Scale" in the left toolbar,
drags across a known distance on the blueprint, then types the real
distance into an inline input that appears at the line's midpoint.
`Blueprint.scale = {real_per_px, scale_line}` updates and is round-tripped
to Python via `Streamlit.setComponentValue`.

Architecture changes:

- **Zustand store** at `src/store.ts` owns canonical SiteModel + transient
  UI state (`activeTool`, `pendingScaleLine`). All edits are pure functional
  updates on `siteModel`. Streamlit sync is explicit (`syncToStreamlit()`)
  so we don't spam the bridge with intermediate drag states.
- **Tools are plain functions** in `src/tools/<ToolName>.ts` taking Konva
  events and dispatching to the store. Active tool determined by
  `useEditorStore`; App.tsx routes Stage events accordingly.
- **Toolbar** is a `TOOLS` array → button list. Adding a tool in 9.3+ is
  one entry + one tool file + one branch in App's `stageProps` switch.
- **Overlays** are Konva primitives (`ScaleOverlay`) for things drawn into
  the stage's coordinate system; **HTML elements** are absolutely positioned
  over the canvas (`ScaleInput`) when we need real form controls.

UX details: ESC cancels in-flight draw. Drags shorter than 10 px are
rejected (treats accidental clicks as no-ops). Distance ≤ 0 is rejected.
Tool reverts to Select after a successful scale commit. Committed scale
line stays visible as dashed green with distance label.

### Phase 9.3 — DONE

All v1 geometry tools wired in. The Toolbar now has three sections:

```
WORKSPACE       GEOMETRY                   MOUNT POINTS
─ Select        ─ Wall          (W)        ─ Column                (C)
─ Set Scale (S) ─ Tracking Zone (T)        ─ Manual Mount Point    (M)
                ─ Obstacle      (O)        ─ Reference Point       (R)
                ─ Rack
                ─ Ceiling Zone
                ─ No-Mount Zone
```

**Interaction patterns**:

- **Wall** (two clicks): click → click. Mouse-move rubber-bands the second
  endpoint. Esc cancels. Min length 8 px (silently drops tiny accidental
  walls).
- **Polygon tools** (5 of them — Tracking Zone, Obstacle, Rack, Ceiling
  Zone, No-Mount Zone): click each vertex; mouse-move previews the open
  edge; **double-click** or **Enter** closes the polygon; **Backspace**
  pops the last vertex; **Esc** cancels. Min 3 vertices.
- **Point tools** (Column, Manual Mount Point, Reference Point): one
  click places the object. Reference Point is a singleton (overwrites).

**Created objects use schema defaults** (so the optimizer accepts them
without further edits):

- Wall — material_id=null (inherit site default), blocks_los=null, reflection_risk="medium", height_m=3
- Tracking Zone — mount_height_default_m=3, allowed_mount_types=all five
- Obstacle — object_type="obstacle", material_id=null, blocks_los=null
- Rack — material_id=null, mountable_endcaps=[]
- Ceiling Zone — grid_spacing_m=5, mount_height_m=4.5
- Column — mountable=true, mount_height_m=3
- Manual Mount Point — mount_type="wall", mount_height_m=3, preferred=false

**Property editing** (material override, object_type change, mount_type
selection, marking columns un-mountable, etc.) is **Phase 9.4** — until
then, edits beyond default props require round-tripping through Python
or hand-editing the SiteModel.

**Visual styling** in `GeometryLayer.tsx`:

- Walls — solid black, 3 px
- Tracking Zone — blue dashed outline + 8% blue fill
- Obstacle — red outline + 18% red fill
- Rack — gray outline + 15% gray fill, endcaps as small dark dots
- Ceiling Zone — yellow dashed + 10% yellow fill
- No-Mount Zone — dark-red short-dashed + 10% fill
- Column — black filled circle with white outline + id label
- Manual Mount Point — blue 4-point star, ★ next to preferred ones
- Reference Point — green crosshair with label

**Pending state visuals** (`InProgressOverlay.tsx`):
- Pending wall — dashed blue rubber-band with origin marker
- Pending polygon — solid blue confirmed edges + dashed blue hover edge
  + vertex markers; first vertex slightly larger so users can find it
  to close the polygon

**Bundle size**: 637 KB / 185 KB gzipped (+10 KB from Phase 9.2).

### Phase 9.4 — DONE

Right-side **PropertyPanel** (260 px) shows the editable form for the
currently-selected object. **Selection** works by clicking shapes when the
Select tool is active; clicking the empty canvas deselects; Esc clears.
Each shape's stroke turns yellow with thicker stroke width when selected.

**Per-type editable fields**:

| Type | Fields exposed |
|------|----------------|
| Wall | material_id (dropdown), height_m, blocks_los (tristate: Inherit/Yes/No), reflection_risk |
| Tracking Zone | mount_height_default_m, allowed_mount_types (5 checkboxes) |
| Obstacle | object_type (7 options), material_id, blocks_los (tristate), reflection_risk |
| Rack | material_id (endcap editor is Phase 9.5) |
| Ceiling Zone | grid_spacing_m, mount_height_m |
| No-Mount Zone | (no editable fields — id-only) |
| Column | mountable toggle, mount_height_m, material_id |
| Manual Candidate | mount_type (5 options), mount_height_m, antenna_orientation, preferred toggle |
| Reference Point | label |

**Delete works from the panel button OR Delete/Backspace key** (when an
object is selected and no input has focus). Reference Point's button reads
"Clear reference point" since it's a singleton.

**Form primitives** in `src/components/fields.tsx`: `NumberField`,
`TextField`, `Checkbox`, `SelectField<T>`, `TristateField`. The
`TristateField` is the key one — `blocks_los` is `bool | null` where
`null` means "inherit from material" and the form must let users express
all three states (Inherit / Yes / No).

**Hardcoded option lists** at top of `PropertyPanel.tsx`:
`MATERIAL_OPTIONS` (drywall/wood/glass/concrete/metal + inherit),
`OBJECT_TYPE_OPTIONS` (7 values matching schema's `ObjectType`),
`REFLECTION_RISK_OPTIONS`, `MOUNT_TYPE_OPTIONS`,
`ANTENNA_ORIENTATION_OPTIONS`. When the library YAMLs change (Phase 9.7+),
plumb the option list in from Python instead.

**Store changes**:
- `selectedObject: {type: SelectableType, id: string} | null`
- `setSelectedObject`, `clearSelection`
- Generic `updateObject(type, id, patch)` — one switch dispatches to the
  right collection. Streamlit-syncs on every change (the user is typing,
  so we want the Python side to see updates incrementally).
- `deleteObject(type, id)` — removes from collection, clears selection
  if it pointed at the deleted object.

**GeometryLayer changes**:
- New `selectable` prop. When true, shapes have `listening`, `onClick`
  handlers, and `hitStrokeWidth: 12` so thin walls are easy to click.
- Click handler does `e.cancelBubble = true` so the Stage's
  empty-click deselect doesn't fire on shape clicks.
- Yellow stroke (`#f4c430`, 4 px) + thicker shape outline indicates selection.

**Bundle size**: 650 KB / 187 KB gzipped (+13 KB from 9.3).

### Phase 9.5 — DONE

**Transform**: every selected shape is draggable. Polygons translate all
vertices (and rack endcaps move with their parent rack); walls translate
both endpoints; points just shift x/y; the reference-point crosshair
moves with its Group transform. Konva's `draggable` flag is bound to
`isSelected(type, id)` so non-selected shapes ignore drag.

**Vertex editing**: when a polygon or wall is selected, the GeometryLayer
renders a `VertexHandles` subcomponent — small white-with-yellow-border
Circle handles on each vertex. Dragging one dispatches
`moveVertex(type, id, idx, x, y)` to the store. Walls have exactly 2
vertices (p1 + p2); polygons have N. Point-shaped objects have no
vertex handles.

**Rack endcaps**: when a rack is selected, its endcaps switch from small
gray dots to draggable white handles. PropertyPanel.RackForm shows a
list of endcaps with X/Y number inputs + remove buttons, plus an
"Add endcap" button that drops one at the rack's centroid. New store
actions `addRackEndcap`, `removeRackEndcap`, `moveRackEndcap`.

**Undo / Redo**: bounded history stack in the store.
`historyPast: SiteModel[]` + `historyFuture: SiteModel[]`, cap
`MAX_HISTORY = 50`. The `withHistory(currentSite, past, next)` helper
captures the pre-mutation SiteModel into the past stack and clears the
future stack — called inside every committing action **except**
`updateObject` (so property-panel typing doesn't fragment history per
keystroke; structural edits like add/delete/move/vertex/endcap all
push).

Keyboard:
- **Cmd-Z** / **Ctrl-Z** — undo
- **Cmd-Shift-Z** / **Ctrl-Y** — redo
- Allowed even inside form fields so users can recover from a bad
  property-panel edit

`resolveSelectionAfter()` clears the selection if undo/redo removes the
object that was selected — avoids dangling pointer.

**Bundle size**: 657 KB / 189 KB gzipped (+7 KB from 9.4).

### Phase 9.6 — DONE

Two ways to set each flag: **right-click context menu** on the marker, or
**toggle in PropertyPanel** when the object is selected. Both write
through to `site.constraints` and round-trip to Python.

**Store extensions**:
- `candidateIdFor(type, objectId)` — translates SiteModel object IDs to
  the candidate IDs the Python generator uses (`col_<id>`,
  `manual_<id>`). **Keep this prefix table in sync with
  `anchorplan/optimize/candidates.py`.**
- `toggleForceCandidate(cid)` / `toggleBanCandidate(cid)` —
  mutually exclusive (forcing clears any prior ban and vice versa)
- `toggleLockCandidate(cid)` — independent of force/ban
- `clearCandidateFlags(cid)` — removes from all three arrays
- `contextMenu: {x, y, type, objectId} | null` — open/close actions

**Visuals** in `GeometryLayer.FlagOverlay`:
- Forced — green ring (`#0a8a3b`, radius 11 px) around the marker
- Banned — red diagonal X (2.5 px stroke) over the marker
- Locked — small padlock icon (rendered as a Konva `Path` shape) at the
  top-right of the marker

**Context menu** (`components/ContextMenu.tsx`):
- Right-click on a Column or Manual Mount Point opens an absolutely-
  positioned HTML menu at the cursor location
- Items: Force include / Ban / Lock position / Clear all flags / Delete
- Active flags show ✓ prefix in the menu
- Closes on Esc, click outside, or after any item action
- Available regardless of active tool — users don't have to switch back
  to Select just to set a flag

**PropertyPanel.FlagToggles**:
- ColumnForm and ManualCandidateForm each gain a gray panel labeled
  "Optimizer flags" with three checkboxes
- Mirrors the context menu — either UI path writes the same constraints

**v1 scope decision**: only **Columns** and **Manual Mount Points** are
candidate-bearing in the editor's right-click UI. Walls generate N
spaced candidates and racks generate N endcap candidates — exposing
per-individual flagging for those would clutter the UI. Per-wall /
per-endcap flagging is a v1.5 candidate.

The `locked_anchor_ids` field is semantically anchor-level (post-
optimization), but v1 treats it as a candidate-level flag too — once
Phase 11+ wires the optimizer in-app, lock can move to its proper
anchor-after-the-fact semantics.

**Bundle size**: 663 KB / 190 KB gzipped (+5 KB from 9.5).

### Phase 10 — DONE

**Pipeline** in `anchorplan/cv/wall_detect.py`:
```
bytes → cv2.imdecode (grayscale) → GaussianBlur → Canny
      → HoughLinesP → collinear-merge → length filter
      → confidence score → sorted by descending confidence
```

`detect_walls(image_bytes, params)` returns `list[ProposedWall]` where
each `ProposedWall = (p1, p2, length_px, confidence, angle_deg)`.

**Confidence heuristic** (0..1): 0.85 × normalized-length + 0.15 if the
segment is within 3° of horizontal or vertical. Axis-aligned bonus
matches architectural-drawing convention — internal walls overwhelmingly
sit on the Manhattan grid.

**Tuning** via `WallDetectParams`: Canny lo/hi, Hough threshold and
min-line-length, merge distance + angle tolerance, post-filter
min-length. Defaults target ~150 dpi CAD-exported PDFs (which is what
PyMuPDF produces).

**Synthetic-image test fixture**: `render_synthetic_blueprint(walls, w,
h)` draws black-on-white walls at given coordinates and returns PNG
bytes — used by `test_wall_detect.py` to verify detection recovers
known walls within position/angle tolerance.

**Editor demo wiring** in `demo.py`:
- Uploaded blueprint enables an "Auto-detect walls" expander
- Tunable knobs: `min_length_px`, `hough_threshold`
- "Detect walls" runs the pipeline, table preview shows the first 10
  proposed walls + their confidence
- "Accept all N walls" appends them to `site.walls` with default
  material/height; the editor sees them next render
- "Discard" clears the proposal cache without modifying the SiteModel

**Tests**: 7 new (`test_wall_detect.py`):
- Rectangular room → all 4 walls recovered
- Confidence ordering descending + within [0, 1]
- Short segments below `min_length_px` are filtered
- Blank image → empty list
- Axis-aligned wall scores higher than equal-length diagonal
- Invalid bytes raise `ValueError`
- Broken-collinear pair (5 px gap) merges into one segment

**Dependency note**: installed `opencv-python-headless` (no GUI deps).
Streamlit pins `numpy<2`; the install briefly pulled `numpy 2.x` but
forcing `numpy<2` downgrade resolves cleanly — opencv-python-headless
works with numpy 1.26.4 despite its metadata declaring `>=2`.

**Backend totals**: 164 tests passing, ~8,484 LOC across schema /
physics / optimize / validate / feasibility / persistence / cv / tests.

### Phase 11 — DONE

Six-tab Streamlit app at `anchorplan/app/main.py`. State centralized in
`anchorplan/app/state.py` with typed getter/setter functions over
`st.session_state` — every tab calls the same accessors so keys don't
drift on naming.

**Tabs**:

1. **Project** (`tabs/project.py`)
   - New project (clears session_state to defaults)
   - Open `.anchorproj` (uploaded → `tempfile` → `load_project`)
   - Save `.anchorproj` (`save_project` to tempfile → `st.download_button`)
   - Project metadata: name, units (m/ft), schema_version
   - Quick-stats: zone/wall/obstacle/mount counts; last optimization
     pass-rate

2. **Annotate** (`tabs/annotate.py`)
   - Blueprint upload (PNG/JPEG)
   - CV wall-detect expander (tunable knobs, preview table, accept-all
     button) — ported from the old `demo.py`
   - React/Konva editor with stable `key="app_editor"` so tab switches
     don't unmount it

3. **Settings** (`tabs/settings.py`)
   - Accuracy targets — dynamic add/remove list with percentile +
     threshold_m + required_area_pct inputs
   - max_outage_area_pct
   - Visibility mode + required_detectable + required_los
   - GDOP threshold + angular_spread_min_deg
   - Redundancy mode (none / n_minus_1)
   - Grid spacing + wall_candidate_spacing
   - Body-shadow toggle

4. **Optimize** (`tabs/optimize.py`)
   - Pre-flight runs eagerly; warnings/blockers displayed with severity
     icons
   - "Run optimization" button (disabled when blockers exist)
   - `optimize()` runs synchronously under `st.spinner`
   - Result summary: site pass/fail, anchor count, cost, per-target
     table, stage timings, redundancy status

5. **Results** (`tabs/results.py`)
   - Anchor placement table (id, position, mount type, cost, offsets
     from reference point)
   - Coverage heatmap — matplotlib scatter colored by
     `overall_pass | p90_error | p99_error | detectable_count | gdop`
     (Phase 12 swaps this for an interactive Plotly view)
   - Weak-zones table with severity + dominant_fail_reason +
     suggested_fix
   - Monte Carlo validation — "Run" button + summary metrics

6. **Export** (`tabs/export.py`)
   - `.anchorproj` download
   - Anchor schedule CSV
   - Per-grid-point CSV (engineering detail)
   - PDF placeholder pointing to Phase 14

**State management**: `state.ensure_initialized()` is called on every
script run and populates missing keys with defaults. `set_site()` does
hash-based change detection and `invalidate_results()` if the model
actually changed — that way property-panel typing in the editor doesn't
invalidate a previously-good optimization result if the model is
structurally equivalent. **Limit**: any structural change DOES
invalidate. Re-run the optimizer.

**Behavior notes**:
- `st.tabs` keeps all tab content alive in the DOM via CSS hiding, so
  the React editor's Konva state persists across tab switches.
- `load_project` requires a file path, not bytes; uploaded zip is
  written to `tempfile.NamedTemporaryFile` first.
- `save_project` is called fresh on every Export click — the byte
  payload is built on demand so the user always downloads the
  current state.

**Backend totals after Phase 11**: 164 tests still passing (no new
tests needed — the app is connective tissue over already-tested
modules). Backend LOC ~9,657 (+1,173 for the app/ package).

### Phase 12 — DONE

**Plotly heatmap** in `anchorplan/app/heatmap.py`. `build_plotly_heatmap(
result, site, mc, metric)` returns a `plotly.graph_objects.Figure` with:

- Backdrop layer: tracking-zone polygons (dashed blue with 5% fill),
  obstacle polygons (red 18% fill), wall segments (solid gray)
- Heatmap layer: grid-point scatter colored by metric with per-point
  hover popovers showing detectable/LOS counts, GDOP, spread, errors
  at every percentile, MC observed errors (when available), and a list
  of failure reasons / ✅ for passing points
- Weak-zone layer: clustered failing-point polygons (dotted dark-red
  outline + translucent fill) with hover showing zone id, area,
  severity, dominant fail reason, suggested fix
- Anchor layer: triangle markers with A1..An labels and a hover popover

**Ten metrics** (`METRIC_LABELS` registry, `metric_available(m, mc)`):
overall_pass, p90_error, p99_error, detectable_count, los_count, gdop,
angular_spread, outage_only, **mc_p90**, **mc_worst**. The last two are
greyed out from the selectbox until Monte Carlo runs.

**Sensitivity actions** in the Results tab:

- **Remove and re-evaluate (A_k)** — calls
  `evaluate_layout(selected - {A_k})` and shows a 3-card delta:
  pass-rate Δ, outage Δ, would-still-pass-site bool, plus the list of
  failure reasons if removal would break the layout.
- **Ban and re-optimize (A_k)** — appends the candidate id to
  `constraints.banned_candidate_ids`, calls `optimize()` in place,
  refreshes session state, reruns the page.

No new tests — the heatmap is a thin Plotly-builder over already-tested
optimization output. Backend regressions: 164 pass.

**Bundle/runtime**: editor unchanged (still `index-Cu1q7E9E.js`).
Plotly added as a Python dep (~10 MB extra in the venv).

### Phase 14 — DONE

Three modules under `anchorplan/reports/`:

- **`styles.py`** — ReportLab paragraph styles + shared palette
  (COLOR_TRACKING / COLOR_OBSTACLE / COLOR_WALL / COLOR_WEAK_ZONE …)
  and table-styling helpers (`header_row_style()`, `body_row_style()`).
- **`figures.py`** — matplotlib figure builders returning PNG bytes:
  - `build_annotated_blueprint_fig(site, result, blueprint_bytes)` —
    blueprint image (if provided, decoded via cv2) + zones + walls +
    obstacles + weak zones + anchors + reference point
  - `build_p90_heatmap_fig(site, result, mc)` — grid-point scatter
    colored by p90 CRLB error
  - `build_worst_case_fig(site, result, mc)` — uses MC observed worst
    when available, else CRLB p99
- **`pdf.py`** — `generate_pdf(site, hardware, materials, optimization,
  mc, blueprint_bytes, output_path) → Path`. Lays out the 9 sections
  via SimpleDocTemplate + Paragraph / Image / Table / PageBreak.

**9 sections**:
1. Cover — pass/fail header + key-metrics table
2. Assumptions — hardware, default material, tag, targets, visibility,
   GDOP/spread, redundancy, sampling, material overrides, constraints
3. Annotated blueprint
4. Coverage heatmap — p90 CRLB
5. Worst-case heatmap — MC observed if available, else CRLB p99
6. Anchor schedule (multi-page-friendly with repeating header)
7. Weak zones (skipped if none)
8. BOM / cost summary
9. Installer notes — hardware-aware boilerplate

**Tests** (4 new in `tests/test_pdf.py`): generates non-empty `%PDF-`
file on a 4-corner site / with MC data / with a blueprint image
embedded; rejects an unoptimized site with `ValueError`.

**Export-tab wiring**: replaced the placeholder with a "Generate PDF"
button that calls `generate_pdf` into a tempfile and serves via
`st.download_button`. Surfaces whether MC was used or CRLB-p99 fallback.

**Backend totals**: 168 tests passing (164 + 4 PDF), ~22 s runtime,
~11,326 LOC (+1,246 for reports/).

### Phase 15 — NEXT

**Goal**: take the full v1 stack end-to-end on
`legacy_mvp/sample_factory_blueprint.png` and document the result.
This is the last v1 phase — QA + a README, not new features.

**Concretely**:
1. Walk the sample blueprint through every tab: upload → set scale →
   auto-detect → review → annotate zones/obstacles/columns/manual
   mounts → set sensible targets → run optimize → review heatmap →
   run Monte Carlo → generate PDF → save .anchorproj.
2. Capture screenshots of each stage.
3. Save artifacts to `samples/`:
   - `samples/sample_project.anchorproj`
   - `samples/sample_report.pdf`
   - `samples/sample_walkthrough.md`
   - `samples/screenshots/*.png`
4. Fix any rough edges (validation surprises, off-by-one number inputs,
   awkward CV results on this particular blueprint).
5. Write top-level `README.md` with: what AnchorPlan does, quick-start
   commands, the walkthrough with screenshots, the test-count badge.

**Files to add**:
- `README.md` (project root)
- `samples/sample_project.anchorproj`
- `samples/sample_report.pdf`
- `samples/sample_walkthrough.md`
- `samples/screenshots/`

**Files to extend**:
- Whatever shows up as rough during the walk-through.

This phase introduces ~no new functional code — it's QA and docs. After
Phase 15 the v1 stack is shippable as-is. v1.5+ candidates are in the
"deferred features" section.

### Post-v1 — Annotation-rule encoding + marquee select + save-only workbench (June 2026) — DONE

User articulated their annotation conventions (see memory:
anchorplan-annotation-conventions) and three became hard pipeline
rules: **`wall_detect.filter_solid_walls`** (walls must trace solid ink
on the source — probes along each candidate, ≥0.9 coverage; kills
dashed-centerline walls from any detector; applied in the workbench
cascade), **label-next-to-rect OCR retry** (empty interior OCR retries
with a negative `crop_padding_px` = expanded region), and
**`_group_repeated_rects`** (≥3 same-shaped rects near each other →
forced obstacles, the pallet-racking rule; union-find on bbox-dims
within 25% + centers within 3 widths). Tests in test_training_app.py.

**Workbench is now save-only** (user's request): "💾 Save annotations"
writes the dataset; training runs via Claude in the terminal
(`python -m anchorplan.learn.train`), with 🔁 Re-detect to view the
retrained model's output. start_training/training_state removed from
app.py. NOTE: `training/logic.py` imports `filter_solid_walls` inside
try/except with a no-op fallback — a live Streamlit server's cached
`anchorplan.cv` predating the symbol must not crash the page (it
happened; the user's unsaved session was nearly lost).

**Marquee multi-select** in the editor (Select mode): drag on empty
canvas → window selection (CAD convention: fully-contained only) over
walls/obstacles/racks → Delete removes all (one undo step). Store:
`marquee` + `multiSelection` + begin/update/complete/cancelMarquee +
`deleteMultiSelection`; a <4 px drag degrades to the old
click-to-clear. GeometryLayer highlights multi-selected via the same
`isSelected`. Bundle → `index-DkSQLORd.js`.

### Post-v1 — First real training round + learnings (June 2026) — DONE

First user-corrected example saved (factory_blueprint, 45 walls /
8 obstacles) and trained on for real. Findings + changes:

- **Negative supervision added** (`rasterize.obstacle_outline_mask` +
  5× background weight in train.py's BCE): obstacle outlines are
  wall-lookalike ink, and with walls-only targets the model painted
  every box. `_load_pairs` now returns (gray, wall_mask, neg_mask);
  wall∩obstacle-edge pixels stay wall.
- **Mask post-processing in `infer.detect_walls_ml`**: resolution-
  scaled morphological close (0.5% of long side) before Hough — the
  prediction thins at corners/junctions and those gaps shattered
  vectorization (158 fragments) and blocked all rectangle closure.
  A long-run opening to suppress painted dashed lines was tried and
  REVERTED — predicted strokes are thin/wobbly and 1×L kernels broke
  real edges (obstacles 1→0). Leave dash suppression to the model.
- **`auto_detect` corner tolerance now resolution-scaled**
  (0.6% of long side, floor 12 px) — fixed 12 px never closed corners
  on 4–7k px sheets.
- **n=1 reality check** (recorded so nobody re-learns it): after 2000
  MPS steps (~5 min, loss ~0.3) the mask reproduces the corrected
  layout cleanly, but vectorized counts were ~117 walls / 1–2
  obstacles vs the corrected 45 / 8 — the model can't yet distinguish
  wall-ink from obstacle-ink or suppress dashed centerlines from one
  example. Expected to converge materially at ~3–5 corrected sheets.
  Meanwhile the few-shot exemplar path (AI detect guided by the saved
  correction) is the strong detector.

### Post-v1 — Editor jank + duplicate-line fixes (June 2026) — DONE

User-reported: polygons "just disappear" on close; deleting a detected
wall leaves an identical twin underneath. Three root causes, three
fixes:

- **Echo race (the big one)**: every committed edit round-trips
  setComponentValue → Python rerun → the same model echoes back as
  args with different JSON text (pydantic key order / explicit nulls
  vs JS stringify). The App.tsx sync effect re-initialized the store on
  every echo — wiping undo history — and a LATE echo racing a faster
  follow-up edit rolled the editor back (deleted walls resurrected,
  fresh polygons erased). Fix: `canonicalJson` (sorted keys,
  null-stripped) in store.ts + a `sentRing` of the last 8 sent models;
  the sync effect ignores anything matching the current model or the
  ring, so only GENUINE Python-side changes (upload, re-detect, accept)
  re-initialize.
- **Double-click duplicate vertices**: dblclick fires two click events
  first, stacking 2 vertices at the close point; a ring that collapses
  below 3 distinct points fails schema validation Python-side and the
  polygon silently vanishes (component.py returns the old site on
  validation failure). Fix: `addPolygonVertex` ignores points within
  3 px of the previous vertex; `completePolygon` commits a
  `dedupeRing`'d ring and stays in drawing mode if <3 distinct remain.
- **Stacked duplicate detection lines**: detect_walls' built-in merge
  uses fixed ~10 px tolerances tuned for small uploads; on 4–7k px
  sheets, CAD double-line wall faces and thick-stroke Canny edge pairs
  sit 10–25 px apart and reach the editor as stacked near-duplicates.
  New `wall_detect.dedupe_walls(walls, w, h)` — second-pass
  `_merge_collinear` at resolution-scaled tolerance (0.4% of long
  side, floor 10 px) — applied in the workbench cascade
  (`detect_wall_segments`) and the planner's `_run_ml_detection`.

**Two-click rectangle obstacle tool (same session)**: in simple
(workbench) mode the Obstacle tool no longer uses the n-click polygon
flow — click one corner, a live gold box follows the cursor, click the
opposite corner to commit a 4-corner ring. New
`tools/RectTool.ts` + `pendingRect` state
(`beginRectDraw/updateRectDraw/completeRectDraw/cancelRectDraw`),
preview in InProgressOverlay, Escape cancels. The commit switch was
extracted to `commitRing(site, target, verts)`, shared with
`completePolygon`. Degenerate boxes (<3 px a side) stay pending rather
than vanishing. Full mode keeps the polygon flow for irregular shapes.

Bundle → `index-Bmbzwt6m.js`. Tests: dedupe case in
test_training_app.py (291 total).

### Post-v1 — Workbench simplification + room-vs-machine LLM (June 2026) — DONE

User feedback: the workbench annotation UI was overloaded. Two changes:

**Simple editor mode** — `anchorplan_editor(..., simple_mode=True)`
passes `simple_mode` through the component args; `Toolbar.tsx` renders
`SIMPLE_SECTIONS` (Select / Wall / Obstacle only) instead of the full
three-section rail. The training workbench uses it; the planner keeps
the full toolbar. Frontend rebuilt → bundle `index-Duy17-u8.js`.

**Semantic geometry split** — the user's mental model is two things,
walls and obstacles. New `cv/label_llm.py`:
`classify_labels_llm(labels, cfg)` sends every OCR'd region label in
ONE text-only chat call ("is 'QC LAB' a room or 'CNC-04' a machine?"
— costs a fraction of a cent, no vision tokens) → {label: room |
machine | rack | column | obstacle | unknown}. Degrades to {} on
no-key/failure. `training/logic.py` pipeline: wall cascade →
`find_rectangles` → OCR each rect (`classify_rectangle`; its keyword
table is the offline fallback) → LLM verdicts →
`split_rooms_and_obstacles`: a **room** keeps its boundary as walls, a
**machine/rack** becomes an Obstacle and consumes its boundary lines
(`rect.wall_indices`). Unlabeled rects default to obstacle (on real
sheets rooms are labeled, equipment sometimes isn't).
`site_from_detection` mounts both; corrections save both to the
dataset. The workbench loads the project-root `.env` at startup so the
text-LLM call has keys without UI entry. Tests:
test_training_app.py (5) covers the splitter, the CV cascade end to
end, mount/round-trip, LLM parse/filter (mocked), and no-key
degradation. Note: the U-Net still learns walls only; the room/machine
decision lives in the pipeline around it.

### Post-v1 — Training workbench (June 2026) — DONE

A second, standalone Streamlit app dedicated to the teach-the-model
loop, so correction sessions don't share state with the planner:

    .venv/bin/streamlit run anchorplan/training/app.py   # port 8502 in dev

Flow: upload sheet (PDF rasterized; optional auto-crop applied on
upload) → **auto-annotate via the cascade** (trained U-Net when a
checkpoint exists, else simplify+Hough — `logic.auto_detect`) → the
walls mount in the same Konva editor (key `training_editor`) → user
corrects → "✅ Done — save & retrain (N steps)" saves the example to
the SHARED dataset (`~/.anchorplan/dataset/` — also powers the main
app's few-shot + 🧠 ML detect) and launches the training subprocess →
status poll (checkpoint mtime > launch time = done; log tail from
`learn.train.log_file`) → "🔁 Re-detect with the new model" reloads the
editor with the fresh model's output, bumps the round counter, and
shows the previous corrected wall count for comparison → "⏭ Next
sheet". Sidebar: dataset size, checkpoint meta, steps-per-round input.

**Files**: `anchorplan/training/app.py` (page glue; own `train.*`
session-key prefix, never touches planner state),
`anchorplan/training/logic.py` (pure, Streamlit-free:
`auto_detect` cascade, `site_from_walls`, `site_to_annotations` —
extracted so tests don't execute the page), tests in
`anchorplan/tests/test_training_app.py` (3).

### Post-v1 — Human-in-the-loop learning (June 2026) — DONE

The Annotate editor doubles as a correction UI, so corrections are
free training signal. New package `anchorplan/learn/` closes the loop:
detect → user fixes the result in the editor → "Save as training
example" (Teach panel) → the example (a) immediately guides the next
AI detect as a few-shot worked example and (b) trains a local
wall-segmentation U-Net. Repeat — every corrected sheet makes both
learners better.

**`anchorplan/learn/` files**:
- `dataset.py` — example store at `~/.anchorplan/dataset/` (override
  ANCHORPLAN_DATASET_DIR; user-level so corrections accumulate across
  projects). One dir per example keyed by image sha1 (re-saving a
  corrected sheet overwrites): `image.png` + `annotations.json` (walls
  [{x1,y1,x2,y2}], obstacles [{polygon,type,label}], tracking_zone —
  all SOURCE-image px). `find_exemplar(image)` picks the most similar
  prior example by 16×16 average-hash distance; identical sheet is a
  valid (ideal) exemplar.
- `rasterize.py` — `wall_mask(walls, w, h, thickness=5)`: segments →
  fat-line uint8 target (hairline targets punish near-perfect preds).
- `model.py` — ~0.5M-param U-Net (widths 16-32-64-128), grayscale in /
  logit map out. ALL torch imports are lazy/local — torch is an
  optional dep, the app runs without it.
- `train.py` — CLI (`python -m anchorplan.learn.train --steps 600`):
  random wall-biased tile crops + heavy augmentation (rot90/flips,
  polarity inversion, brightness/noise) so few sheets behave like many
  tiles; BCE + Dice (walls ≈1% of pixels — BCE alone collapses);
  MPS/CPU; checkpoint `wall_unet.pt` + `train_log.txt` in dataset dir.
  Measured: 150 steps ≈ 28 s on the M5 Pro (MPS); 600 ≈ 2 min.
- `infer.py` — tiled full-sheet inference (512px, overlap, stitch by
  max prob) → thresholded mask rendered black-on-white → **vectorized
  by the existing `detect_walls` Hough path** (the model's job is a
  clean image, not a new vectorizer; coords stay 1:1 source px).
  `checkpoint_path()` / `checkpoint_meta()` gate the UI.

**Few-shot exemplar (vision_detect.py)**:
- `detect_with_vision(..., exemplar=(image_bytes, annotations))`
  injects `_exemplar_messages`: a (user image → assistant verified
  JSON) turn before the real task. Exemplar coords are scaled to the
  exemplar's SENT (downscaled+ruler) pixel space — the JSON must be
  true in the picture the model sees. Whole-image call only (not per
  tile; cost). Sent at max 1024 px. A corrupt exemplar is dropped
  silently — it must never sink detection.

**Annotate tab**:
- Teach panel ("Step 6"): save-current-annotations button
  (`_site_to_source_px` inverts the canvas×display_scale mapping),
  dataset table, exemplar toggle (`teach_use_exemplar`, default on),
  train button (detached subprocess `python -m anchorplan.learn.train`,
  log tail + refresh), checkpoint status.
- "🧠 ML detect" third button in Step 3 (enabled when a checkpoint
  exists) → `_run_ml_detection`: U-Net walls → find_rectangles /
  classify_rectangle / infer_tracking_zone → same unified review
  state, det["source"]="ml".
- AI detect path looks up `find_exemplar(det_bytes)` when the toggle
  is on; review caption notes "guided by your corrected example".

**Tests**: `anchorplan/tests/test_learn.py` (10) — dataset round-trip /
overwrite / delete, exemplar similarity + empty, rasterize, exemplar
message scaling, bad-exemplar survival + injection order (mocked
_post_chat), and a tiny CPU train→infer round trip (skips without
torch).

**Honest expectations**: with 1–2 examples the U-Net memorizes the
drawing style (still useful on similar sheets — smoke test on the real
GA sheet reproduced the full structural layout); generalization needs
tens of corrected sheets. The few-shot exemplar pays off from the
first correction. GPT-4o fine-tuning was considered and deferred until
~50+ examples exist.

### Post-v1 — Simplify pass: clean structural re-render (June 2026) — DONE

Real sheets bury structure under annotation noise — dimension strings,
leader arrows, hatching, text — and both detection paths suffer: Hough
fires on every dimension line, and the vision LLM splits attention
between geometry and decoration. The fix: **re-render the sheet as a
clean synthetic print** before detection, using autocrop's proven
stroke-thickness discriminator, but keeping the mask as the image
instead of just deriving a crop box from it.

**v1 → v2 (same day)**: v1 used thickness alone and failed on the
first real sheet (Northstar GA) — there only the *exterior* wall is
heavy; every interior partition is drawn at text weight, so v1 kept
just the building shell plus (ironically) the bold scale-bar dashes
and north arrow. **Thickness separates exterior from interior, not
structure from annotation.** GPT-4o and Grok-4 were consulted on the
redesign (`scripts/consult_simplify.py` — reusable one-off consult
harness that reads keys from .env, sends a problem statement + image
to both providers via the app's own `_post_chat`). GPT-4o was generic;
Grok-4 supplied the winning idea: **directional long-run opening**.

**Key design points**:
- **Structure = heavy OR long-straight (v2).** Two morphological
  discriminators, unioned: a t×t ellipse open keeps strokes ≥ t thick
  (heavy walls, columns, any orientation); 1×L / L×1 line-kernel opens
  (plus optional 45° `np.eye` diagonals) keep any stroke that runs
  straight ≥ L px *regardless of weight* — thin partitions survive,
  text strokes are short and die, and **dashed linework (grid lines,
  centerlines, leaders) dies automatically** because gaps break the
  run. Known survivor: long *solid* dimension lines (indistinguishable
  from partitions without arrowhead analysis) — acceptable, they're
  few and fusion copes with clean straight extras.
- **Denoise by re-rendering, never by redrawing.** Morphological open =
  erode+dilate, so surviving strokes sit at their exact original pixel
  positions. (A generative-AI re-render was considered and rejected:
  geometrically unfaithful, resolution-capped, nondeterministic.)
- **Two renders per pass**, because the two consumers need different
  things. `strict` = pure black structure on white → fed to Hough
  (`detect_walls`). `softened` = structure pure black, all other ink
  faded toward white (default 85%) → fed to the vision LLM, where
  dimension text and equipment labels must stay *legible* — erasing
  them would kill auto-scale (`scale_estimate` parses dimensions the
  model reads) and obstacle labelling. Both keep source dimensions, so
  coordinates / crop boxes / overlays line up 1:1.
- **Unlike autocrop, the blueprint is never replaced.** The renders
  live in session keyed to the blueprint's sha1; the editor background,
  OCR (`classify_rectangle` reads the original), and the overlay
  preview all stay on the original. Stale renders (crop applied after
  generating) self-invalidate via the hash.

**New file**: `anchorplan/cv/simplify.py`
- `simplify_drawing(image_bytes, params=None) -> SimplifyResult` —
  binarize (polarity-agnostic, also reports source polarity so dark
  "blueprint" exports normalize to dark-on-light output), union the
  thickness pass with `_long_runs` (H/V line kernels + optional
  diagonals), drop bold-but-small specks via a connected-component
  bbox-size filter (`min_blob_frac`), emit both renders + stats
  (`n_components`, `ink_kept_frac`, `stroke_px`, `run_px`). Never
  fails on a structureless image — returns an empty render with zero
  stats so the UI can warn; raises ValueError only on undecodable
  bytes. ~0.5 s on a 6800×4400 sheet.
- `SimplifyParams` (thick_frac / thick_min_px / run_frac / run_min_px /
  include_diagonals / min_blob_frac / fade), `SimplifyResult`.

**Touched**:
- `anchorplan/cv/__init__.py` — exports the three new symbols.
- `anchorplan/app/tabs/annotate.py` — `_render_simplify_panel(...)`
  ("Step 2b", between autocrop and AI settings): structure-threshold
  select_slider with three presets (`_SIMPLIFY_LEVELS`, each a
  (thick_frac, thick_min_px, run_frac, run_min_px) tuple — **the px
  floors must differ per level** or all presets collapse to the same
  kernels on small uploads), Generate → side-by-side strict/softened
  preview + kept-ink stats → "Use for detection" / Cancel; once
  active, shows the render + Remove. `_active_simplify(current_bytes)`
  validates the stored render against the blueprint hash.
  `_run_detection` consumes it: AI path sends softened to the vision
  LLM and strict to Hough (both cropped by the same `_plan_crop_box`),
  CV path sends strict to Hough with OCR staying on the original.
  Review caption notes "Detected on the clean render". Session keys:
  `_simplify_proposal`, `_simplify_active`.
- `anchorplan/tests/test_simplify.py` (new, 11 tests) — synthetic
  sheet mirroring the real failure (heavy exterior + 2 px thin
  partition + short text strokes + dashed line + diagonal + bold
  speck), both polarities: thin partition survives / noise dies,
  diagonal on/off, speck size-filter, softened fades-but-keeps text,
  dark-source normalization, run-length knob, blank sheet, bad bytes,
  stale-hash invalidation of `_active_simplify`.

**Validated on real sheets** (autocrop → simplify → Hough):
`factory_blueprint.pdf` 341→95 walls, `example_factory_blueprint.pdf`
330→117 — with interior partitions, room walls, equipment outlines and
pallet racking all intact at exact positions, text/dashed grid gone.

**Known limits**: long solid dimension lines survive (straight-run
ambiguity — would need arrowhead/extension-line analysis); near-but-
not-exactly-45° diagonals fail the eye-kernel test; curved walls fail
both discriminators. A live AI-detect run with the softened render is
still pending user validation.

### Post-v1 — AI hybrid detection + Annotate UX overhaul (June 2026) — DONE

Classical CV (Hough + tesseract) caps out well below human accuracy on
real drawings — it can't tell a wall from a dimension line and misreads
CAD fonts. The fix is a hybrid: a **vision LLM reads the drawing
semantically** (what's a wall, what each obstacle is and its printed
label, the real floor polygon, every dimension annotation) and the
**CV pipeline snaps its geometry to pixel precision**.

**New modules** (all under `anchorplan/cv/`):
- `vision_detect.py` — provider-agnostic OpenAI-compatible client.
  Works with an OpenAI (ChatGPT) key, an xAI (Grok) key, or any custom
  OpenAI-compatible base URL. Config resolution: explicit args →
  `ANCHORPLAN_VISION_{PROVIDER,API_KEY,MODEL,BASE_URL}` →
  `OPENAI_API_KEY` / `XAI_API_KEY`. Presets: openai→gpt-4o,
  xai→grok-4. Image is downscaled to ≤2000 px, sent base64; the strict-
  JSON reply (walls / obstacles+labels / tracking_zone / dimensions /
  notes) is parsed defensively (`parse_vision_response` drops malformed
  entries, clamps coords, rescales to source pixels). Raises
  `VisionUnavailable` when keyless/erroring → app falls back to CV-only.
- `scale_estimate.py` — `parse_dimension_text` handles feet-inches
  (48'-0", 12'6", fractions), m/cm/mm suffixes, bare-mm metric numbers
  ("12 500"), and **refuses ambiguous** input (bare "48").
  `estimate_scale` turns the vision-read dimension annotations into a
  median meters-per-pixel with outlier rejection (`ScaleEstimate`,
  `.is_confident` = ≥2 dims within 10%). This replaces the manual
  scale-line click as the primary scale-setting path.
- `fuse.py` — `fuse(vision, cv_walls, image_max_dim)`: each vision wall
  snaps onto the collinear CV segments it overlaps (direction/offset
  from the longest CV match, extent = union clipped to vision extent
  +25 px); vision-only walls survive demoted ×0.85 and axis-snapped;
  CV-only segments are returned separately at ×0.4 confidence (junk —
  excluded by default, opt-in checkbox). Post-passes: per-source
  collinear re-merge, walls-inside-obstacle removal (NLOS double-count
  guard), `snap_junctions` endpoint welding, near-axis obstacle
  rectification.

**Annotate tab rebuilt** (`app/tabs/annotate.py`):
- Guided 5-step header (Upload → Crop → Detect → Review → Scale) with
  a "scale not set" warning since unset scale silently corrupts meters.
- AI settings expander: provider radio (OpenAI / xAI / custom), session-
  only key field (never persisted into .anchorproj), model override,
  Test-connection button (`test_connection` does a cheap text ping).
- Both detect paths land in ONE unified review state (`_unify_ai` /
  `_unify_cv`) so review/accept is identical: wall-confidence slider
  with live counts, obstacle `st.data_editor` (include/type/label/
  material per row), auto-scale proposal with evidence popover,
  replace-placeholder-zone checkbox, and an **overlay preview** PNG
  (`_overlay_png`: gold walls, blue obstacles+labels, green zone,
  purple scale dimensions, gray unconfirmed CV lines) showing exactly
  what Accept will add.
- Accept converts source-px → canvas-px via `display_scale` and sets
  `Blueprint.scale` with `real_per_canvas_px = real_per_source_px /
  display_scale` (the editor works in canvas pixels).
- Fixed: detected tracking zone previously could never apply because
  `default_site()` ships a placeholder zone and the old code only added
  a zone when none existed. Now `_is_placeholder_zone` detects the
  untouched default and the zone replaces it by default.
- Bulk panel gained "Clear ALL detected walls + obstacles" for re-runs.

**State**: `state.py` gained `get/set_vision_config` (session key
`anchorplan.vision_cfg`; key deliberately not saved to project files).

**Tests** (57 new, 245 total): `test_vision_detect.py` (config
resolution, JSON parsing, mocked transport incl. retry/auth-error),
`test_scale_estimate.py` (format table + median/outlier),
`test_fuse.py` (snapping, demotion, welding, rectification),
`test_annotate_tab.py` (apply-logic against a fake session_state +
overlay PNG smoke). No live API calls anywhere in the suite.

**Accuracy pass (same day, after a real-sheet test showed bad
localization — offset rooms, sheet-sized zone, 631 junk CV lines)**:
- **Crop-first**: AI detect auto-runs `detect_plan_region` and detects
  on the cropped plan (`annotate._plan_crop_box`), then translates all
  coordinates back with `fuse.offset_fusion(result, box.x, box.y)`.
  Kills title-block/legend junk AND raises effective resolution.
- **Reference ruler**: `_draw_ruler` overlays a labeled red coordinate
  grid on every sent image; the prompt tells the model to read
  positions off the ruler. This is the single biggest localization win.
- **Tiling**: providers downscale internally (~1–2 Mpx effective), so
  big sheets get k×k overlapping tile calls (k from `tiles_for`:
  auto >2200px→2, >4200px→3; "thorough" forces ≥2; "fast" = 1).
  Tile calls run in a ThreadPoolExecutor(4); per-tile failures degrade
  to partial coverage (noted) instead of failing. Tile walls supersede
  whole-pass walls; obstacles pooled and deduped by
  intersection-over-self ≥0.5 (largest kept — whole-pass room beats
  tile-clipped fragment); dimensions deduped by text+midpoint. UI:
  "AI detail level" selectbox (auto / thorough / fast).
- **Fusion fixes**: walls are dropped only when they TRACE an obstacle
  edge (≥60% longitudinal overlap within tolerance) — bbox containment
  used to delete legitimate interior walls inside big room obstacles.
  Obstacle rect edges snap to overlapping collinear CV lines
  (`_snap_obstacle_edges`). A tracking zone covering >85% of the frame
  is rejected (it's the sheet border) and rebuilt from the long walls'
  bbox, inset (`_zone_from_walls`). `fuse()` signature is now
  `fuse(vision, cv_walls, image_w, image_h)`.

**Consensus mode + duplicate fix (same day, after the second
real-sheet test showed duplicated rooms — QC LAB ×3 — and sparse
walls)**:
- The duplicates were whole-pass vs tile-pass copies of the same room,
  shifted too far apart for the ≥0.5 IoS dedup. `merge_obstacle_pool`
  is now label-aware (same normalized printed label + centers within
  0.9×diagonal → duplicate regardless of overlap) and type-guarded
  (different object types NEVER merge — a column inside a room bbox is
  two real objects; same type needs ≥35% mutual bbox overlap). Kept
  obstacle inherits a label from a dropped duplicate if it had none.
- `fuse.merge_visions(dets, image_w, image_h)`: dual-provider
  consensus. Walls matched across models (6°/1.5%-perp/overlap) merge
  to the union span at min(1, max+0.15) confidence; single-model walls
  survive at ×0.9 (union beats intersection for recall). Obstacles
  pool with per-model `origin` tags — cross-origin duplicates boost
  +0.15. Zone: largest plausible (10–85% of frame) wins. Dimensions
  union-deduped. n_calls summed.
- UI: AI settings gained "Consensus mode" (second provider section,
  own key/model/test button, warns if both configs are the same
  model); detect button becomes "AI detect (2-model consensus)"; both
  providers run concurrently via ThreadPoolExecutor and a single
  provider failing degrades to single-model results with a note.
  Session keys: `anchorplan.vision_cfg2` (None = disabled).

**Not yet validated**: a live vision run on a real sheet with a key.
First session with a key: Annotate → AI settings → paste key → Test
connection → AI detect (detail=auto) → eyeball the overlay; if rooms
are still offset, bump to thorough; if walls are sparse or labels
disagree, enable consensus mode with the second provider.

### Post-v1 — Floor-plan auto-crop (June 2026) — DONE

A full CAD drawing sheet wraps the floor plan in panels — title block,
legend/key, orientation rose, area schedule, abbreviations, notes column.
Fed whole to the CV pipeline they yield junk walls and bogus OCR labels
(847 detected walls on `factory_blueprint.pdf` vs 341 after cropping).
This finds the building footprint and proposes a crop.

**Key insight**: the discriminator is **stroke thickness**, not
connectivity or whitespace. Connected-components fails — the plan, grid
bubbles, dimension strings, and panels are geometrically interleaved and
bridge into one sheet-spanning blob. Whitespace-gutter detection fails —
the right panel column has no clean empty channel. But a floor plan's
exterior "cut" walls are *heavy* strokes while panel text / table rules /
box borders are *thin*. A morphological-open with an N-px kernel keeps
only strokes ≥ N thick, isolating the footprint as its own component.

**New file**: `anchorplan/cv/autocrop.py`
- `detect_plan_region(image_bytes, params=None) -> CropBox | None` —
  binarize (polarity-agnostic via `_binarize_lines`, so dark "blueprint"
  exports work too), sweep stroke thickness over `AutoCropParams.thick_fracs`
  (resolution-scaled), open→close→connected-components per level, take the
  largest blob whose bbox area is within `[min_area_frac, max_area_frac]`
  and isn't the page frame (`frame_frac`). Returns None → caller uses the
  full sheet (safe failure).
- `crop_to_png(image_bytes, box) -> bytes` — clamps the box, crops in
  colour, re-encodes PNG.
- `CropBox`, `AutoCropParams` dataclasses.

**Touched**:
- `anchorplan/cv/__init__.py` — exports the four new symbols.
- `anchorplan/app/tabs/annotate.py` — `_render_autocrop_panel(...)`, an
  expander between upload and one-click detection: **Detect plan region**
  → preview the crop (dims + % of sheet + `st.image`) → **Apply crop** /
  **Cancel**, plus **Revert to full sheet**. Apply backs up the pre-crop
  bytes to `_precrop_blueprint` (reversible) and clears stale detection
  state (`_clear_detection_state`) since a crop shifts pixel coords.
  Re-reads the blueprint after the panel so canvas dims track the crop.
- `anchorplan/tests/test_autocrop.py` (new, 7 tests) — synthetic sheet
  (thick building + thin panels + frame) on both polarities, crop
  round-trip / clamping / degenerate-box / blank-sheet / bad-bytes.

**Known limits**: tuned for clean vector GA sheets where the plan's cut
walls are the heaviest strokes. If a sheet has heavy panel borders rivaling
the walls, or the plan isn't the largest thick-stroke structure, detection
may miss — but it's review-gated and reversible, and returns None (full
sheet) rather than a bad crop. Thickness is resolution-scaled but most
reliable on the 200-dpi PDF renders this flow produces.

### Post-v1 — PDF blueprint upload (June 2026) — DONE

The Annotate-tab uploader accepts `.pdf` in addition to PNG/JPEG. A PDF
is rasterized to PNG at upload time and the rendered raster is what gets
stored in session state — so the editor background, `_editor_dims` (PIL),
and the CV pipeline (`cv2.imdecode`) all stay unchanged and never see a
PDF. (A browser/Konva image can't render a PDF data URL as a bitmap, so
storing the raster, not the raw PDF, is required — not just convenient.)

**New file**: `anchorplan/cv/pdf_render.py`
- `render_pdf_to_png(pdf_bytes, *, dpi=200, page_index=0) -> bytes` —
  PyMuPDF (`fitz`) renders one page → PNG bytes. 200 dpi matches the
  density the wall-detector defaults were tuned against. Raises
  `ValueError` on unreadable bytes / out-of-range page.
- `pdf_page_count(pdf_bytes) -> int` — used to surface multi-page sheets.

**Touched**:
- `anchorplan/cv/__init__.py` — exports `render_pdf_to_png`, `pdf_page_count`
- `anchorplan/app/tabs/annotate.py` — uploader `type=["pdf","png","jpg","jpeg"]`;
  on a `.pdf` upload, render page 1 → PNG, store with `ext="png"`;
  multi-page PDFs render page 1 with an `st.info` note; PyMuPDF errors
  surface via `st.error`.
- `anchorplan/tests/test_pdf_render.py` (new, 6 tests) — builds vector
  PDFs in-memory with `fitz`, asserts PNG signature/size, dpi scaling,
  page count, error paths, and that the raster feeds `detect_walls`.

PyMuPDF (`PyMuPDF>=1.24`) was already in `requirements.txt` but unused —
this finishes the integration the `cv/__init__.py` docstring already
intended. Verified against the real `factory_blueprint.pdf` (single
ARCH-D sheet → 7197×4804 PNG; the editor's `MAX_CANVAS_DIM=1400` cap
scales it down for display). **Caveat for users**: a full drawing sheet
includes title block / legend / schedule / notes panels that the CV
pipeline will treat as walls+labels — crop to the floor plan first.

### Post-v1 — SiteVue brand redesign (June 2026) — DONE

Full UI rebrand to the SiteVue AI Brand Kit v1.0: gold `#FDAF07` accent
on black `#111111` / charcoal `#262626`, Inter body + Inter Tight
display. Design concept: drafting light-table in a dark control room —
app chrome is dark console, the blueprint canvas stays paper-light.

**Brand token sources (keep these two in sync)**:
- Python: `anchorplan/app/theme.py` — `GOLD/BLACK/CHARCOAL/...`
  constants, `inject()` (brand CSS incl. Google-Fonts Inter import,
  tab/button/metric styling), `header()` (gold overline + Inter Tight
  title + gold rule + subtitle).
- TypeScript: `anchorplan/editor/frontend/src/theme.ts` — `BRAND`,
  `FONT`, `overline` tokens.

**Touched**:
- `.streamlit/config.toml` (new) — dark base theme, gold primaryColor
- `anchorplan/app/main.py`, `anchorplan/editor/demo.py` — branded
  headers via `theme.header()`
- Editor chrome: `Toolbar` (dark rail, gold active tool with gold left
  edge, overline section headers), `PropertyPanel` + `fields`
  (dark forms, gold accents), `ContextMenu` (charcoal w/ gold top
  edge), `ScaleInput` (gold Set CTA), `App.tsx` (charcoal status bar
  w/ gold tool readout, canvas drop shadow), `index.html` (Inter
  fonts, black bg)
- Canvas data colors: selection + in-progress drafts → brand gold;
  tracking zones + manual candidates → brand sky `#5A96F0`; semantic
  red (obstacle/no-mount/banned) and green (committed scale/forced)
  kept

**Bundle**: `index-BTBkwOED.js` (664 KB raw / 190 KB gz — unchanged
size, no new deps). Backend tests: 175 pass. Visually verified via
headless-Chromium screenshots of both `main.py` and `demo.py`.

### Demo loop (verified end-to-end on 9.1, 9.2, 9.3)

```bash
# Production (uses pre-built dist/)
cd /Users/kyuhyunkim/anchorplan_mvp
.venv/bin/streamlit run anchorplan/editor/demo.py

# Dev mode (Vite live-reload; two terminals)
cd anchorplan/editor/frontend && npm run dev          # terminal 1
cd /Users/kyuhyunkim/anchorplan_mvp \
  && ANCHORPLAN_EDITOR_DEV=1 \
     .venv/bin/streamlit run anchorplan/editor/demo.py  # terminal 2
```


### Phase 10 — CV wall detection

OpenCV Hough Lines + segment merging + filter. Produces an editable wall
list the user can accept/edit/reject in a dialog. Targets clean
CAD-exported PDF/PNG. Photos / scans deferred.

### Phase 11 — Streamlit app shell

Tabs: Project / Annotate / Settings / Optimize / Results / Export. Wires
together upload → annotation editor (Phase 9) → settings UI → optimize() →
results display.

### Phase 12 — Interactive heatmap + sensitivity

Per-grid-point overlay with mode selector (p90 / p99 / outage / visibility /
LOS-count / GDOP / NLOS-links). Hover detail. Right-click an anchor → "mark
unplaceable, re-optimize" or "remove and re-evaluate".

### Phase 14 — PDF report

`anchorplan/reports/pdf.py`. matplotlib figs (annotated blueprint, p90
heatmap, weak-zone heatmap) → ReportLab document with cover, assumptions,
anchor placement table, BOM, installer notes.

### Phase 15 — Polish + E2E on sample blueprint

Iterate against `legacy_mvp/sample_factory_blueprint.png`. Bug fixes.
Internal release.

---

## Open questions for v1.5+

- Trajectory / EKF simulation (schema already has `Tag.type="worker-worn"` to
  expand later)
- Scenario comparison UI (data model exists; diff heatmap + add/remove
  tables to build)
- Multi-hardware library (HardwareProfile is generic; need calibrated profiles)
- Per-anchor hardware overrides
- DWG/DXF import + layer→material mapping
- Photo homography correction
- Cable / PoE routing + BOM
- Calibration ingest UI (schema's `Validation` section is ready)
- MILP / SA optimizers (`evaluate_layout` is the seam)
- MAC contention modeling
- Multi-site / multi-user / login

---

## Conventions established

- **Schemas**: Pydantic v2, `model_config = ConfigDict(extra="forbid")`,
  `Literal[...]` for enums, `model_validator(mode="after")` for cross-field
  invariants
- **Tests**: pytest, fixtures in `tests/conftest.py`; one test file per
  module under test
- **Numpy first**: per-pair physics in dense `(C, P)` arrays in `PhysicsTable`;
  no per-pair object overhead in the inner loop
- **No emojis** in code or output (project preference)
- **Comments only when the *why* is non-obvious** — never restate what
  identifiers already say
- **Geometry**: polygons use `Point2D` lists; shapely is used at the edges
  for inside/intersection tests
- **Simulator is ground truth**: never re-implement what's in the simulator;
  wrap it via `_sim_bridge`
- **Pure functions** for scoring layers — the optimizer never mutates state
  outside its return value

---

## Known things that could be improved (not bugs, but worth noting)

- `evaluate_layout` has a Python loop over grid points. Vectorizing the
  Fisher-matrix accumulation across all points at once would speed up the
  inner loop ~5-10×. Most worthwhile if/when sites scale past ~5,000 grid
  points.
- `monte_carlo_validate` is the slowest call by far (16 s for 200 trials ×
  114 grid points × 7 anchors). For final-validation only, that's
  acceptable. Future option: vectorize multilateration calls (numpy-friendly
  WLSQ via Gauss-Newton, bypassing scipy's per-call overhead).
- `physics_table` build is also Python-looped. Same vectorization story.
- Greedy is O(|C|·iterations) and each iter calls `evaluate_layout` once
  per unselected candidate. For very large candidate pools we'd want
  incremental Fisher updates instead of re-evaluating from scratch.

These are all "make it 10× faster" improvements, not correctness issues.
The current code is correct and fast enough for the planned UI workflow.
