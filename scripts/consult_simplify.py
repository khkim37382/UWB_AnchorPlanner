"""One-off consult: ask GPT and Grok how to fix the simplify pass.

Reads OPENAI_API_KEY / XAI_API_KEY from the environment or a project
.env file, sends both models the same problem statement plus the failed
render screenshot, prints both answers. Not part of the app.

Usage: .venv/bin/python scripts/consult_simplify.py [screenshot.png]
"""
from __future__ import annotations

import base64
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from anchorplan.cv.vision_detect import VisionConfig, _post_chat  # noqa: E402

QUESTION = """\
You are advising on a computer-vision pipeline for an indoor-positioning
planning tool. Input: rasterized CAD general-arrangement sheets (PNG from
PDF, ~200 dpi). Goal: a preprocessing pass that re-renders the sheet as
clean structural linework (walls, partitions, columns, fixed equipment)
with annotation noise removed (dimension strings/lines, leader arrows,
hatching, centerlines, grid bubbles, text), WITHOUT moving any surviving
stroke — detected geometry must map 1:1 back to source pixels, so
generative redrawing is not acceptable.

Current approach: Otsu binarize -> morphological open at a stroke-width
threshold (keep strokes >= N px thick) -> drop small connected
components -> composite back onto white.

Observed failure (screenshot attached): on a real sheet only the
exterior wall is drawn heavy; ALL interior partitions, rooms and
equipment outlines are thin — same weight as the annotation. The
thickness-only discriminator therefore keeps just the building outline
and (ironically) the bold scale-bar dashes and north arrow, and erases
every interior wall. Thickness alone clearly cannot separate structure
from annotation on sheets like this.

Constraints: classical CV only (OpenCV/numpy, optionally tesseract for
text), deterministic, must preserve pixel positions exactly, runs in a
few seconds on a ~4000x3000 image. The output feeds (a) a Hough-based
wall detector and (b) a vision LLM that still needs dimension text
legible in a second 'softened' variant.

Question: what discriminators and pipeline would you use instead of (or
in addition to) stroke thickness to robustly separate structural
linework from annotation on architectural sheets? Be concrete and
implementable: name the OpenCV primitives, the order of operations, and
the failure modes you'd expect. Prioritize the 2-3 changes with the
best accuracy-per-effort."""


def _consult(provider: str, model: str, image_b64: str | None) -> str:
    key = os.environ.get(
        "OPENAI_API_KEY" if provider == "openai" else "XAI_API_KEY", ""
    )
    if not key:
        return f"[skipped — no {provider} key]"
    cfg = VisionConfig(provider=provider, api_key=key, model=model).resolved()
    content: list[dict] = [{"type": "text", "text": QUESTION}]
    if image_b64:
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{image_b64}"},
            }
        )
    return _post_chat(cfg, [{"role": "user", "content": content}])


def main() -> None:
    env_file = Path(__file__).resolve().parents[1] / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                os.environ.setdefault(k.strip(), v.strip().strip("'\""))

    image_b64 = None
    if len(sys.argv) > 1 and Path(sys.argv[1]).exists():
        image_b64 = base64.b64encode(Path(sys.argv[1]).read_bytes()).decode()

    targets = [("openai", "gpt-4o"), ("xai", "grok-4")]
    with ThreadPoolExecutor(max_workers=2) as ex:
        futures = {
            name: ex.submit(_consult, name, model, image_b64)
            for name, model in targets
        }
    for name, fut in futures.items():
        print(f"\n{'=' * 30} {name.upper()} {'=' * 30}\n")
        try:
            print(fut.result())
        except Exception as e:
            print(f"[failed: {e}]")


if __name__ == "__main__":
    main()
