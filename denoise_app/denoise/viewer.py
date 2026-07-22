"""Shared 3D viewer: the payload builder plus the Three.js render code used by
both the static preview file (:mod:`preview`) and the interactive upload server
(:mod:`server`), so there is only one viewer to maintain.

``payload_from_result`` turns a :class:`DenoiseResult` into the compact,
positions-only JSON the viewer consumes. ``RENDER_JS`` defines a
``renderDenoise(data, container, opts)`` function; ``VIEWER_CSS`` / ``IMPORTMAP``
are the styles and module map both pages include.
"""
from __future__ import annotations

import numpy as np

from .pipeline import DenoiseResult

THREE = "https://unpkg.com/three@0.160.0"


def payload_from_result(result: DenoiseResult) -> dict:
    """Compact, positions-only payload for the viewer (colours computed in JS)."""
    clean = result.preview_clean
    removed = result.preview_removed
    floor = result.preview_floor
    ceiling = result.preview_ceiling

    shown = [a for a in (clean, removed) if len(a)]
    if shown:
        allpts = np.concatenate(shown, axis=0)
        offset = allpts.min(axis=0)
        bmax = allpts.max(axis=0) - offset
    else:
        offset = np.zeros(3)
        bmax = np.ones(3)

    def pts(a: np.ndarray) -> list:
        return np.round(a - offset, 2).ravel().tolist() if len(a) else []

    return {
        "clean": pts(clean),
        "removed": pts(removed),
        "floor": pts(floor),
        "ceiling": pts(ceiling),
        # Height range (z, offset frame) that drives the clean colour ramp.
        "zRange": [0.0, float(bmax[2])],
        "bounds": {"min": [0.0, 0.0, 0.0], "max": [round(float(x), 2) for x in bmax]},
        "stats": {
            "raw": result.n_raw,
            "clean": result.n_clean,
            "removed": result.n_removed,
            "floor": result.n_floor,
            "ceiling": result.n_ceiling,
            "pct": round(result.removed_pct, 1),
        },
        "params": {
            "k": result.params.k,
            "std": result.params.std_ratio,
            "radius": result.params.radius,
            "minNeighbors": result.params.min_neighbors,
            "protectFloor": result.params.protect_floor,
            "floorTol": result.params.floor_tol,
            "protectCeiling": result.params.protect_ceiling,
            "ceilingTol": result.params.ceiling_tol,
        },
        "shownClean": len(clean),
        "shownRemoved": len(removed),
        "shownFloor": len(floor),
        "shownCeiling": len(ceiling),
    }


IMPORTMAP = (
    '<script type="importmap">\n'
    '{ "imports": { "three": "%s/build/three.module.js",\n'
    '               "three/addons/": "%s/examples/jsm/" } }\n'
    "</script>" % (THREE, THREE)
)


VIEWER_CSS = r"""
  :root { --bg:#0b0f12; --panel:#11181d; --line:#243038; --fg:#e6edf2; --muted:#8a99a6;
    --accent:#2dd4bf; --danger:#f2555a; --floor:#5b9dff; --ceiling:#f5a623; }
  * { box-sizing: border-box; }
  html, body { margin:0; height:100%; background:var(--bg); color:var(--fg); overflow:hidden;
    font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif; }
  .panel { position:absolute; background:color-mix(in srgb, var(--panel) 92%, transparent);
    border:1px solid var(--line); border-radius:12px; backdrop-filter: blur(8px); z-index:5; }
  .panel.left { top:16px; left:16px; width:268px; padding:16px 16px 15px; }
  .panel h1 { font-size:14px; font-weight:600; margin:0 0 2px; letter-spacing:-0.01em; }
  .panel .sub { font-size:12px; color:var(--muted); margin:0 0 14px; }
  .stats { display:grid; grid-template-columns:1fr 1fr; gap:10px 12px; margin-bottom:16px; }
  .stat .k { font-size:11px; color:var(--muted); }
  .stat .val { font-size:16px; font-weight:600; font-variant-numeric:tabular-nums; letter-spacing:-0.01em; }
  .stat .val.rm { color:var(--danger); }
  .sectlabel { font-size:11px; text-transform:uppercase; letter-spacing:0.06em; color:var(--muted);
    margin:2px 0 8px; }
  .seg { display:flex; flex-wrap:wrap; gap:4px; margin:0 0 4px; }
  .seg button { flex:1 1 30%; font:500 12px/1 inherit; color:var(--muted); background:var(--line);
    border:1px solid transparent; border-radius:8px; padding:8px 4px; cursor:pointer; transition:all .12s ease; }
  .seg button:hover:not(:disabled) { color:var(--fg); }
  .seg button.on { background:color-mix(in srgb, var(--accent) 22%, transparent);
    color:var(--accent); border-color:color-mix(in srgb, var(--accent) 45%, transparent); }
  .seg button:disabled { opacity:.4; cursor:not-allowed; }
  .seg button:focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
  .legend { display:flex; gap:14px; margin:11px 0 2px; font-size:11px; color:var(--muted); }
  .legend span { display:flex; align-items:center; gap:6px; }
  .legend i { width:9px; height:9px; border-radius:50%; display:inline-block; }
  .dot-clean { background:linear-gradient(90deg,#22b8a6,#f0cc66); }
  .dot-rm { background:var(--danger); }
  .dot-floor { background:var(--floor); }
  .dot-ceiling { background:var(--ceiling); }
  .note { font-size:11px; color:var(--muted); margin:12px 0 0; line-height:1.55;
    font-variant-numeric:tabular-nums; }
  .note b { color:var(--fg); font-weight:600; }
  .slider { display:flex; align-items:center; gap:10px; margin:16px 0 0; font-size:12px;
    color:var(--muted); user-select:none; }
  .slider input { flex:1; accent-color:var(--accent); cursor:pointer; height:3px; }
  .slider input:focus-visible { outline:2px solid var(--accent); outline-offset:3px; }
  .actions { display:flex; flex-direction:column; gap:7px; margin-top:16px; }
  .actions a, .actions button { display:block; width:100%; text-align:center; text-decoration:none;
    font:500 12px/1 inherit; padding:9px 8px; border-radius:8px; cursor:pointer; border:1px solid var(--line);
    background:var(--line); color:var(--fg); transition:all .12s ease; }
  .actions a:hover, .actions button:hover { border-color:color-mix(in srgb, var(--accent) 55%, transparent);
    color:var(--accent); }
  .actions .primary { background:color-mix(in srgb, var(--accent) 20%, transparent);
    border-color:color-mix(in srgb, var(--accent) 45%, transparent); color:var(--accent); }
  .actions a:focus-visible, .actions button:focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
  .hint { font-size:11px; color:var(--muted); margin-top:14px; line-height:1.5;
    border-top:1px solid var(--line); padding-top:11px; }
"""


# Defines renderDenoise(data, container, opts). Included verbatim in a
# <script type="module"> by both pages (imports must stay at the top).
RENDER_JS = r"""
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

function renderDenoise(DATA, container, opts) {
  opts = opts || {};
  const s = DATA.stats;

  const panel = document.createElement("div");
  panel.className = "panel left";
  panel.innerHTML = `
    <h1>Point-cloud denoise</h1>
    <p class="sub">Statistical outlier removal · points unmoved</p>
    <div class="stats" data-stats></div>
    <div class="sectlabel">View</div>
    <div class="seg" data-view>
      <button type="button" data-v="clean" class="on">Denoised</button>
      <button type="button" data-v="overlay">Overlay</button>
      <button type="button" data-v="removed">Removed</button>
      <button type="button" data-v="floor">Floor</button>
      <button type="button" data-v="ceiling">Ceiling</button>
    </div>
    <div class="legend" data-legend>
      <span><i class="dot-clean"></i> kept</span>
      <span><i class="dot-rm"></i> removed as noise</span>
    </div>
    <p class="note" data-note></p>
    <label class="slider"><span>Dot size</span>
      <input type="range" data-size min="0.005" max="0.08" step="0.002" value="0.02" /></label>
    <div class="actions" data-actions></div>
    <p class="hint">Drag to orbit · scroll to zoom toward the cursor · <b>Overlay</b>
      shows the original scan with removed points in red; <b>Floor</b> / <b>Ceiling</b>
      highlight the detected surfaces that were protected from removal.</p>`;
  container.appendChild(panel);

  panel.querySelector("[data-stats]").innerHTML = [
    ["Original", s.raw.toLocaleString(), ""],
    ["Kept", s.clean.toLocaleString(), ""],
    ["Removed", s.removed.toLocaleString(), "rm"],
    ["Removed", s.pct + "%", "rm"],
  ].map(([k, val, cls]) =>
    `<div class="stat"><div class="k">${k}</div><div class="val ${cls}">${val}</div></div>`).join("");

  const clampShown = (shown, total) =>
    shown < total ? ` (showing ${shown.toLocaleString()} of them)` : "";
  const protectedBits = [];
  if ((s.floor || 0) > 0) protectedBits.push(`floor (<b>${s.floor.toLocaleString()}</b> pts)`);
  if ((s.ceiling || 0) > 0) protectedBits.push(`ceiling (<b>${s.ceiling.toLocaleString()}</b> pts)`);
  const protectNote = protectedBits.length
    ? ` The ${protectedBits.join(" and ")} ${protectedBits.length > 1 ? "were" : "was"} ` +
      `detected and protected from removal.`
    : "";
  panel.querySelector("[data-note]").innerHTML =
    `Kept every point that survived; nothing was moved or averaged. ` +
    `<b>${s.removed.toLocaleString()}</b> point${s.removed === 1 ? "" : "s"} ` +
    `(${s.pct}%) dropped as flying pixels / speckle` +
    `${clampShown(DATA.shownClean, s.clean)}.${protectNote}`;

  // Show a protected-surface swatch in the legend only when one was found.
  const addLegend = (cls, label) => {
    const span = document.createElement("span");
    span.innerHTML = `<i class="${cls}"></i> ${label}`;
    panel.querySelector("[data-legend]").appendChild(span);
  };
  if ((s.floor || 0) > 0) addLegend("dot-floor", "floor (protected)");
  if ((s.ceiling || 0) > 0) addLegend("dot-ceiling", "ceiling (protected)");

  // Optional action buttons (downloads + "load another"), when the host supplies them.
  const actions = panel.querySelector("[data-actions]");
  (opts.downloads || []).forEach((d) => {
    const a = document.createElement("a");
    a.href = d.href; a.textContent = d.label; a.setAttribute("download", d.filename || "");
    actions.appendChild(a);
  });
  if (opts.onReset) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "primary"; b.textContent = opts.resetLabel || "Load another scan";
    b.addEventListener("click", opts.onReset);
    actions.appendChild(b);
  }

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x0b0f12);

  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  container.appendChild(renderer.domElement);

  const camera = new THREE.PerspectiveCamera(55, 1, 0.02, 8000);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.zoomToCursor = true;  // scroll zooms toward the point under the cursor

  // Data is Z-up; display upright in Three's Y-up world via one group rotation.
  const group = new THREE.Group();
  group.rotation.x = -Math.PI / 2;
  scene.add(group);
  const toWorld = (x, y, z) => new THREE.Vector3(x, z, -y);

  const zLo = DATA.zRange[0], zHi = DATA.zRange[1];
  const lo = [0.13, 0.55, 0.62], hi = [0.98, 0.80, 0.40];
  function heightColors(pos) {
    const c = new Float32Array(pos.length);
    const span = Math.max(zHi - zLo, 1e-6);
    for (let i = 0; i < pos.length; i += 3) {
      const t = Math.min(Math.max((pos[i + 2] - zLo) / span, 0), 1);
      c[i] = lo[0] * (1 - t) + hi[0] * t;
      c[i + 1] = lo[1] * (1 - t) + hi[1] * t;
      c[i + 2] = lo[2] * (1 - t) + hi[2] * t;
    }
    return c;
  }

  const cleanMat = new THREE.PointsMaterial({ size: 0.02, vertexColors: true, sizeAttenuation: true });
  const removedMat = new THREE.PointsMaterial({ color: 0xf2555a, size: 0.032, sizeAttenuation: true });
  // Floor / ceiling overlays sit on top of the clean cloud in their views; drawn
  // a touch larger and without depth-write so they read clearly over the surface.
  const floorMat = new THREE.PointsMaterial({ color: 0x5b9dff, size: 0.032, sizeAttenuation: true, depthWrite: false });
  const ceilingMat = new THREE.PointsMaterial({ color: 0xf5a623, size: 0.032, sizeAttenuation: true, depthWrite: false });

  function makePoints(positions, material, colors) {
    if (!positions || !positions.length) return null;
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
    if (colors) g.setAttribute("color", new THREE.Float32BufferAttribute(colors, 3));
    const p = new THREE.Points(g, material);
    group.add(p);
    return p;
  }
  const cleanPts = makePoints(DATA.clean, cleanMat, heightColors(DATA.clean));
  const removedPts = makePoints(DATA.removed, removedMat);
  const floorPts = makePoints(DATA.floor, floorMat);
  const ceilingPts = makePoints(DATA.ceiling, ceilingMat);
  if (floorPts) floorPts.renderOrder = 2;    // paint the surface highlights last
  if (ceilingPts) ceilingPts.renderOrder = 2;

  const VIEWS = {
    clean:   { clean: true,  removed: false, floor: false, ceiling: false },
    overlay: { clean: true,  removed: true,  floor: false, ceiling: false },
    removed: { clean: false, removed: true,  floor: false, ceiling: false },
    floor:   { clean: true,  removed: false, floor: true,  ceiling: false },
    ceiling: { clean: true,  removed: false, floor: false, ceiling: true  },
  };
  function setView(v) {
    const cfg = VIEWS[v];
    if (cleanPts) cleanPts.visible = cfg.clean;
    if (removedPts) removedPts.visible = cfg.removed;
    if (floorPts) floorPts.visible = cfg.floor;
    if (ceilingPts) ceilingPts.visible = cfg.ceiling;
    panel.querySelectorAll("[data-view] button").forEach((b) => b.classList.toggle("on", b.dataset.v === v));
  }
  const enabled = {
    clean: true, overlay: !!removedPts, removed: !!removedPts,
    floor: !!floorPts, ceiling: !!ceilingPts,
  };
  panel.querySelectorAll("[data-view] button").forEach((b) => {
    if (!enabled[b.dataset.v]) { b.disabled = true; return; }
    b.addEventListener("click", () => setView(b.dataset.v));
  });
  setView("clean");

  panel.querySelector("[data-size]").addEventListener("input", (e) => {
    const v = parseFloat(e.target.value);
    cleanMat.size = v;
    removedMat.size = v * 1.6;
    floorMat.size = v * 1.6;
    ceilingMat.size = v * 1.6;
  });

  const bmin = DATA.bounds.min, bmax = DATA.bounds.max;
  const center = toWorld((bmin[0] + bmax[0]) / 2, (bmin[1] + bmax[1]) / 2, (bmin[2] + bmax[2]) / 2);
  const span = [bmax[0] - bmin[0], bmax[1] - bmin[1], bmax[2] - bmin[2]];
  const radius = Math.max(Math.hypot(...span), 1);

  const grid = new THREE.GridHelper(Math.ceil(Math.max(span[0], span[1], 1) * 1.4), 30, 0x243038, 0x172026);
  grid.position.set(center.x, toWorld(0, 0, bmin[2]).y, center.z);
  scene.add(grid);

  controls.target.copy(center);
  camera.position.set(center.x + radius * 0.5, center.y + radius * 0.55, center.z + radius * 0.65);
  camera.updateProjectionMatrix();

  function resize() {
    renderer.setSize(innerWidth, innerHeight);
    camera.aspect = innerWidth / innerHeight;
    camera.updateProjectionMatrix();
  }
  addEventListener("resize", resize);
  resize();

  let raf, alive = true;
  (function loop() {
    if (!alive) return;
    raf = requestAnimationFrame(loop);
    controls.update();
    renderer.render(scene, camera);
  })();

  return {
    dispose() {
      alive = false;
      cancelAnimationFrame(raf);
      removeEventListener("resize", resize);
      controls.dispose();
      [cleanPts, removedPts, floorPts, ceilingPts].forEach((p) => { if (p) p.geometry.dispose(); });
      cleanMat.dispose(); removedMat.dispose(); floorMat.dispose(); ceilingMat.dispose();
      grid.geometry.dispose();
      renderer.dispose();
      if (renderer.forceContextLoss) renderer.forceContextLoss();
      renderer.domElement.remove();
      panel.remove();
    },
  };
}

window.renderDenoise = renderDenoise;
"""
