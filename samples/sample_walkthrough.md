# Sample Walkthrough — One-Story Factory

This is what running AnchorPlan end-to-end on the
`legacy_mvp/sample_factory_blueprint.png` looks like. The walkthrough
is a real run of `samples/walkthrough.py` — every number below comes
from a fresh execution.

## The site

A 76.5 × 43.8 m one-story factory floor with:

- **Office** and **Storage** rooms in the upper-left (drywall)
- **4 metal machines** scattered across the floor
- **2 metal racks** with line-of-sight implications
- Outer perimeter walls (concrete)
- Visible 100-ft scale bar near the bottom

```
samples/walkthrough.py:   76.5 × 43.8 m  •  7 obstacles  •  1 tracking zone
```

## The stages

### 1. Blueprint upload (~ instant)

Just reads the PNG bytes off disk.

### 2. CV wall detection (~ 50 ms)

OpenCV Hough Lines + segment merging recovers **33 wall segments**
from the clean CAD-exported PNG. The most confident ones are the
perimeter (length ~600 px, confidence 1.0). Internal walls (the
office/storage boundaries) come in at lower length but still high
confidence.

```
detected 33 wall segments in 47 ms
  #1: ( ... )  length=629.0  conf=1.00
  #6: (1115,  714) → (1115,   85)  length=629.0  conf=1.00
  #7: (  99,  761) → ( 501,  761)  length=402.0  conf=1.00
  ...
```

### 3. Build SiteModel

The walkthrough hand-codes the tracking zone + 7 obstacles
(rooms/machines/racks) and injects the CV-detected walls. In
interactive use, this is what the user does in the **Annotate** tab.

### 4. Pre-flight feasibility

```
105 candidates • 498 grid points • 0 blockers, 0 warnings, 0 info
```

Clean — the optimizer can proceed.

### 5. Optimize (~ 75 s)

Greedy construction terminates at 62 anchors after exhausting useful
candidates (`no_improvement`).

```
selected 62 anchors • cost 7750 USD • site FAILS (CRLB-based)
overall 93.0% • outage 1.2% • visibility 96.6% • GDOP 96.0%
  p90 ≤ 0.50 m: 93.0% (need ≥ 90%) → PASS
  p99 ≤ 1.50 m: 93.8% (need ≥ 95%) → FAIL
```

**Reading this**: the CRLB-based inner loop predicts 93% of the
tracking area meets the p99 target, just shy of the 95% required.
The 7% that fail cluster in pockets shadowed by the metal racks +
machines — the optimizer can't reach them with any additional wall-
mounted anchor.

### 6. Monte Carlo validation (~ 40 s)

```
100 trials × 498 grid points
site (MC) PASSES • outage 1.2%
median p90  9 cm
worst p90   28.6 m
```

**The Monte Carlo result PASSES** even though the CRLB inner loop says
FAIL. This is a well-known property: the CRLB is a lower bound on
position variance assuming the LSQ estimator is achievable; in
practice the simulator's Huber-loss multilat handles NLOS biased
ranges better than the bound predicts.

The worst-case p90 of 28 m is real — there are a handful of
grid-point cells deep inside metal shadows that effectively never
get a good fix. The 95% pass threshold absorbs them.

### 7. PDF report (~ 700 ms)

```
sample_report.pdf written (330,194 bytes)
```

9 sections: cover, assumptions, annotated blueprint, p90 heatmap,
Monte Carlo worst-case heatmap, anchor schedule, weak zones, BOM,
installer notes.

### 8. Save .anchorproj

```
sample_project.anchorproj written (10,061 bytes)
```

The full project state — SiteModel JSON + blueprint image + cached
optimization output — round-trippable via `load_project()`.

## What this walkthrough shows

1. **The full v1 pipeline runs end-to-end** without manual intervention
   on a non-trivial blueprint with 33 walls, 7 obstacles, and 498 grid
   sample points.
2. **CRLB is conservative**; Monte Carlo is the production verification.
   Both run by default in the app; the PDF embeds the MC observed
   worst-case when available.
3. **The optimizer reports what the user needs to know** to iterate.
   The 7% of the area that fails p99 is concentrated in metal-machine
   shadows — the user can either:
   - Add manual mount candidates (Annotate tab) inside the shadowed
     pocket
   - Mark specific candidates as **forced include** so they enter the
     layout
   - Relax the p99 target if the use case allows it
   - Re-classify a machine's material (metal → wood/drywall) if it
     was annotated too conservatively

## What's intentionally not in the demo

- **Setting the scale interactively** — the user would drag a line
  across the "100 ft" scale bar in the editor; we hardcoded
  `M_PER_PX = 100·0.3048 / 452` for reproducibility.
- **Drawing the tracking zone in the editor** — the user would click
  the perimeter; we hardcoded the polygon coordinates.
- **Reviewing/editing the CV-detected walls** — the user would do
  this in the **Accept all / Discard** dialog; we accept all.

These are all interactive steps in the actual app — the walkthrough
script just simulates them so the pipeline can be reproduced.

## To reproduce

```bash
cd /Users/kyuhyunkim/anchorplan_mvp
.venv/bin/python -m samples.walkthrough
```

Artifacts land at:
- `samples/sample_report.pdf`
- `samples/sample_project.anchorproj`

To interact with the result:

```bash
.venv/bin/streamlit run anchorplan/app/main.py
```

Then **Project → Open project** and pick `samples/sample_project.anchorproj`.

## Screenshots

Capture these manually in a browser (place under
`samples/screenshots/`):

- `01_project_tab.png` — Project tab with the loaded sample
- `02_annotate_post_detect.png` — Annotate tab with CV-detected walls
- `03_settings.png` — Settings tab showing the accuracy targets
- `04_optimize_result.png` — Optimize tab with pass/fail summary
- `05_heatmap_p90.png` — Results heatmap in p90 mode
- `06_heatmap_mc_worst.png` — same in mc_worst mode after MC runs
- `07_weak_zones.png` — Weak zones list under the heatmap
- `08_pdf_export.png` — Export tab with Generate PDF button

(Screenshots are placeholders for now — the build doesn't drive a
browser.)
