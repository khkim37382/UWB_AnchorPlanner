# AnchorPlan — Annotation Ground Rules

These are the rules for labeling blueprints in the training workbench
(`anchorplan/training/app.py`). They define what the **initial, hand-corrected
models** are taught, so the auto-detector is tuned to follow them and the
sidebar shows a short version while you annotate. The model only ever gets
as good as these labels are consistent — when in doubt, follow the rule, not
the picture.

The whole vocabulary is two things: **walls** and **obstacles**.

---

## 1. Walls

### 1.1 Longest straight line — don't fragment
Draw each wall as the **longest straight line possible**. One continuous
segment per physical wall, **bridging the small gaps at door openings** —
not a separate fragment for each bay, room divider, or doorway.

- A long perimeter wall broken by three doors is **one** wall line, drawn
  straight through the openings.
- Room dividers meeting that wall don't break it; they're their own
  (perpendicular) wall lines.

*Auto-detector:* `merge_collinear_runs` (in `cv/wall_detect.py`) fuses
collinear solid fragments into one line, bridging gaps up to ~10% of the
sheet's long side. It runs **after** the solid-ink filter (a bridged line
crosses an inkless doorway and would otherwise fail the coverage check).

### 1.2 Solid lines only
Only **solid** lines are eligible — as walls *or* obstacles. **Dashed /
dotted / dash-dot** linework is never annotated:

- centerlines and grid lines (dash-dot)
- crane coverage envelopes
- dashed zone / staging outlines (e.g. a dashed "WIP STAGING" box)

*Auto-detector:* `filter_solid_walls` samples ink coverage along each
candidate and rejects gappy (dashed) strokes (coverage < 0.9).

### 1.3 No incredibly small fragments
A wall is a real, substantial line. **Tiny stray pieces are detection
mistakes, not walls** — if you see an incredibly small wall fragment,
it's a sign something went wrong, not a real feature. After bridging
(rule 1.1), anything still extremely short is noise.

*Auto-detector:* `drop_short_walls` removes segments under ~3% of the
sheet diagonal, run **last** in the cascade (after bridging, so a short
piece that's part of a longer wall has already been merged in). On a
clean CAD sheet the split is sharp: noise sits under ~3% of the
diagonal, real walls above ~5%.

---

## 2. Walls vs. obstacles — read the label

When a closed shape has a printed label, the **word decides** whether its
boundary is walls (a room) or an obstacle (equipment / storage).

### 2.1 Room labels → boundary stays WALLS
Enclosed, walled spaces people enter / building structure:

> RECEPTION & LOBBY · OPEN OFFICE · CONFERENCE · RESTROOMS · BREAK RM. ·
> LOCKERS · (also: offices, labs, electrical rooms, an enclosed storage *room*)

The four boundary lines remain walls.

### 2.2 Equipment / process labels → boundary is an OBSTACLE
Production equipment or a process cell, including ones tagged with an
equipment ID:

> ASSEMBLY LINE 1 / AL-01 · ASSEMBLY LINE 2 / AL-02 · IMM-1 / INJ. MOULDING ·
> CNC-04 · presses, lathes, conveyors, ovens, packaging stations

The boundary becomes a single obstacle polygon; those lines stop counting
as walls.

### 2.3 Repeated boxes with an outside label → OBSTACLES
A **group of same-shaped boxes** with the name written *outside* the set
(not inside any one box) is storage racking — always obstacles:

> PALLET RACKING (TYP.) · RAW MATERIAL STORAGE · FINISHED GOODS

Even with no text inside any individual box, assume the whole group is an
obstacle (racking rows).

*Auto-detector:* `_group_repeated_rects` (in `training/logic.py`) detects
≥3 same-shaped nearby rectangles and forces them to obstacles regardless of
label. The room-vs-equipment text call lives in `cv/label_llm.py`, with an
offline keyword fallback in `cv/labels.py`.

---

## 3. Quick decision flow

1. Is the line **solid**? No → skip it entirely (rule 1.2).
2. Drawing a wall? Extend it to the **longest straight line**, through doors
   (rule 1.1).
3. Closed shape with a label?
   - Room word → **walls** (2.1)
   - Equipment / process word or ID → **obstacle** (2.2)
4. A cluster of identical boxes with a name beside them → **obstacles** (2.3).

---

## 4. Workflow reminder

Correct the auto-annotation, hit **💾 Save annotations**, then **ask Claude
in the terminal to retrain**. Training is not launched from the app. After
Claude retrains, hit **🔁 Re-detect** to see what the model learned, then
**⏭ Next sheet**.
