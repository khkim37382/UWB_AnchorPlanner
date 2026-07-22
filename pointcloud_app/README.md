# AnchorPlan 3D — point-cloud planner

A **separate** app (sibling to `web/` + `anchorplan/api/`) that plans UWB anchor
placements directly on a 3D point cloud, with the whole workflow in 3D. It does
**not** touch the blueprint app — it only *reuses the placement algorithm*.

## What's different vs. the blueprint app

| | Blueprint app (`web/` + `anchorplan/api`) | This app (`pointcloud_app/`) |
|---|---|---|
| Input | PDF/PNG floor plan + manual scale | `.las` / `.laz` 3D scan |
| Geometry | Hand/auto-drawn 2D walls + obstacles | **Voxel occupancy grid** from the raw cloud — no wall vectorization |
| Line-of-sight | 2D segment intersection (`traverse_path`) | **3D ray-march** through the voxels |
| Antenna | omni / pattern from the 2D antenna lib | **DWM3000 vertical-monopole toroid in 3D** (datasheet Rev B) — null straight up/down |
| Coverage target | 2D grid at tag height | **Floor plane at tag height** — where tags ride (a full vertical volume is opt-in). LOS still uses the synthesized roof + true 3D ray-march. |
| Mounts | wall/ceiling candidates from drawn geometry | candidates auto-derived from scanned vertical surfaces + roof |
| UI | 2D Konva editor | 3D scene (react-three-fiber) |

## What's the same — the algorithm

The optimizer is the blueprint one, reused **verbatim**. `pc3d` builds a
`PhysicsTable` (the same `(C,P)` arrays) from voxel LOS + the identical
FSPL→SNR→σ link budget, then calls `anchorplan.optimize`'s `greedy_construct` →
`local_search` → `patch_for_redundancy` and `evaluate_layout` unchanged. The
only swap is the geometry layer that fills the table. See
`backend/pc3d/__init__.py`.

### Adaptive coarse → fine (how a run stays fast)

A run's cost is dominated by greedy construction, which is roughly
`O(anchors × candidates × grid_points)` — a fine grid is expensive twice over
(more points per scoring pass *and* more anchors to place). `optimize_3d_adaptive`
solves a **coarse** grid first (cheap), then refines the grid step by step,
**warm-starting** each finer level with the anchors already chosen. Warm-start
reuses the optimizer's own seam — greedy seeds its selection from
`site.constraints.forced_candidate_ids`, so we just carry the previous level's
anchors forward through that field. The finer levels mostly *validate* and patch
the few gaps a coarser grid couldn't see. The final layout is always verified at
the finest grid. On the bundled office scan this is **~9× faster** than solving
the fine grid from scratch, for the same coverage.

## Layout

```
pointcloud_app/
  backend/
    main.py              FastAPI app (port 8001)
    pc3d/
      ingest.py          .las → leveled/squared/recentred cloud (reuses anchorplan.cv.pointcloud helpers)
      voxel.py           occupancy grid + roof synthesis + vectorized 3D ray-march LOS
      candidates3d.py    mount candidates from vertical surfaces + ceiling
      volume.py          3D coverage-volume grid points
      physics3d.py       build PhysicsTable from voxel LOS (blueprint link budget)
      optimize3d.py      greedy → refine → n-1 redundancy (reused blueprint stages)
      site3d.py          minimal SiteModel carrying settings/cost/constraints
      scene.py           serialization for the viewer
    tests/test_pc3d.py
  frontend/              React + Vite + Tailwind + three.js (react-three-fiber), port 5174
```

## Run it

```bash
# backend (from repo root)
.venv/bin/uvicorn pointcloud_app.backend.main:app --reload --port 8001

# frontend
cd pointcloud_app/frontend && npm install && npm run dev   # → http://localhost:5174
```

Open http://localhost:5174, upload `cad_exports/office.las`, then **Run
optimization**. Anchors (blue = wall, gold = ceiling) and the coverage volume
(green = covered, red = not) render in the 3D scene.

## The DWM3000 RF model

The link budget and ranging σ are the blueprint's, fed the official **Qorvo
DWM3000 Data Sheet (Rev B, May 2021)** numbers:

- **TX power = −14.3 dBm**, which is the −41.3 dBm/MHz FCC/ETSI regulatory PSD
  mask integrated over the 500 MHz channel, measured over the air as **EIRP** —
  so it already includes the antenna's peak gain.
- **Channels**: 5 (6489.6 MHz, default) and 9 (7987.2 MHz), selectable per run.
- **Antenna**: the DWM3000 integrates a *vertically-polarised ceramic monopole*.
  Its 3D pattern is a **toroid** — omnidirectional in azimuth, peak gain at the
  horizon, deep nulls straight up/down the antenna axis. We model the
  co-polarised case (anchor + tag upright) as a relative gain `cos²(elevation)`
  applied on the anchor side under the EIRP cap (adding gain on top would
  double-count). The visible consequence: a ceiling anchor hung axis-vertical
  points its null at the floor directly below it, so wall/horizon geometry is
  favoured. `antenna_model="omni"` reverts to the earlier isotropic 0 dB.

A *raw occupancy voxel grid carries no material labels*, so per-voxel materials
(like the 2D walls) aren't possible. Instead you pick **one representative wall
material** from the shared DB (`wall_material`): every metre of solid a ray
crosses then behaves like it — both the attenuation (`nlos_excess_loss_db`
converted to per-metre via a nominal wall thickness) and the **NLOS range bias**
the 2D model accumulates per wall. `generic` keeps a plain geometric occlusion
(`atten_db_per_m`, default 16) with no bias. Hard blockers (concrete, metal) also
set a `hard_block_m` so a link dies at ~one wall of that material. Defaults and
the `monopole_gain_rel_db` / `rf_params_for_material` helpers live in
`pc3d/physics3d.py`.

## Tuning the physics

Each metre of solid a ray crosses adds `atten_db_per_m` of excess loss (set by
`wall_material`, or passed directly), and a link is hard-blocked past
`hard_block_m` of solid.

### What "coverage" means here

Coverage is scored on a **single horizontal plane at tag height** (`floor + 1.2 m`
by default), not a vertical volume — UWB tags ride near the floor (people, carts,
assets), so that's the surface that has to be covered, exactly like the 2D
blueprint planner. Scoring the full volume penalised ceiling-height points no tag
occupies *and* multiplied the grid-point count (greedy cost scales with points).
Pass `coverage_volume=true` to restore the vertical sweep. Anchors are still 3D
(wall + ceiling mounts) and LOS is still a true 3D ray-march — only the *targets*
collapse to the floor plane.

`/api/optimize` runs the adaptive solver by default and drives toward **100%
coverage** under `coverage_mode="full_pass"`. By default every floor-plane point
must meet the full spec: ≥`required_detectable` (4) detectable / ≥`required_los`
(3) line-of-sight, GDOP ≤ 4, angular spread, and the accuracy targets. It exposes:

- `effort` — `fast` / `balanced` / `thorough`, the speed⇄coverage dial. It sets
  candidate density (spacing + mount heights). Denser candidates give greedy more
  positions from which a walled-off interior point can get its required
  lines-of-sight, so coverage climbs — but greedy slows roughly linearly in
  candidate count.
- `channel` (5 / 9), `antenna_model` (`monopole` / `omni`), `wall_material`
  (a material id or `generic`) — the DWM3000 RF model above.
- `required_los`, `required_detectable` — the coverage rule. The default 3-LOS
  floor gives an unambiguous, NLOS-robust 2D fix; relaxing it raises coverage but
  accepts ambiguity-prone two-anchor positioning (`required_los` is clamped to
  `required_detectable`).
- `max_anchors`, `min_separation_m`, `refine`, `coarse_xy_m`, `fine_xy_m`,
  `coverage_target_pct`, `coverage_mode`, `coverage_volume`, `atten_db_per_m`,
  `hard_block_m`.
- `adaptive=false` falls back to a single pass on the upload-time grid.

100% full-spec coverage is often *geometry-bound*, not algorithm-bound: in a
walled space some interior floor points physically cannot see 3 clear anchors no
matter how many you add. On the bundled office scan the ground plane reaches
~79% at `balanced` (~12 s) and ~94% at `thorough` (~66 s), always 0% outage —
the residual is a handful of deeply-walled spots that lack the required three
lines-of-sight. Notably the **antenna pattern doesn't move this headline**:
at indoor ranges the DWM3000 link is strong enough (~22 dB SNR at 5 m) that even
a near-null overhead link stays *detectable*, so the monopole model degrades
ranging accuracy rather than flipping pass/fail — and this scan is LOS-count
bound (GDOP/accuracy already pass 100%). The lever that *does* move it is the
LOS rule: dropping `required_los` 3→2 lifts office.las ~79% → ~89%. The result
reports the coverage actually reached, the coarse→fine trace, and flags when the
shortfall is line-of-sight (vs. accuracy).
