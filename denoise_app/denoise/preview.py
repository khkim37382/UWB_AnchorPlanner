"""Write a self-contained, static 3D viewer for a denoise result.

One HTML file with the cleaned cloud and the removed noise plus a Denoised /
Overlay / Removed switch — the same viewer the interactive upload server uses
(see :mod:`denoise_app.denoise.viewer`), with the data baked in. *Overlay* puts
the original scan back with the removed points in red, so you can see exactly
what was stripped. Three.js loads from a CDN, so opening it needs a network
connection (use the CLI's ``--serve`` to avoid file:// CORS issues).
"""
from __future__ import annotations

import json
from pathlib import Path

from .pipeline import DenoiseResult
from .viewer import IMPORTMAP, RENDER_JS, VIEWER_CSS, payload_from_result


def write_preview(result: DenoiseResult, path: str | Path) -> Path:
    path = Path(path)
    payload = payload_from_result(result)
    html = (
        _HTML.replace("__CSS__", VIEWER_CSS)
        .replace("__IMPORTMAP__", IMPORTMAP)
        .replace("__RENDER_JS__", RENDER_JS)
        .replace("__DATA__", json.dumps(payload))
    )
    path.write_text(html)
    return path


_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Point-cloud denoise</title>
<style>__CSS__</style>
__IMPORTMAP__
</head>
<body>
<div id="app" style="position:fixed; inset:0;"></div>
<script type="module">
__RENDER_JS__
renderDenoise(__DATA__, document.getElementById("app"));
</script>
</body>
</html>
"""
