# AnchorPlan MVP

A prototype blueprint-to-UWB-anchor planner.

This app lets you:
1. Upload a factory blueprint image or PDF.
2. Set the real-world scale from blueprint pixels to feet/meters.
3. Draw the tracking area.
4. Draw walls/obstacles.
5. Generate candidate anchor locations along the tracking boundary.
6. Optimize for the smallest anchor set that provides coverage.
7. Export anchor placement instructions.

## Install

```bash
cd anchorplan_mvp
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

## MVP assumptions

- One-story facility.
- 2D tracking region.
- Anchors mounted at a fixed height, e.g. 10 ft.
- Tags are assumed to move inside the drawn tracking area.
- Walls/obstacles are treated as line-of-sight blockers.
- The optimizer tries to give each sampled floor point visibility to at least N anchors.
- Accuracy is approximated using geometry, not real RF multipath.

## Suggested workflow

1. Upload a blueprint.
2. Click/draw a known scale line on the blueprint, or enter two pixel points manually.
3. Draw the main tracking polygon.
4. Draw obstacle polygons over walls, machinery, racks, offices, etc.
5. Run optimization.
6. Review anchor dots and the exported placement table.

## Good first demo

Use the included `sample_factory_blueprint.png` if you do not have a real blueprint yet.

## Research extension ideas

- Replace simple line-of-sight blocking with probabilistic NLOS penalties.
- Add GDOP scoring more aggressively.
- Add calibration from real UWB measurements.
- Add candidate anchors on columns and user-marked mounting zones.
- Compare optimized placement against corner placement and uniform wall spacing.
