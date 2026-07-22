# AnchorPlan — context snapshot

Tight current-state summary for fast resume. Updated at the end of every
phase. **Read this first** before HANDOFF.md when continuing the project.

---

## Where we are right now

**Last completed**: NLOS-bias aggregation bug fix (post-v1, June 2026).
Diagnosed on a real user sheet (Gradall factory, 430k sq ft): site
failed at ~0% pass with 100 anchors on a *tiny* modeled building, GDOP
0.16 and 66 anchors detectable but p90 error 6.93 m — physically
impossible. Root cause in `optimize/evaluation.py`: per grid point the
code did `bias_total = float(biases.sum())` over EVERY detectable
anchor's NLOS range bias, so predicted position error grew with anchor
count (more anchors → worse). NLOS bias does not sum into position
error — the fix is the inverse-variance-weighted mean of per-anchor
biases (close/LOS/low-σ anchors that pin the WLS fit dominate, bias ≈ 0).
After fix: same point 6.93 m → 0.12 m; original sheet 0% → 96% overall
at 100 anchors. Explains earlier mysteries (adding anchors made it
worse; changing materials barely moved it — the sum was dominated by
anchor count). 302 tests still pass (no test encoded the bug). App must
be restarted to pick up the change.

Plus a second bug found the same session: **editor stale-replay
clobbered Python-side site edits**. `st.tabs` runs every tab each rerun,
so the Annotate editor (a Streamlit custom component) re-ran and replayed
its LAST `setComponentValue` — a stale model from before a load/edit —
and `annotate.py` did `set_site(new_site)` with it, reverting loaded
project scale (0.292→0.05 default), bulk-material retags, and
detection-accepts. Fix: `state.KEY_EDITOR_NONCE` + `bump_editor_nonce`;
the editor key is now `f"app_editor_{nonce}"`; nonce bumps on
`reset_project` (load/new), bulk-material apply (walls + obstacles),
clear-geometry, and detection accept. Bumping the key remounts the
component so it returns `default` (the fresh site) instead of its stale
value. This also explains the user's earlier "I changed materials and it
didn't take". Still 302 tests.

**Before that**: Racking detection + room-strip classification fix
(post-v1, June 2026). User reported the detector "still making the same
mistakes" — diagnosed by rendering live `auto_detect` overlays (the app
WAS current; reloading the site doesn't revert anything — `infer.py`
torch.loads the checkpoint per detect). Two real pipeline bugs, both
fixed (detection-only, no retrain needed):
(1) **Pallet-racking lanes never detected** — `detect_rectangles_image`
used a 4-vertex `approxPolyDP` test; a long thin lane (w≈58,h≈2834,
fill 0.98) collapses to a 2-pt polygon and was dropped. Switched to a
fill-ratio rectangularity test (contourArea ≥ 0.8·bbox) + a
`min_thickness_frac` (~0.7% of long side) guard so lone wall strokes
(also thin high-fill) stay out. Dedupe is now IoU-NMS (>0.5) so partial
/overlapping lane contours collapse.
(2) **Labeled office rooms forced to obstacle** — the repeated-shape→
rack rule fired on the 6-cell office strip (OPEN OFFICE/CONFERENCE/…),
overriding correct LLM "room" verdicts. Refactored `_group_repeated_
rects` → `_repeated_groups` (explicit clusters); now a group with ANY
room-reading member propagates "room" to the whole strip, and only
no-room groups are force-racked. `rect_contains` tightened (inner must
shrink in BOTH dims by ≤0.9×) so a lane can't "contain" a partial copy
of itself. Result: bp1 13 obstacles incl 5 racks (GT 12), office rooms
left as walls; bp2 bottling lines/palletizers/racks boxed, rooms kept.
Known gaps: round tanks (circles) not detected; occasional stray
room-cell box. 302 tests (+3). Restarted app picks up the new pipeline.

**Before that**: Retrained on n=2 sheets (post-v1, June 2026). Added
`factory_blueprint_2.pdf` (`51a1fc2c396c`: 13 walls / 9 obstacles,
3506×2627) alongside `factory_blueprint.pdf` (`34d080542e64`: 19/12).
Retrained 3000 MPS steps, final loss **0.480** — HIGHER than n=1's 0.32,
the expected sign it's now generalizing across two layouts rather than
memorizing one. Fresh detection: blueprint 1 → 13 walls / 8 obstacles
(GT 19/12); blueprint 2 → 12 walls / 10 obstacles (GT 13/9) — both
clean (min wall ≥4.3% diag, no fragments) and close to GT. infer.py
`torch.load`s the checkpoint per detection (no in-memory cache), so a
running app picks up a new checkpoint on the next Re-detect with no
restart. 299 tests.

**Before that**: No-tiny-fragments rule + thorough retrain (post-v1,
June 2026). User re-annotated `34d080542e64` cleaner (22 walls / 12
obstacles, down from 45/8; smallest wall 300px = 5.1% of diag). New
rule: incredibly small wall pieces are detection mistakes. Added
`wall_detect.drop_short_walls` (drops segments < ~3% of the sheet
diagonal), run LAST in the cascade after `merge_collinear_runs` so a
short piece that's part of a longer wall is bridged first. Clean split
on this sheet: fragments ≤3% diag, real walls ≥5% — dropped 18 strays,
kept 46. Retrained 3000 MPS steps (~7.5 min), final loss 0.322 (plateau
— same as the prior 2000-step run; n=1 is step-limited, more SHEETS is
the lever, not more steps). Fresh detection with the new checkpoint:
cascade 16 walls (min 4.8% diag — clean, no fragments) → auto_detect 12
walls / 8 obstacles vs GT 22/12 (undercounts at n=1; clean rather than
fragmented). Documented in ANNOTATION_RULES.md §1.3 + sidebar panel +
memory. 299 tests (+1 drop_short_walls).

**Before that**: Obstacle detection rebuilt on IMAGE rectangles
(post-v1, June 2026). Diagnosed "no obstacle-vs-wall system": obstacles
were derived solely from `find_rectangles(walls)`, which needs four
vectorized walls spanning each full edge — the fragmented U-Net mask
closed **0** rectangles, so the room/machine classifier never ran and
everything stayed walls (verified on saved example `34d080542e64`: GT
8 obstacles, detector produced 0). Fix: new
`rect_detect.detect_rectangles_image` finds closed solid-line boxes as
image contours (binarize → findContours → 4-vertex convex + fill ≥0.8
+ dedupe outer/inner stroke), independent of wall quality. `auto_detect`
now sources rects from the image, associates boundary walls
geometrically (`_wall_on_rect_boundary`) so an obstacle consumes its
own edges, and a containment guard (`rect_contains`) keeps a subdivided
room cluster / a room-holding-a-machine from becoming one giant
obstacle. Result on `34d080542e64`: **8 obstacles (GT 8)**, 42 walls
(GT 45); ASSEMBLY LINE 1/2 + CNC-01 → machine, rest → obstacle. Dashed
boxes never close a contour → dropped (solid-only rule holds). 298
tests (+3: image-rect found / dashed-box skipped / rect_contains).
`find_rectangles` retained for the planner (annotate.py).

**Before that**: Annotation ground rules codified (post-v1, June
2026). New `ANNOTATION_RULES.md` (project root) is the canonical
ruleset for hand-labeling; the training app sidebar shows a short
version ("Annotation rules" expander). Rules baked into the detector:
(1) **Longest straight line** — new `wall_detect.merge_collinear_runs`
fuses collinear solid fragments into one continuous wall, bridging
door gaps up to ~10% of the long side; runs in the cascade AFTER
`filter_solid_walls` (a bridged line crosses an inkless doorway and
would fail the solid-coverage check). New `WallDetectParams.
merge_collinear_gap_px` (default 0 = off) + case (c) in
`_segments_mergeable` + `_projection_gap` helper. (2) **Solid lines
only** already enforced by `filter_solid_walls`. (3) Room-vs-obstacle
by label — `cv/label_llm` prompt rewritten with the user's exact label
families (RECEPTION/OPEN OFFICE/CONFERENCE/RESTROOMS/BREAK RM/LOCKERS →
room; ASSEMBLY LINE/IMM/INJ MOULDING → machine; PALLET RACKING/RAW
MATERIAL/FINISHED GOODS → rack); `cv/labels.py` keyword fallback
extended to match offline. Repeated-box grouping (`_group_repeated_
rects`) already forces racking groups → obstacles. Note: the
save-only button (no save-and-train) was already in place — only a
stale docstring referenced "save & retrain". 295 tests (+2 bridging
regressions in test_wall_detect).

**Before that**: First real training round (post-v1, June 2026).
User saved a corrected factory_blueprint example (45 walls /
8 obstacles); trained 2000 MPS steps. Added: negative supervision
(obstacle outlines weighted 5× as background — `rasterize.
obstacle_outline_mask`), resolution-scaled mask close in
`infer.detect_walls_ml` (corner gaps shattered Hough), resolution-
scaled rect corner tolerance in `training/logic.auto_detect`. n=1
reality: mask reproduces the layout cleanly but vectorized output is
still over-fragmented (~117 walls / 1 obstacle vs 45 / 8) — converges
with more corrected sheets; few-shot AI detect is the strong path
meanwhile. A long-run dash-suppression pass on the mask was tried and
reverted (broke real edges). 291 tests.

**Before that**: Editor jank + duplicate-line fixes (post-v1, June
2026). (1) Echo race: every edit's setComponentValue → Python rerun →
args echo used to re-init the store (history wiped; late echoes
resurrected deleted walls / erased fresh polygons). Now
`canonicalJson` + a `sentRing` of recently-sent models filter echoes;
only genuine Python-side changes re-initialize. (2) Double-click adds
2 stacked vertices before dblclick → ring could fail Python's "≥3
distinct vertices" validation → polygon silently vanished; vertices
<3 px from the last are now ignored and `completePolygon` commits a
deduped ring. (3) `wall_detect.dedupe_walls(walls, w, h)` — second
merge pass at resolution-scaled tolerance — kills stacked duplicate
detection lines (CAD double-line faces / thick-stroke edge pairs);
applied in the workbench cascade and planner ML detect. (4) Workbench
Obstacle tool is now a **two-click rectangle**: corner → live box
preview → opposite corner commits a 4-ring (`tools/RectTool.ts`,
`pendingRect` store state, `commitRing` shared with completePolygon);
polygon flow retained in full (planner) mode. Bundle
`index-DkSQLORd.js`. 291 tests.

**Before that**: Workbench simplification + room-vs-machine LLM
(post-v1, June 2026). The training workbench editor now runs
`simple_mode=True` — toolbar is just Select / Wall / Obstacle
(`SIMPLE_SECTIONS` in Toolbar.tsx; new editor arg threaded through
component.py; planner keeps the full rail). Detection got a semantic
split: walls cascade → `find_rectangles` → OCR each rect → ONE
text-only chat call (`cv/label_llm.classify_labels_llm`) decides room
vs machine per label → `split_rooms_and_obstacles`: rooms keep their
boundary as walls, machines/racks become Obstacles and consume their
boundary lines. Keyword table = offline fallback; unlabeled rects
default to obstacle. Workbench loads project `.env` for keys. U-Net
still learns walls only. 290 tests.

**Before that**: Training workbench (post-v1, June 2026). Standalone
Streamlit app — `streamlit run anchorplan/training/app.py` — dedicated
to the correction loop: upload → auto-annotate (cascade: trained U-Net
if checkpoint exists, else simplify+Hough) → correct walls in the Konva
editor → "Done — save & retrain" (saves to the shared
`~/.anchorplan/dataset/`, spawns the training subprocess) → "Re-detect
with the new model" → repeat, with a round counter and prev-correction
wall-count comparison. Pure helpers in `anchorplan/training/logic.py`
(testable without a page run), glue in `app.py` (own `train.*` session
prefix). 288 tests.

**Before that**: Human-in-the-loop learning (post-v1, June 2026).
New `anchorplan/learn/` package — the correction loop the user asked
for: detect → fix in the editor → "Save as training example" (Teach
panel, Step 6) → (a) the saved sheet immediately guides the next AI
detect as a few-shot worked example (`find_exemplar` by average-hash →
`detect_with_vision(exemplar=...)`, coords scaled to sent-image space,
whole-pass only), and (b) trains a local ~0.5M-param wall-segmentation
U-Net (`python -m anchorplan.learn.train`; MPS, 600 steps ≈ 2 min on
the M5 Pro; BCE+Dice on wall-biased augmented tile crops). "🧠 ML
detect" button runs tiled inference → mask → existing Hough vectorizer
(coords 1:1). Dataset at `~/.anchorplan/dataset/` keyed by image sha1
(re-save overwrites); torch is optional (lazy imports). Honest
expectations: n=1–2 memorizes the drawing style, generalizes with tens
of corrections; few-shot pays off from correction #1. 285 tests.

**Before that**: Simplify pass v2 — clean structural re-render
(post-v1, June 2026). `anchorplan/cv/simplify.py`: `simplify_drawing`
rebuilds the sheet keeping **structure = heavy strokes OR long
straight runs** (v1 was thickness-only and failed on a real GA sheet
where interior partitions are drawn at text weight; GPT-4o + Grok-4
were consulted via `scripts/consult_simplify.py`, Grok supplied the
directional long-run-opening idea). Thin partitions survive by length;
text strokes are short and die; dashed grid/centerlines die
automatically (gaps break the run); long solid dimension lines are the
known survivor. Survivors stay at exact pixel positions — denoise by
re-rendering, never redrawing. Emits TWO renders: `strict` (black
structure on white → Hough) and `softened` (structure black, other ink
faded 85% — text stays legible so the vision LLM still reads labels +
auto-scale dimensions). Annotate tab "Step 2b — Simplify": three
presets, side-by-side preview, Use-for-detection / Remove; blueprint
never replaced — renders session-kept keyed to blueprint sha1,
self-invalidating. `_run_detection`: AI gets softened, Hough gets
strict, OCR stays on the original. Validated on real sheets:
factory_blueprint 341→95 Hough walls, example_factory_blueprint
330→117, interior structure fully intact. 275 tests. Live AI run with
the softened render still pending.

**Before that**: Consensus mode + duplicate-obstacle fix (post-v1,
June 2026). `fuse.merge_visions(dets, w, h)` consensus-merges
detections from two independent providers (e.g. GPT-4o + Grok): walls
both models report merge to their union span with +0.15 confidence,
single-model walls survive ×0.9; obstacles cross-confirm via origin
tags; the tracking zone comes from whichever model produced a plausible
(10–85% of frame) floor polygon. AI settings gained a second-provider
section (`state.get/set_vision_config2`); both providers run
concurrently and one failing degrades to single-model with a note.
Duplicate-obstacle fix in `merge_obstacle_pool`: dedup is now
label-aware (same printed label + nearby → duplicate regardless of
overlap — the whole-pass copy lands shifted from the tile copy) and
type-guarded (different types NEVER merge, so a column inside a room
bbox isn't eaten; same-type needs ≥35% mutual overlap). 264 tests.

**Before that**: AI detection accuracy pass (post-v1, June 2026) —
after a real-sheet test showed bad localization. AI detect now (1)
auto-crops to the plan region first (`_plan_crop_box`; results offset
back via `fuse.offset_fusion`), (2) overlays a labeled red coordinate
ruler on every sent image so the model reads positions instead of
estimating, (3) tiles large sheets into overlapping high-res sections
(`detail` = auto/fast/thorough; concurrent calls; tile walls supersede
whole-pass walls; obstacle pool deduped by intersection-over-self),
(4) snaps obstacle edges to CV lines, (5) rejects sheet-sized tracking
zones (>85% of frame) and rebuilds from walls' extent, and (6) fixes a
fusion bug where bbox containment deleted interior walls inside big
room obstacles (now edge-trace-only). fuse() signature changed to
`fuse(vision, cv_walls, image_w, image_h)`. 255 tests. Live-key run on
a real sheet still pending user validation.

**Before that**: AI hybrid detection + Annotate UX overhaul (post-v1,
June 2026). Three new modules under `anchorplan/cv/`: `vision_detect.py`
(provider-agnostic OpenAI-compatible vision-LLM client — ChatGPT or Grok
keys both work; env vars OPENAI_API_KEY / XAI_API_KEY /
ANCHORPLAN_VISION_*), `scale_estimate.py` (dimension-text parsing →
median m/px with outlier rejection = auto-scale), and `fuse.py` (vision
semantics snapped to CV pixel-precise lines; junk CV lines demoted;
junction welding). Annotate tab rebuilt: guided 5-step flow, AI/CV
detect into one unified review state, overlay preview PNG, obstacle
data-editor, auto-scale proposal with evidence, placeholder-zone
replacement fix. Vision config session-only via
`state.get/set_vision_config`. **57 new tests (245 total), all mocked —
a live AI run on the real blueprint still needs the user's API key.**
See HANDOFF.md → "Post-v1 — AI hybrid detection".

**Before that**: Floor-plan auto-crop (post-v1, June 2026). New
`anchorplan/cv/autocrop.py` (`detect_plan_region` → `CropBox`,
`crop_to_png`, `AutoCropParams`) finds the building footprint on a full
CAD sheet and crops away the title block / legend / schedule / notes
panels that otherwise generate junk walls + bogus OCR. Discriminator is
**stroke thickness** — heavy 'cut' walls survive a morphological-open
sweep while thin panel text/borders drop out; largest non-frame blob =
footprint. Binarization is polarity-agnostic (handles dark "blueprint"
exports). Wired into the Annotate tab as a previewable, **reversible**
step (`_render_autocrop_panel`): Detect → preview → Apply/Cancel, with
"Revert to full sheet". On the real `factory_blueprint.pdf` it cuts
detected walls 847→341. Tests: `anchorplan/tests/test_autocrop.py` (7).

**Before that**: PDF blueprint upload (post-v1, June 2026). The
Annotate-tab uploader accepts `.pdf` alongside PNG/JPEG. On upload a PDF
is rasterized to PNG up front (page 1, 200 dpi) via
`anchorplan/cv/pdf_render.py` (`render_pdf_to_png` / `pdf_page_count`,
backed by the already-present PyMuPDF dep) and the PNG is stored — so the
editor background, PIL sizing, and the CV pipeline stay unaware the
source was a PDF. Multi-page PDFs render page 1 with a UI note. Tests in
`anchorplan/tests/test_pdf_render.py` (6).

**Before that**: SiteVue brand redesign (post-v1, June 2026). Full
UI rebrand to the SiteVue AI Brand Kit: gold `#FDAF07` on black
`#111111` / charcoal `#262626`, Inter + Inter Tight type. Brand tokens
live in `anchorplan/app/theme.py` (Python, includes `inject()` CSS +
`header()`) and `anchorplan/editor/frontend/src/theme.ts` (editor) —
**keep the two in sync**. `.streamlit/config.toml` carries the base
dark theme. Canvas selection/drafts are brand gold; tracking-zone /
manual-candidate data moved to brand sky `#5A96F0`. See HANDOFF.md →
"Post-v1 — SiteVue brand redesign" for the full file list.

**Before that**: Phase 15 — the last v1 phase. Programmatic E2E
walkthrough at `samples/walkthrough.py` runs the full pipeline on the
sample blueprint: CV detection → SiteModel → preflight → optimize →
Monte Carlo → PDF → save .anchorproj. README.md and
samples/sample_walkthrough.md ship as user-facing docs.

**v1 is complete.** The full stack (backend physics → optimizer →
React editor → Streamlit app → PDF) works end-to-end. No further v1
phases; future work picks from the v1.5+ deferred list in HANDOFF.md.

**Post-15 polish fixes applied (live as of this snapshot)**:
- App `sys.path` shim in `main.py` / `demo.py` so `streamlit run` works
  from the project root without `pip install -e .`
- Annotate-tab canvas matches blueprint native dimensions (with a
  1400px cap that scales CV walls proportionally) — fixes "drawn walls
  don't align with blueprint" visual bug
- CV wall merging now collapses **side-by-side parallel duplicates**
  via `_perpendicular_distance` (Canny detects both edges of a thick
  stroke as separate Hough lines)
- `anchorplan/app/coords.py` with `site_in_meters(site)` /
  `site_in_pixels(site)` — Optimize / Results / Export tabs convert
  pixel-space editor output to meters before running physics
- **One-click "Detect everything"** in the Annotate tab — runs CV walls
  + rectangle detection (`cv/rect_detect.py`) + OCR labelling
  (`cv/labels.py`, pytesseract) + tracking-zone inference
  (`cv/tracking_zone.py`). Walls consumed by a rectangle are excluded
  from the wall list, preventing NLOS double-counting at the
  wall/obstacle overlap.
- **Bulk material assignment** panel — set all walls to material X, or
  all obstacles of type Y to material Z, in one click. Useful right
  after auto-detect to retag from generic 'metal' to the real surface.
- **OCR misreads handled** via 3× upscale + PSM 7 in `cv/labels._ocr_text`

The optimizer is fully functional via `optimize(site, hardware, materials)`.
The editor is a working Streamlit custom component that round-trips
SiteModel JSON to Python.

## Quick stats

| Metric | Value |
|---|---|
| Backend tests | **291 passing**, ~25 s runtime |
| Backend lines (Python) | **~18,500** across schema / physics / optimize / validate / feasibility / persistence / cv / learn / app / reports / samples / tests |
| Frontend lines (TS/TSX) | **~3,960** across src/{tools,components}/*.tsx + store.ts + types.ts + theme.ts |
| Editor bundle | **664 KB raw, 190 KB gzipped** |
| Last bundle hash | `index-DkSQLORd.js` |
| App entry point | `streamlit run anchorplan/app/main.py` |
| Sample blueprint | `legacy_mvp/sample_factory_blueprint.png` |

## Fast sanity check (run these to verify the snapshot)

```bash
cd /Users/kyuhyunkim/anchorplan_mvp

# Backend tests should report 291 passed.
.venv/bin/python -m pytest anchorplan/tests -q | tail -3

# Schema round-trip should print "smoke OK".
.venv/bin/python -m anchorplan.smoke

# Bundle exists. The hash in `ls` should match `index-DkSQLORd.js` (or be
# newer if someone rebuilt). If hash differs, the editor was rebuilt
# since this snapshot — update CONTEXT_SNAPSHOT.md before continuing.
ls anchorplan/editor/frontend/dist/assets/*.js | grep -v map

# Run the full app — both main.py and demo.py have a sys.path shim at
# the top so `streamlit run` works from the project root without needing
# `pip install -e .` (Streamlit adds the script's dir to sys.path but
# not the project root).
.venv/bin/streamlit run anchorplan/app/main.py

# Or the editor-only demo
.venv/bin/streamlit run anchorplan/editor/demo.py
```

## Phase ledger

```
Phase 0   Repo restructure                                    ✅
Phase 1   Schema + persistence                                ✅
Phase 2   Physics layer (link / sigma / CRLB)                 ✅
Phase 3   Candidates / grid / physics_table                   ✅
Phase 4   evaluate_layout                                     ✅
Phase 5   Greedy + local-search refinement                    ✅
Phase 6   Monte Carlo + weak-zone clustering                  ✅
Phase 7   n-1 redundancy verify + patch                       ✅
Phase 8   Feasibility pre-flight warnings                     ✅
Phase 9.1 Editor scaffolding (Vite + React + Konva)           ✅
Phase 9.2 Scale tool + Zustand store + toolbar                ✅
Phase 9.3 Geometry tools (wall + 5 polygon + 3 point)         ✅
Phase 9.4 Property panel + selection + edit/delete            ✅
Phase 9.5 Transform + vertex drag + undo/redo + endcaps       ✅
Phase 9.6 Lock / force / ban controls                         ✅
Phase 10  CV wall detection                                   ✅
Phase 11  Streamlit app shell                                 ✅
Phase 12  Interactive heatmap + sensitivity                   ✅
Phase 13  Scenario comparison UI                             (deferred to v1.5)
Phase 14  PDF report (matplotlib + ReportLab)                 ✅
Phase 15  Polish + E2E on sample blueprint                    ✅

v1 COMPLETE — see HANDOFF.md → Open questions for v1.5+ candidates.
```

## Next-phase quick reference

**v1 is done.** Resume points for a future session:

- **Use the tool**: `.venv/bin/streamlit run anchorplan/app/main.py`,
  open `samples/sample_project.anchorproj`
- **Pick a v1.5 candidate**: see `HANDOFF.md → Open questions for v1.5+`
  for the deferred-features list — top contenders are trajectory
  simulation (EKF), scenario comparison UI, multi-hardware library,
  DWG/DXF import
- **Improve real-world fidelity**: the walkthrough surfaced that the
  CRLB inner loop is conservative vs. Monte Carlo on metal-heavy
  sites. A v1.5 task: tune the σ_range formula's NLOS bias
  contribution so CRLB matches MC more tightly.

Read `samples/sample_walkthrough.md` to see what the current stack
produces on the bundled blueprint (62 anchors, 93% pass at CRLB,
PASS at MC).

Full file-by-file plan in **HANDOFF.md → Phase 14 — NEXT** section.

## Files that matter most

| Question | File |
|---|---|
| "What's the locked design?" | `HANDOFF.md` (top half) |
| "What's the plan for the next phase?" | `HANDOFF.md` (`Phase 9.6 — NEXT`) |
| "How does the optimizer entry point work?" | `anchorplan/optimize/solver.py` |
| "What's the evaluation scoring math?" | `anchorplan/optimize/evaluation.py` |
| "Where do all the schemas live?" | `anchorplan/schema/site.py` (and siblings) |
| "How does the editor talk to Python?" | `anchorplan/editor/component.py` + `frontend/src/App.tsx` |
| "Where's the main app entry point?" | `anchorplan/app/main.py` — tabs under `anchorplan/app/tabs/` |
| "Where does session state live?" | `anchorplan/app/state.py` (typed wrappers, single key prefix `anchorplan.`) |
| "Where do brand colors/fonts live?" | `anchorplan/app/theme.py` (Python) + `frontend/src/theme.ts` (editor) — keep in sync |

## Update protocol (going forward)

Whenever a phase or sub-phase completes:
1. Run the fast sanity check above
2. Update **this file**: bundle hash, line counts, phase ledger, "Where we are right now"
3. Update **HANDOFF.md**: phase status table, sub-phase status, next-phase plan
4. Both files stay short — the canonical truth is the code itself
