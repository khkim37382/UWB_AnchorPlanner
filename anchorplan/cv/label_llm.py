"""LLM classification of OCR'd region labels: room or machine?

The geometry pipeline finds enclosed rectangles and OCR reads the text
printed inside them ("QC LAB", "CNC-04", "PALLET RACKING"). Deciding
what that text *means* is a language problem, not a vision problem — so
it goes to a TEXT-ONLY chat call (no image, costs a fraction of a cent
for a whole sheet's labels in one batch) instead of the keyword table
in `labels.py`, which only knows nine English words.

The verdict drives geometry: a **room** keeps its boundary as walls; a
**machine / rack** becomes an obstacle and surrenders its boundary
lines. Degrades safely — no key, network failure, or junk response all
return {} and the caller falls back to the keyword classifier.
"""
from __future__ import annotations

import json

from anchorplan.cv.vision_detect import (
    VisionConfig,
    VisionUnavailable,
    _extract_json,
    _post_chat,
    config_from_env,
)

_CATEGORIES = {"room", "machine", "rack", "column", "obstacle", "unknown"}

_PROMPT = """You are reading text labels OCR'd from an industrial floor plan \
(factory / warehouse / office). Classify each label. The verdict decides \
geometry: a "room" keeps its boundary lines as WALLS; everything else \
(machine / rack / column / obstacle) becomes an OBSTACLE and its boundary \
lines stop being walls.

- "room": an enclosed walled space people enter and that defines building \
structure — office, open office, conference, restrooms, break room, lockers, \
reception / lobby, lab, electrical room, an enclosed storage ROOM. \
Examples: "RECEPTION & LOBBY", "OPEN OFFICE", "CONFERENCE", "RESTROOMS", \
"BREAK RM.", "LOCKERS".
- "machine": production equipment or a process cell, including ones tagged \
with an equipment ID. Examples: "ASSEMBLY LINE 1" / "AL-01", "ASSEMBLY \
LINE 2", "IMM-1", "INJ. MOULDING", "CNC-04", press, lathe, conveyor, oven, \
packaging station.
- "rack": storage racking / shelving / pallet racking, and bulk \
material-flow areas laid out as racking rows rather than enclosed rooms — \
e.g. "PALLET RACKING", "RAW MATERIAL STORAGE", "FINISHED GOODS", "WIP \
STAGING". (Distinguish from an enclosed "storage room", which is a room.)
- "column": a structural column / pillar label.
- "obstacle": clearly a physical object but none of the above.
- "unknown": not a thing on the floor (sheet notes, dimensions like "CLEAR \
HEIGHT 9.0 m", gibberish OCR noise).

OCR text is noisy — infer through misread characters (e.g. "0FF1CE" is an \
office). Return ONLY a JSON object mapping each input label verbatim to its \
category, e.g. {"CONFERENCE": "room", "IMM-1": "machine", "PALLET RACKING": \
"rack"}.

Labels: %s"""


def classify_labels_llm(
    labels: list[str], cfg: VisionConfig | None = None
) -> dict[str, str]:
    """One batched text-only chat call → {label: category}.

    Returns {} when there's nothing to ask, no usable key, or the call /
    parse fails — callers always need a non-LLM fallback anyway.
    """
    todo = [t.strip() for t in labels if t and t.strip()]
    if not todo:
        return {}
    c = (cfg or config_from_env()).resolved()
    if not c.is_ready:
        return {}
    try:
        content = _post_chat(
            c,
            [{"role": "user", "content": _PROMPT % json.dumps(todo)}],
            max_tokens=1024,
        )
        raw = _extract_json(content)
    except (VisionUnavailable, ValueError, json.JSONDecodeError):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        if isinstance(k, str) and isinstance(v, str) and v.lower() in _CATEGORIES:
            out[k] = v.lower()
    return out
