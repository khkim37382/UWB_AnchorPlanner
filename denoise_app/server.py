"""Interactive upload server: denoise a point cloud from the browser.

Serves a single page where you drop or browse a ``.las`` / ``.laz`` / ``.ply``
file; the bytes are POSTed to ``/api/denoise``, run through the same pipeline as
the CLI,
and the result is rendered in the shared 3D viewer (Denoised / Overlay / Removed)
with buttons to download the cleaned cloud and the removed noise.

Bound to 127.0.0.1 only — this accepts file uploads, so it is deliberately not
exposed to the network. Stdlib only; no web framework.
"""
from __future__ import annotations

import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .denoise import DenoiseParams, run
from .denoise.io import las_bytes
from .denoise.viewer import IMPORTMAP, RENDER_JS, VIEWER_CSS, payload_from_result

MAX_UPLOAD_BYTES = 2_000_000_000  # 2 GB guard against runaway uploads


def _float(qs: dict, key: str, default: float) -> float:
    try:
        return float(qs[key][0])
    except (KeyError, ValueError, IndexError):
        return default


def _int(qs: dict, key: str, default: int) -> int:
    try:
        return int(qs[key][0])
    except (KeyError, ValueError, IndexError):
        return default


def _bool(qs: dict, key: str, default: bool) -> bool:
    try:
        return qs[key][0] not in ("0", "false", "off", "")
    except (KeyError, IndexError):
        return default


class _State:
    """Holds the most recent result so the download endpoints can serve it."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.result = None


class _Handler(BaseHTTPRequestHandler):
    server_version = "denoise/1.0"
    state: _State  # injected on the server instance's handler
    page: bytes

    # --- helpers -----------------------------------------------------------
    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code: int, obj: dict) -> None:
        self._send(code, json.dumps(obj).encode(), "application/json")

    def log_message(self, fmt: str, *args) -> None:  # concise, one line
        print(f"  {self.command} {self.path.split('?')[0]} → {args[1] if len(args) > 1 else ''}", flush=True)

    # --- routes ------------------------------------------------------------
    def do_GET(self) -> None:
        route = urlparse(self.path).path
        if route in ("/", "/index.html"):
            self._send(200, self.page, "text/html; charset=utf-8")
        elif route == "/api/clean.las":
            self._send_las(clean=True)
        elif route == "/api/removed.las":
            self._send_las(clean=False)
        else:
            self._json(404, {"error": "not found"})

    def do_HEAD(self) -> None:
        self.do_GET()

    def _send_las(self, clean: bool) -> None:
        with self.state.lock:
            result = self.state.result
        if result is None:
            self._json(404, {"error": "nothing denoised yet"})
            return
        if clean:
            data = las_bytes(result.clean_xyz, result.clean_intensity)
            name = "clean_cloud.las"
        else:
            data = las_bytes(result.removed_xyz)
            name = "removed_noise.las"
        self._send(200, data, "application/octet-stream",
                   {"Content-Disposition": f'attachment; filename="{name}"'})

    def do_POST(self) -> None:
        route = urlparse(self.path).path
        if route != "/api/denoise":
            self._json(404, {"error": "not found"})
            return

        length = int(self.headers.get("Content-Length", 0))
        if length <= 0:
            self._json(400, {"error": "empty upload — no file received"})
            return
        if length > MAX_UPLOAD_BYTES:
            self._json(413, {"error": "file too large"})
            return

        data = bytearray()
        remaining = length
        while remaining > 0:
            chunk = self.rfile.read(min(remaining, 1 << 20))
            if not chunk:
                break
            data.extend(chunk)
            remaining -= len(chunk)

        qs = parse_qs(urlparse(self.path).query)
        params = DenoiseParams(
            k=_int(qs, "k", 6),
            std_ratio=_float(qs, "std", 1.5),
            radius=(_float(qs, "radius", 0.0) or None),
            min_neighbors=_int(qs, "min_neighbors", 0),
            protect_floor=_bool(qs, "floor", True),
            floor_tol=_float(qs, "floor_tol", 0.08),
            protect_ceiling=_bool(qs, "ceiling", True),
            ceiling_tol=_float(qs, "ceiling_tol", 0.08),
        )

        try:
            result = run(bytes(data), params)
        except Exception as exc:  # bad file, empty cloud, decode error…
            self._json(400, {"error": f"{type(exc).__name__}: {exc}"})
            return

        with self.state.lock:
            self.state.result = result
        parts = []
        if result.n_floor:
            parts.append(f"{result.n_floor:,} floor")
        if result.n_ceiling:
            parts.append(f"{result.n_ceiling:,} ceiling")
        protect_note = f", {' + '.join(parts)} protected" if parts else ""
        print(
            f"  denoised {result.n_raw:,} pts → removed {result.n_removed:,} "
            f"({result.removed_pct:.1f}%), {result.n_clean:,} kept{protect_note}",
            flush=True,
        )
        self._json(200, payload_from_result(result))


def _page_html() -> str:
    return (
        _APP_HTML.replace("__CSS__", VIEWER_CSS + _APP_CSS)
        .replace("__IMPORTMAP__", IMPORTMAP)
        .replace("__RENDER_JS__", RENDER_JS)
        .replace("__UPLOADER_JS__", _UPLOADER_JS)
    )


def serve_upload(port: int = 0, host: str = "127.0.0.1", open_browser: bool = True) -> None:
    """Serve the interactive upload app on ``host:port`` (0 = OS-chosen free port)."""
    ThreadingHTTPServer.allow_reuse_address = True
    _Handler.state = _State()
    _Handler.page = _page_html().encode()

    with ThreadingHTTPServer((host, port), _Handler) as httpd:
        port = httpd.server_address[1]
        url = f"http://{host}:{port}/"
        print(f"Point-cloud denoise — upload app at {url}  (Ctrl+C to stop)", flush=True)
        print("  Drop a .las / .laz / .ply file in the browser to denoise it.", flush=True)
        if open_browser:
            try:
                webbrowser.open(url)
            except Exception:
                pass
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.")


_APP_CSS = r"""
  #uploader { position:fixed; inset:0; z-index:10; display:flex; align-items:center; justify-content:center;
    padding:24px; background:radial-gradient(circle at 50% 38%, #10171d, #0b0f12); }
  .card { width:100%; max-width:452px; }
  .card h1 { font-size:20px; margin:0 0 6px; font-weight:600; letter-spacing:-0.02em; }
  .card .lead { color:var(--muted); font-size:13px; margin:0 0 22px; line-height:1.55; }
  #drop { border:1.5px dashed var(--line); border-radius:14px; padding:34px 24px; text-align:center;
    cursor:pointer; transition:all .15s ease; background:color-mix(in srgb, var(--panel) 55%, transparent); }
  #drop:hover, #drop.hot { border-color:var(--accent); background:color-mix(in srgb, var(--accent) 8%, transparent); }
  #drop.busy { pointer-events:none; opacity:.65; }
  #drop .ico { color:var(--muted); transition:color .15s ease; }
  #drop:hover .ico, #drop.hot .ico { color:var(--accent); }
  #drop .big { font-size:14px; font-weight:500; margin-top:10px; }
  #drop .small { font-size:12px; color:var(--muted); margin-top:6px; }
  #drop .browse { color:var(--accent); text-decoration:underline; }
  .params { display:flex; gap:12px; margin:18px 0 2px; }
  .param { flex:1; }
  .param > label { display:block; font-size:11px; color:var(--muted); margin-bottom:5px; }
  .param input { width:100%; background:var(--panel); border:1px solid var(--line); border-radius:8px;
    color:var(--fg); padding:8px 10px; font:inherit; font-size:13px; font-variant-numeric:tabular-nums; }
  .param input:focus-visible { outline:2px solid var(--accent); outline-offset:1px; border-color:var(--accent); }
  .paramhint { font-size:11px; color:var(--muted); margin:9px 0 0; line-height:1.5; }
  .check { display:flex; gap:10px; align-items:flex-start; margin:16px 0 0; cursor:pointer; }
  .check input { margin:1px 0 0; width:15px; height:15px; accent-color:var(--accent); cursor:pointer; flex:none; }
  .check input:focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
  .check .lbl { font-size:12.5px; color:var(--fg); }
  .check .lbl small { display:block; color:var(--muted); font-size:11px; margin-top:2px; line-height:1.45; }
  .status { min-height:20px; margin-top:16px; font-size:12.5px; line-height:1.5; }
  .status.busy { color:var(--accent); }
  .status.err { color:var(--danger); }
"""

_UPLOADER_JS = r"""
const viewer = document.getElementById("viewer");
const uploader = document.getElementById("uploader");
const drop = document.getElementById("drop");
const fileInput = document.getElementById("file");
const kIn = document.getElementById("k");
const stdIn = document.getElementById("std");
const floorIn = document.getElementById("floor");
const ceilingIn = document.getElementById("ceiling");
const statusEl = document.getElementById("status");
let handle = null;

function setStatus(msg, kind) { statusEl.textContent = msg || ""; statusEl.className = "status " + (kind || ""); }
function showUploader() {
  if (handle) { handle.dispose(); handle = null; }
  uploader.style.display = "flex";
  drop.classList.remove("busy");
  fileInput.value = "";
  setStatus("");
}

async function denoiseFile(file) {
  const name = file.name.toLowerCase();
  if (!/\.(las|laz|ply)$/.test(name)) {
    setStatus("Please choose a .las, .laz or .ply file.", "err");
    return;
  }
  drop.classList.add("busy");
  setStatus(`Denoising ${file.name} (${(file.size / 1e6).toFixed(1)} MB)… this can take a few seconds.`, "busy");
  try {
    const buf = await file.arrayBuffer();
    const q = new URLSearchParams({
      k: kIn.value || "6", std: stdIn.value || "1.5",
      floor: floorIn.checked ? "1" : "0", ceiling: ceilingIn.checked ? "1" : "0",
    });
    const res = await fetch("/api/denoise?" + q.toString(), {
      method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: buf,
    });
    const data = await res.json();
    if (!res.ok || data.error) throw new Error(data.error || ("server error " + res.status));

    uploader.style.display = "none";
    if (handle) handle.dispose();
    handle = renderDenoise(data, viewer, {
      downloads: [
        { label: "Download clean cloud (" + data.stats.clean.toLocaleString() + " pts)",
          href: "/api/clean.las", filename: "clean_cloud.las" },
        { label: "Download removed noise (" + data.stats.removed.toLocaleString() + " pts)",
          href: "/api/removed.las", filename: "removed_noise.las" },
      ],
      onReset: showUploader,
      resetLabel: "Denoise another scan",
    });
  } catch (e) {
    drop.classList.remove("busy");
    setStatus("Could not denoise that file: " + e.message, "err");
  }
}

["dragenter", "dragover"].forEach((ev) =>
  drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("hot"); }));
["dragleave", "drop"].forEach((ev) =>
  drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("hot"); }));
drop.addEventListener("drop", (e) => { const f = e.dataTransfer.files[0]; if (f) denoiseFile(f); });
drop.addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", () => { if (fileInput.files[0]) denoiseFile(fileInput.files[0]); });
"""

_APP_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Point-cloud denoise</title>
<style>__CSS__</style>
__IMPORTMAP__
</head>
<body>
<div id="viewer" style="position:fixed; inset:0;"></div>

<div id="uploader">
  <div class="card">
    <h1>Denoise a point cloud</h1>
    <p class="lead">Drop a scan and we strip the noise — flying pixels and speckle —
      without moving any surviving point. You get the cleaned cloud back, plus an
      overlay of exactly what was removed.</p>

    <div id="drop">
      <svg class="ico" width="30" height="30" viewBox="0 0 24 24" fill="none" stroke="currentColor"
        stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
        <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
        <polyline points="17 8 12 3 7 8" /><line x1="12" y1="3" x2="12" y2="15" />
      </svg>
      <div class="big">Drop a .las, .laz or .ply file here</div>
      <div class="small">or <span class="browse">browse</span></div>
      <input type="file" id="file" accept=".las,.laz,.ply" hidden />
    </div>

    <div class="params">
      <div class="param">
        <label for="k">Neighbours (k)</label>
        <input type="number" id="k" value="6" min="2" step="1" />
      </div>
      <div class="param">
        <label for="std">Threshold</label>
        <input type="number" id="std" value="1.5" min="0.1" step="0.1" />
      </div>
    </div>
    <p class="paramhint">MATLAB <code>pcdenoise</code> NumNeighbors / Threshold.
      Lower threshold removes more; higher removes less.</p>

    <label class="check">
      <input type="checkbox" id="floor" checked />
      <span class="lbl">Protect the floor
        <small>Detect the ground plane and keep it, so a large or sparsely-scanned
          floor isn't stripped away as noise.</small></span>
    </label>

    <label class="check">
      <input type="checkbox" id="ceiling" checked />
      <span class="lbl">Protect the ceiling
        <small>The same for the ceiling — keep the overhead plane instead of
          losing a sparse, grazing-angle scan of it.</small></span>
    </label>

    <p class="status" id="status"></p>
  </div>
</div>

<script type="module">
__RENDER_JS__
__UPLOADER_JS__
</script>
</body>
</html>
"""


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(prog="denoise-server",
                                description="Serve the point-cloud denoise upload app.")
    p.add_argument("--port", type=int, default=0, help="port (default: an OS-chosen free port)")
    p.add_argument("--no-browser", action="store_true", help="do not open a browser")
    a = p.parse_args()
    serve_upload(port=a.port, open_browser=not a.no_browser)
