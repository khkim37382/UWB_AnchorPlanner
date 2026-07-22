import { useCallback, useEffect, useRef, useState } from "react";
import type { Geometry } from "@/lib/api";

// ── "paper" sub-theme ─────────────────────────────────────────────────
// The canvas is a light engineering sheet inside the dark chrome. It is a
// self-contained palette (the only light surface in the app); colors live
// here as one documented set rather than scattered literals. Contrast vs the
// paper is annotated where it matters for WCAG AA.
const C = {
  void: "#0A0A0B", // gutter behind the sheet
  paper: "#F4F3ED", // the sheet
  ink: "#23262C", // walls + primary linework + anchor labels (13.6:1)
  inkSoft: "#3A3F47", // north arrow, scale ticks (9.5:1)
  meta: "#5A606B", // scale-bar caption (5.7:1)
  grid: "#23262C", // grid lines, drawn at low opacity
  zone: "#3F6FB8", // tracking-zone boundary (brand "sky", dashed)
  equipFill: "#5C6B7A", // equipment hatch + fill tint
  equipStroke: "#42505E", // equipment outline (7.4:1, non-text)
  anchor: "#E69E00", // anchor fill (brand gold; its dark ring is the ≥3:1 edge)
  anchorRing: "#141414",
  tbPaper: "#FBFAF6", // title-block background
  tbHead: "#EFEDE4", // title-block header band
  tbBorder: "#C9C6BB",
  tbLabel: "#5C616A", // muted label (5.96:1)
  tbHeadLabel: "#5A606B", // header label on tbHead (5.4:1)
  tbValue: "#23262C", // value (14.5:1)
} as const;

interface View {
  x: number;
  y: number;
  w: number;
  h: number;
}

interface Props {
  geometry: Geometry;
  anchors: [number, number][] | null;
  projectName: string;
  selected: number | null;
  onSelect: (i: number | null) => void;
  onHover: (c: { x: number; y: number } | null) => void;
  onZoom: (pct: number) => void;
  fitSignal: number; // bump to re-fit
  // optional analysis overlays (Results screen)
  heatCells?: { x: number; y: number; color: string }[] | null;
  cellSize?: number;
  weakZones?: { polygon: [number, number][]; severity: string }[] | null;
  zoneLabels?: { x: number; y: number; label: string }[] | null;
  showAnchors?: boolean;
  anchorColor?: string;
  // Annotate screen: real blueprint raster as the backdrop + CV-detected walls
  backgroundImage?: { href: string; x: number; y: number; w: number; h: number } | null;
  detectedWalls?: [number, number, number, number][] | null;
  // manual drawing (Annotate). Tools: select | pan | wall | obstacle | zone | scale
  tool?: string;
  onDrawWall?: (a: [number, number], b: [number, number]) => void;
  onDrawPolygon?: (kind: "obstacle" | "zone" | "no_ceiling", pts: [number, number][]) => void;
  onMeasure?: (a: [number, number], b: [number, number]) => void;
  // marquee select (Annotate): highlight + report items in a drag box
  selectedWalls?: number[];
  selectedObstacles?: number[];
  selectedZones?: number[];
  onMarquee?: (walls: number[], obstacles: number[], zones: number[], additive: boolean) => void;
}

export function BlueprintCanvas({
  geometry,
  anchors,
  projectName,
  selected,
  onSelect,
  onHover,
  onZoom,
  fitSignal,
  heatCells = null,
  cellSize = 1,
  weakZones = null,
  zoneLabels = null,
  showAnchors = true,
  anchorColor = "#E69E00",
  backgroundImage = null,
  detectedWalls = null,
  tool = "select",
  onDrawWall,
  onDrawPolygon,
  onMeasure,
  selectedWalls,
  selectedObstacles,
  selectedZones,
  onMarquee,
}: Props) {
  const [pending, setPending] = useState<[number, number] | null>(null);
  const [cursorUser, setCursorUser] = useState<[number, number] | null>(null);
  const [marquee, setMarquee] = useState<{ x0: number; y0: number; x1: number; y1: number } | null>(null);
  const marqueeRef = useRef<{ cx: number; cy: number; moved: boolean } | null>(null);
  const drawing = tool === "wall" || tool === "obstacle" || tool === "zone" || tool === "no_ceiling" || tool === "scale";
  const selWalls = new Set(selectedWalls ?? []);
  const selObs = new Set(selectedObstacles ?? []);
  const selZones = new Set(selectedZones ?? []);
  const { minx, miny, maxx, maxy } = geometry.bounds;
  const bw = Math.max(maxx - minx, 1);
  const bh = Math.max(maxy - miny, 1);
  const pad = Math.max(bw, bh) * 0.08;

  const wrapRef = useRef<HTMLDivElement>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const baseW = useRef(bw + pad * 2);
  const touched = useRef(false);
  const drag = useRef<{ cx: number; cy: number; vx: number; vy: number; sx: number; sy: number; moved: boolean } | null>(null);
  const [view, setView] = useState<View>({
    x: minx - pad,
    y: miny - pad,
    w: bw + pad * 2,
    h: bh + pad * 2,
  });

  const fit = useCallback(() => {
    const el = wrapRef.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) return;
    const ar = r.width / r.height;
    const cw = bw + pad * 2;
    const ch = bh + pad * 2;
    let w = cw;
    let h = ch;
    if (ar > cw / ch) w = ch * ar;
    else h = cw / ar;
    baseW.current = w;
    touched.current = false;
    setView({ x: minx + bw / 2 - w / 2, y: miny + bh / 2 - h / 2, w, h });
  }, [minx, miny, bw, bh, pad]);

  useEffect(() => {
    fit();
    const el = wrapRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => {
      if (touched.current) return;
      fit();
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [fit, fitSignal]);

  useEffect(() => {
    onZoom(Math.round((baseW.current / view.w) * 100));
  }, [view.w, onZoom]);

  // Exact screen→user mapping via the SVG's CTM. This accounts for the viewBox
  // AND preserveAspectRatio="meet" letterboxing — the fraction-of-rect method
  // ignored the letterbox and compressed/offset every drawn point.
  const toUser = (clientX: number, clientY: number) => {
    const svg = svgRef.current;
    const ctm = svg?.getScreenCTM();
    if (ctm) {
      const p = new DOMPoint(clientX, clientY).matrixTransform(ctm.inverse());
      return { x: p.x, y: p.y };
    }
    const r = wrapRef.current!.getBoundingClientRect();
    return {
      x: view.x + ((clientX - r.left) / r.width) * view.w,
      y: view.y + ((clientY - r.top) / r.height) * view.h,
    };
  };

  const onWheel = (e: React.WheelEvent) => {
    e.preventDefault();
    touched.current = true;
    const u = toUser(e.clientX, e.clientY);
    const fx = (u.x - view.x) / view.w;
    const fy = (u.y - view.y) / view.h;
    const k = e.deltaY > 0 ? 1.12 : 1 / 1.12;
    const minW = baseW.current * 0.04;
    const maxW = baseW.current * 6;
    const newW = Math.min(maxW, Math.max(minW, view.w * k));
    const k2 = newW / view.w;
    const newH = view.h * k2;
    setView({ x: u.x - fx * newW, y: u.y - fy * newH, w: newW, h: newH });
  };

  const onPointerDown = (e: React.PointerEvent) => {
    (e.target as Element).setPointerCapture?.(e.pointerId);
    const u = toUser(e.clientX, e.clientY);
    if (tool === "select" && onMarquee) {
      marqueeRef.current = { cx: e.clientX, cy: e.clientY, moved: false };
      setMarquee({ x0: u.x, y0: u.y, x1: u.x, y1: u.y });
      return;
    }
    const inv = svgRef.current?.getScreenCTM()?.inverse();
    const r = wrapRef.current!.getBoundingClientRect();
    drag.current = {
      cx: e.clientX,
      cy: e.clientY,
      vx: view.x,
      vy: view.y,
      sx: inv ? inv.a : view.w / r.width, // user units per screen pixel
      sy: inv ? inv.d : view.h / r.height,
      moved: false,
    };
  };
  const onPointerMove = (e: React.PointerEvent) => {
    const u = toUser(e.clientX, e.clientY);
    onHover({ x: u.x, y: u.y });
    setCursorUser([u.x, u.y]);
    const mq = marqueeRef.current;
    if (mq) {
      if (Math.abs(e.clientX - mq.cx) + Math.abs(e.clientY - mq.cy) > 3) mq.moved = true;
      setMarquee((m) => (m ? { ...m, x1: u.x, y1: u.y } : m));
      return;
    }
    const d = drag.current;
    if (!d) return;
    const dx = (e.clientX - d.cx) * d.sx;
    const dy = (e.clientY - d.cy) * d.sy;
    if (Math.abs(e.clientX - d.cx) + Math.abs(e.clientY - d.cy) > 3) {
      d.moved = true;
      touched.current = true;
    }
    setView((v) => ({ x: d.vx - dx, y: d.vy - dy, w: v.w, h: v.h }));
  };
  const onPointerUp = (e: React.PointerEvent) => {
    const mq = marqueeRef.current;
    if (mq) {
      marqueeRef.current = null;
      const box = marquee;
      setMarquee(null);
      if (!mq.moved || !box) {
        onMarquee?.([], [], [], e.shiftKey);
        return;
      }
      const minx = Math.min(box.x0, box.x1);
      const maxx = Math.max(box.x0, box.x1);
      const miny = Math.min(box.y0, box.y1);
      const maxy = Math.max(box.y0, box.y1);
      const inBox = (x: number, y: number) => x >= minx && x <= maxx && y >= miny && y <= maxy;
      const polyOverlap = (poly: [number, number][]) => {
        const xs = poly.map((p) => p[0]);
        const ys = poly.map((p) => p[1]);
        return (
          Math.max(...xs) >= minx && Math.min(...xs) <= maxx &&
          Math.max(...ys) >= miny && Math.min(...ys) <= maxy
        );
      };
      const walls: number[] = [];
      geometry.walls.forEach(([x1, y1, x2, y2], i) => {
        if (inBox(x1, y1) || inBox(x2, y2)) walls.push(i);
      });
      const obstacles: number[] = [];
      geometry.obstacles.forEach((o, i) => {
        if (polyOverlap(o.polygon)) obstacles.push(i);
      });
      const zones: number[] = [];
      geometry.zones.forEach((poly, i) => {
        if (polyOverlap(poly)) zones.push(i);
      });
      onMarquee?.(walls, obstacles, zones, e.shiftKey);
      return;
    }
    const wasPan = drag.current?.moved;
    drag.current = null;
    if (wasPan) return; // it was a pan, not a click
    const u = toUser(e.clientX, e.clientY);
    const pt: [number, number] = [u.x, u.y];
    if (!drawing) {
      onSelect(null); // deselect (anchors, on Workspace/Results)
      return;
    }
    if (!pending) {
      setPending(pt);
      return;
    }
    const a = pending;
    setPending(null);
    const rect = (p: [number, number], q: [number, number]): [number, number][] => [
      [p[0], p[1]], [q[0], p[1]], [q[0], q[1]], [p[0], q[1]],
    ];
    if (tool === "wall") onDrawWall?.(a, pt);
    else if (tool === "obstacle") onDrawPolygon?.("obstacle", rect(a, pt));
    else if (tool === "zone") onDrawPolygon?.("zone", rect(a, pt));
    else if (tool === "no_ceiling") onDrawPolygon?.("no_ceiling", rect(a, pt));
    else if (tool === "scale") onMeasure?.(a, pt);
  };

  useEffect(() => {
    setPending(null);
  }, [tool]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setPending(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const anchorR = Math.max(view.w, view.h) * 0.011;
  const labelSize = anchorR * 1.5;

  return (
    <div
      ref={wrapRef}
      className="relative h-full w-full overflow-hidden"
      style={{ background: C.void, cursor: drag.current?.moved ? "grabbing" : "crosshair" }}
    >
      <svg
        ref={svgRef}
        viewBox={`${view.x} ${view.y} ${view.w} ${view.h}`}
        preserveAspectRatio="xMidYMid meet"
        className="h-full w-full touch-none select-none"
        role="img"
        aria-label={`Floor plan for ${projectName} with ${anchors ? anchors.length : 0} placed anchors. Select anchors from the project tree on the left.`}
        onWheel={onWheel}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerLeave={() => {
          onHover(null);
          setCursorUser(null);
          drag.current = null;
        }}
      >
        <defs>
          <pattern id="bp-minor" width="1" height="1" patternUnits="userSpaceOnUse">
            <path d="M1 0 L0 0 0 1" fill="none" stroke={C.grid} strokeWidth="0.4" strokeOpacity="0.06" vectorEffect="non-scaling-stroke" />
          </pattern>
          <pattern id="bp-major" width="5" height="5" patternUnits="userSpaceOnUse">
            <path d="M5 0 L0 0 0 5" fill="none" stroke={C.grid} strokeWidth="0.7" strokeOpacity="0.12" vectorEffect="non-scaling-stroke" />
          </pattern>
          <pattern id="bp-hatch" width="1.4" height="1.4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <line x1="0" y1="0" x2="0" y2="1.4" stroke={C.equipFill} strokeWidth="0.5" strokeOpacity="0.5" vectorEffect="non-scaling-stroke" />
          </pattern>
        </defs>

        {/* backdrop: real blueprint raster (Annotate) OR synthetic paper grid */}
        {backgroundImage ? (
          <>
            <image
              href={backgroundImage.href}
              x={backgroundImage.x}
              y={backgroundImage.y}
              width={backgroundImage.w}
              height={backgroundImage.h}
              preserveAspectRatio="none"
            />
            <rect
              x={backgroundImage.x}
              y={backgroundImage.y}
              width={backgroundImage.w}
              height={backgroundImage.h}
              fill={C.paper}
              opacity={0.14}
            />
          </>
        ) : (
          <>
            <rect x={view.x} y={view.y} width={view.w} height={view.h} fill={C.paper} />
            <rect x={view.x} y={view.y} width={view.w} height={view.h} fill="url(#bp-minor)" />
            <rect x={view.x} y={view.y} width={view.w} height={view.h} fill="url(#bp-major)" />
          </>
        )}

        {/* heatmap dots (Results screen) — dense grid of coverage points */}
        {heatCells?.map((c, i) => (
          <circle
            key={`h${i}`}
            cx={c.x}
            cy={c.y}
            r={cellSize * 0.42}
            fill={c.color}
            fillOpacity={0.9}
          />
        ))}

        {/* tracking zone */}
        {geometry.zones.map((poly, i) => {
          const zs = selZones.has(i);
          return (
            <polygon
              key={`z${i}`}
              points={poly.map(([x, y]) => `${x},${y}`).join(" ")}
              fill={zs ? "#F05A54" : C.zone}
              fillOpacity={zs ? 0.14 : 0.05}
              stroke={zs ? "#F05A54" : C.zone}
              strokeWidth={zs ? "2.6" : "1.6"}
              strokeDasharray="6 3"
              vectorEffect="non-scaling-stroke"
            />
          );
        })}

        {/* no-ceiling exclusion zones (ceiling mounts suppressed here) */}
        {(geometry.no_ceiling_zones ?? []).map((poly, i) => (
          <polygon
            key={`nc${i}`}
            points={poly.map(([x, y]) => `${x},${y}`).join(" ")}
            fill="#E69E00"
            fillOpacity={0.1}
            stroke="#E69E00"
            strokeWidth="1.6"
            strokeDasharray="2 3"
            vectorEffect="non-scaling-stroke"
          />
        ))}

        {/* obstacles (hatched equipment) */}
        {geometry.obstacles.map((o, i) => {
          const pts = o.polygon.map(([x, y]) => `${x},${y}`).join(" ");
          const sel = selObs.has(i);
          return (
            <g key={`o${i}`}>
              <polygon points={pts} fill="url(#bp-hatch)" />
              <polygon
                points={pts}
                fill={sel ? "#F05A54" : C.equipFill}
                fillOpacity={sel ? 0.16 : 0.06}
                stroke={sel ? "#F05A54" : C.equipStroke}
                strokeWidth={sel ? "2.4" : "1.1"}
                vectorEffect="non-scaling-stroke"
              />
            </g>
          );
        })}

        {/* walls */}
        {geometry.walls.map(([x1, y1, x2, y2], i) => (
          <line
            key={`w${i}`}
            x1={x1}
            y1={y1}
            x2={x2}
            y2={y2}
            stroke={selWalls.has(i) ? "#F05A54" : C.ink}
            strokeWidth={selWalls.has(i) ? "3.5" : "1.6"}
            strokeLinecap="round"
            vectorEffect="non-scaling-stroke"
          />
        ))}

        {/* CV-detected wall proposals (Annotate) */}
        {detectedWalls?.map(([x1, y1, x2, y2], i) => (
          <line
            key={`dw${i}`}
            x1={x1}
            y1={y1}
            x2={x2}
            y2={y2}
            stroke="#15B8A6"
            strokeWidth="2"
            strokeDasharray="4 2.5"
            strokeLinecap="round"
            vectorEffect="non-scaling-stroke"
          />
        ))}

        {/* weak zones (Results screen) */}
        {weakZones?.map((z, i) => (
          <polygon
            key={`wz${i}`}
            points={z.polygon.map(([x, y]) => `${x},${y}`).join(" ")}
            fill="#F05A54"
            fillOpacity={0.16}
            stroke="#F05A54"
            strokeWidth="1.6"
            strokeDasharray="5 3"
            vectorEffect="non-scaling-stroke"
          />
        ))}

        {/* anchors — gold fill distinguished from paper by a strong dark ring */}
        {showAnchors &&
          anchors?.map(([x, y], i) => {
          const isSel = selected === i;
          return (
            <g
              key={`a${i}`}
              onClick={(e) => {
                e.stopPropagation();
                onSelect(i);
              }}
              style={{ cursor: "pointer" }}
            >
              {isSel && <circle cx={x} cy={y} r={anchorR * 2.6} fill="#E69E00" fillOpacity={0.28} />}
              <circle
                cx={x}
                cy={y}
                r={anchorR}
                fill={anchorColor}
                stroke={isSel ? "#E69E00" : C.anchorRing}
                strokeWidth={isSel ? 2.8 : 1.4}
                vectorEffect="non-scaling-stroke"
              />
              <text
                x={x + anchorR * 1.5}
                y={y - anchorR * 1.2}
                fontSize={labelSize}
                fontFamily="'JetBrains Mono', monospace"
                fontWeight={600}
                fill={C.ink}
                opacity={0.85}
              >
                A{i + 1}
              </text>
            </g>
          );
        })}

        {/* weak-zone label badges (Results screen) */}
        {zoneLabels?.map((z, i) => {
          const fs = anchorR * 1.7;
          const w = z.label.length * fs * 0.62 + fs * 0.7;
          const h = fs * 1.7;
          return (
            <g key={`zl${i}`} style={{ pointerEvents: "none" }}>
              <rect
                x={z.x - w / 2}
                y={z.y - h / 2}
                width={w}
                height={h}
                rx={fs * 0.35}
                fill="#161616"
                opacity={0.9}
              />
              <text
                x={z.x}
                y={z.y}
                fontSize={fs}
                fontFamily="'JetBrains Mono', monospace"
                fontWeight={600}
                fill="#F4F3ED"
                textAnchor="middle"
                dominantBaseline="central"
              >
                {z.label}
              </text>
            </g>
          );
        })}

        {/* manual-drawing preview (Annotate) */}
        {drawing && pending && cursorUser && (
          tool === "obstacle" || tool === "zone" || tool === "no_ceiling" ? (
            <rect
              x={Math.min(pending[0], cursorUser[0])}
              y={Math.min(pending[1], cursorUser[1])}
              width={Math.abs(cursorUser[0] - pending[0])}
              height={Math.abs(cursorUser[1] - pending[1])}
              fill="#E69E00"
              fillOpacity={0.08}
              stroke="#E69E00"
              strokeWidth="1.8"
              strokeDasharray="5 3"
              vectorEffect="non-scaling-stroke"
            />
          ) : (
            <line
              x1={pending[0]}
              y1={pending[1]}
              x2={cursorUser[0]}
              y2={cursorUser[1]}
              stroke="#E69E00"
              strokeWidth="2"
              strokeDasharray="5 3"
              vectorEffect="non-scaling-stroke"
            />
          )
        )}
        {drawing && pending && (
          <circle
            cx={pending[0]}
            cy={pending[1]}
            r={Math.max(view.w, view.h) * 0.006}
            fill="#E69E00"
            stroke="#111"
            strokeWidth="1"
            vectorEffect="non-scaling-stroke"
          />
        )}

        {/* marquee selection box */}
        {marquee && (
          <rect
            x={Math.min(marquee.x0, marquee.x1)}
            y={Math.min(marquee.y0, marquee.y1)}
            width={Math.abs(marquee.x1 - marquee.x0)}
            height={Math.abs(marquee.y1 - marquee.y0)}
            fill="#5A96F0"
            fillOpacity={0.12}
            stroke="#5A96F0"
            strokeWidth="1.5"
            strokeDasharray="4 3"
            vectorEffect="non-scaling-stroke"
          />
        )}
      </svg>

      {/* north arrow */}
      <div className="pointer-events-none absolute right-4 top-4 flex flex-col items-center" style={{ color: C.inkSoft }}>
        <svg width="22" height="26" viewBox="0 0 22 26">
          <path d="M11 1 L16 14 L11 11 L6 14 Z" fill={C.ink} />
          <path d="M11 11 L16 14 L11 25 L6 14 Z" fill={C.ink} opacity="0.35" />
        </svg>
        <span className="mt-0.5 font-mono text-[10px] font-bold">N</span>
      </div>

      {/* scale bar */}
      <div className="pointer-events-none absolute bottom-4 left-4 flex flex-col gap-1">
        <div className="flex h-2 w-24 overflow-hidden rounded-[1px] border" style={{ borderColor: C.inkSoft }}>
          <div className="flex-1" style={{ background: C.ink }} />
          <div className="flex-1" />
          <div className="flex-1" style={{ background: C.ink }} />
          <div className="flex-1" />
        </div>
        <span className="font-mono text-[10px] font-medium" style={{ color: C.meta }}>
          0 — 10 — 20 m
        </span>
      </div>

      {/* title block — bottom-right, like a real sheet */}
      <div
        className="pointer-events-none absolute bottom-4 right-4 w-56 border font-mono text-[10px] shadow-sm"
        style={{ background: C.tbPaper, borderColor: C.tbBorder, color: C.inkSoft }}
      >
        <div
          className="border-b px-2.5 py-1 text-[9px] font-bold uppercase tracking-wider"
          style={{ background: C.tbHead, borderColor: C.tbBorder, color: C.tbHeadLabel }}
        >
          SiteVue AI · AnchorPlan
        </div>
        <div className="grid grid-cols-2 gap-y-1 px-2.5 py-2">
          <span style={{ color: C.tbLabel }}>Project</span>
          <span className="truncate text-right" style={{ color: C.tbValue }}>{projectName}</span>
          <span style={{ color: C.tbLabel }}>Units</span>
          <span className="text-right" style={{ color: C.tbValue }}>meters</span>
          <span style={{ color: C.tbLabel }}>Grid</span>
          <span className="text-right" style={{ color: C.tbValue }}>1 m / 5 m</span>
          <span style={{ color: C.tbLabel }}>Anchors</span>
          <span className="text-right" style={{ color: C.tbValue }}>{anchors ? anchors.length : "—"}</span>
        </div>
      </div>
    </div>
  );
}
