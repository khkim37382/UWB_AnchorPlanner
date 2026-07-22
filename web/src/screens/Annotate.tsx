import { useCallback, useEffect, useRef, useState } from "react";
import {
  Ban,
  Bot,
  BrainCircuit,
  Check,
  MousePointer2,
  PencilRuler,
  Pentagon,
  Ruler,
  ScanSearch,
  Spline,
  Square,
  Trash2,
  type LucideIcon,
} from "lucide-react";
import type { BlueprintMeta, DetectResult, Overview } from "@/lib/api";
import { api } from "@/lib/api";
import { IconRail } from "@/components/workspace/IconRail";
import { Ribbon } from "@/components/workspace/Ribbon";
import { BlueprintCanvas } from "@/components/workspace/BlueprintCanvas";
import { StatusBar } from "@/components/workspace/StatusBar";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

interface Props {
  data: Overview;
  sitePass: boolean | null;
  onNavigate: (s: string) => void;
}

const STEPS = ["Upload", "Detect", "Review", "Scale"];
const TOOLS: { key: string; label: string; icon: LucideIcon }[] = [
  { key: "select", label: "Select", icon: MousePointer2 },
  { key: "wall", label: "Wall", icon: Spline },
  { key: "obstacle", label: "Obstacle", icon: Square },
  { key: "zone", label: "Zone", icon: Pentagon },
  { key: "no_ceiling", label: "No ceiling", icon: Ban },
  { key: "scale", label: "Scale", icon: Ruler },
];

export function Annotate({ data, sitePass, onNavigate }: Props) {
  const [meta, setMeta] = useState<BlueprintMeta | null>(null);
  const [detected, setDetected] = useState<DetectResult | null>(null);
  const [detecting, setDetecting] = useState(false);
  const [accepting, setAccepting] = useState(false);
  const [detail, setDetail] = useState("auto");
  const [tool, setTool] = useState("select");
  const [cursor, setCursor] = useState<{ x: number; y: number } | null>(null);
  const [zoomPct, setZoomPct] = useState(100);
  const [fitSignal, setFitSignal] = useState(0);
  const [sel, setSel] = useState<{ walls: number[]; obstacles: number[]; zones: number[] }>({ walls: [], obstacles: [], zones: [] });

  useEffect(() => {
    void api.blueprintMeta().then(setMeta);
  }, []);

  const cvDetect = async () => {
    setDetecting(true);
    try {
      setDetected(await api.detect());
    } finally {
      setDetecting(false);
    }
  };

  // Local geometry mirror, refreshed after each manual draw (no re-solve).
  const [geo, setGeo] = useState(data.geometry);
  const [counts, setCounts] = useState({
    walls: data.composition.walls,
    obstacles: data.composition.obstacles,
    zones: data.composition.tracking_zones,
  });
  useEffect(() => {
    setGeo(data.geometry);
    setCounts({
      walls: data.composition.walls,
      obstacles: data.composition.obstacles,
      zones: data.composition.tracking_zones,
    });
  }, [data]);

  const refreshGeo = useCallback(async () => {
    const ov = await api.overview();
    setGeo(ov.geometry);
    setCounts({
      walls: ov.composition.walls,
      obstacles: ov.composition.obstacles,
      zones: ov.composition.tracking_zones,
    });
    setSel({ walls: [], obstacles: [], zones: [] }); // indices change after edits
  }, []);

  // Show the raster when it shares a coordinate space with the geometry: a
  // fresh (empty) project shows it for drawing; an aligned project shows it; an
  // imported scaled project falls back to the schematic. Sticky once shown so
  // it doesn't flip mid-draw.
  const gb = geo.bounds;
  const aligned =
    !!meta &&
    (counts.walls === 0 ||
      (gb.maxx - gb.minx > 0.55 * meta.w_m && gb.maxy - gb.miny > 0.55 * meta.h_m));
  const rasterStuck = useRef(false);
  if (aligned) rasterStuck.current = true;
  const showRaster = rasterStuck.current && !!meta;

  const geometry =
    showRaster && meta
      ? { ...geo, bounds: { minx: 0, miny: 0, maxx: meta.w_m, maxy: meta.h_m } }
      : geo;
  const bgImage =
    showRaster && meta
      ? { href: api.blueprintUrl(data.project.id), x: 0, y: 0, w: meta.w_m, h: meta.h_m }
      : null;

  const addWall = useCallback(
    async (a: [number, number], b: [number, number]) => {
      await api.annotateAdd("wall", [a, b]);
      await refreshGeo();
    },
    [refreshGeo],
  );
  const addPoly = useCallback(
    async (kind: "obstacle" | "zone" | "no_ceiling", pts: [number, number][]) => {
      await api.annotateAdd(kind, pts, kind === "obstacle" ? "machine" : undefined);
      await refreshGeo();
    },
    [refreshGeo],
  );
  const measure = useCallback(
    async (a: [number, number], b: [number, number]) => {
      const ans = window.prompt("Real length of this line, in meters:");
      const d = Number(ans);
      if (!ans || !Number.isFinite(d) || d <= 0) return;
      await api.annotateScale(a, b, d);
      rasterStuck.current = false; // now metric → show schematic
      await refreshGeo();
    },
    [refreshGeo],
  );
  const clearAll = useCallback(async () => {
    if (!window.confirm("Clear all walls, obstacles, and zones from this project?")) return;
    await api.annotateClear("all");
    await refreshGeo();
  }, [refreshGeo]);
  const fitToBlueprint = useCallback(async () => {
    await api.annotateFit();
    await refreshGeo();
  }, [refreshGeo]);

  const onMarquee = useCallback(
    (walls: number[], obstacles: number[], zones: number[], additive: boolean) => {
      setSel((cur) =>
        additive
          ? {
              walls: Array.from(new Set([...cur.walls, ...walls])),
              obstacles: Array.from(new Set([...cur.obstacles, ...obstacles])),
              zones: Array.from(new Set([...cur.zones, ...zones])),
            }
          : { walls, obstacles, zones },
      );
    },
    [],
  );
  const selCount = sel.walls.length + sel.obstacles.length + sel.zones.length;
  const deleteSelected = useCallback(async () => {
    if (sel.walls.length === 0 && sel.obstacles.length === 0 && sel.zones.length === 0) return;
    await api.annotateDelete(sel.walls, sel.obstacles, sel.zones);
    await refreshGeo();
  }, [sel, refreshGeo]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (
        (e.key === "Delete" || e.key === "Backspace") &&
        (sel.walls.length || sel.obstacles.length || sel.zones.length)
      ) {
        e.preventDefault();
        void deleteSelected();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [sel, deleteSelected]);

  const obstacleTypes = geo.obstacles.reduce<Record<string, number>>((a, o) => {
    a[o.type] = (a[o.type] ?? 0) + 1;
    return a;
  }, {});

  const stepDone = (i: number) => i === 0 || i === 3 || (i === 1 && detected !== null);
  const stepActive = (i: number) => i === 1 || (i === 2 && detected !== null);

  return (
    <div className="flex h-screen flex-col bg-bg">
      <Ribbon projectName={data.project.name} tool={tool} onTool={setTool} solving={detecting} />
      <div className="flex min-h-0 flex-1">
        <IconRail active="annotate" onNavigate={onNavigate} />

        {/* left: workflow + detection + tools */}
        <aside aria-label="Annotation tools" className="flex w-[268px] shrink-0 flex-col border-r border-border bg-surface/50">
          <div className="flex items-center justify-between border-b border-border px-3.5 py-2.5">
            <span className="overline">Annotate</span>
            <PencilRuler className="h-3.5 w-3.5 text-fg-subtle" />
          </div>
          <div className="flex-1 overflow-y-auto p-3">
            {/* stepper */}
            <ol className="mb-4 space-y-1">
              {STEPS.map((label, i) => (
                <li key={label} className="flex items-center gap-2.5 py-1">
                  <span className={cn(
                    "grid h-5 w-5 place-items-center rounded-full border text-[10px] font-semibold",
                    stepDone(i) ? "border-gold/50 bg-gold/15 text-gold"
                      : stepActive(i) ? "border-gold bg-bg text-gold"
                        : "border-border bg-surface-2 text-fg-subtle",
                  )}>
                    {stepDone(i) ? <Check className="h-3 w-3" strokeWidth={3} /> : i + 1}
                  </span>
                  <span className={cn("text-[13px]", stepDone(i) || stepActive(i) ? "text-fg" : "text-fg-subtle")}>{label}</span>
                </li>
              ))}
            </ol>

            {/* detection */}
            <div className="border-t border-border pt-3">
              <div className="overline mb-1.5 px-1">Auto-detect</div>
              <div className="mb-2 flex gap-1 rounded-md border border-border bg-surface p-1">
                {["auto", "fast", "thorough"].map((d) => (
                  <button key={d} type="button" onClick={() => setDetail(d)}
                    className={cn("flex-1 rounded px-2 py-1 text-[11px] capitalize transition-colors",
                      detail === d ? "bg-elevated text-fg" : "text-fg-muted hover:text-fg")}>
                    {d}
                  </button>
                ))}
              </div>
              <button type="button" disabled title="Set a vision API key to enable"
                className="mb-1.5 flex w-full cursor-not-allowed items-center gap-2 rounded-md border border-border px-3 py-2 text-[13px] text-fg-subtle/50">
                <Bot className="h-4 w-4" /> AI detect <span className="ml-auto font-mono text-[10px]">no key</span>
              </button>
              <Button variant="secondary" className="mb-1.5 w-full justify-start" disabled={detecting} onClick={cvDetect}>
                <ScanSearch className="h-4 w-4" /> {detecting ? "Detecting…" : "CV detect"}
              </Button>
              <button type="button" disabled title="Train a model first to enable"
                className="flex w-full cursor-not-allowed items-center gap-2 rounded-md border border-border px-3 py-2 text-[13px] text-fg-subtle/50">
                <BrainCircuit className="h-4 w-4" /> ML detect <span className="ml-auto font-mono text-[10px]">no model</span>
              </button>
            </div>

            {/* tools */}
            <div className="mt-4 border-t border-border pt-3">
              <div className="overline mb-1.5 px-1">Tools</div>
              <div className="space-y-0.5">
                {TOOLS.map((t) => {
                  const Icon = t.icon;
                  return (
                    <button key={t.key} type="button" onClick={() => setTool(t.key)}
                      className={cn("flex w-full items-center gap-2.5 rounded-md px-2.5 py-1.5 text-[13px] transition-colors",
                        tool === t.key ? "bg-gold/10 text-gold" : "text-fg-muted hover:bg-surface-2/60 hover:text-fg")}>
                      <Icon className="h-4 w-4" strokeWidth={2} />
                      {t.label}
                    </button>
                  );
                })}
              </div>
              <p className="mt-2 px-1 text-[11px] leading-snug text-gold/80">
                {tool === "select" && "Drag a box over walls / obstacles / zones to select, then press Delete. Shift+drag adds."}
                {tool === "wall" && "Click two points to place a wall. Drag to pan · Esc cancels."}
                {tool === "obstacle" && "Click two opposite corners to box an obstacle. Drag to pan · Esc cancels."}
                {tool === "zone" && "Click two corners to set the tracking area. Drag to pan · Esc cancels."}
                {tool === "scale" && "Click two points across a known distance, then enter its length. Drag to pan."}
              </p>
            </div>
          </div>
        </aside>

        {/* canvas: blueprint raster + geometry + detected walls */}
        <main aria-label="Blueprint annotation canvas" className="relative min-w-0 flex-1">
          <BlueprintCanvas
            geometry={geometry}
            anchors={null}
            projectName={data.project.name}
            selected={null}
            onSelect={() => {}}
            onHover={setCursor}
            onZoom={setZoomPct}
            fitSignal={fitSignal}
            showAnchors={false}
            backgroundImage={bgImage}
            detectedWalls={showRaster ? (detected?.walls ?? null) : null}
            tool={tool}
            onDrawWall={addWall}
            onDrawPolygon={addPoly}
            onMeasure={measure}
            selectedWalls={sel.walls}
            selectedObstacles={sel.obstacles}
            selectedZones={sel.zones}
            onMarquee={onMarquee}
          />
          {selCount > 0 && (
            <div className="absolute left-1/2 top-4 flex -translate-x-1/2 items-center gap-2 rounded-md border border-border bg-bg/90 px-2.5 py-1.5 backdrop-blur">
              <span className="font-mono text-[11px] text-fg-muted">{selCount} selected</span>
              <button
                type="button"
                onClick={() => void deleteSelected()}
                className="inline-flex items-center gap-1 rounded bg-danger/15 px-2 py-0.5 text-[11px] font-medium text-danger hover:bg-danger/25"
              >
                <Trash2 className="h-3.5 w-3.5" /> Delete
              </button>
              <button
                type="button"
                onClick={() => setSel({ walls: [], obstacles: [], zones: [] })}
                className="font-mono text-[11px] text-fg-subtle hover:text-fg"
              >
                clear
              </button>
            </div>
          )}
          {detecting && (
            <div role="status" aria-live="polite"
              className="pointer-events-none absolute left-1/2 top-4 -translate-x-1/2 rounded-md border border-border bg-bg/85 px-3 py-1.5 font-mono text-[11px] text-gold backdrop-blur">
              <span className="mr-2 inline-block h-1.5 w-1.5 animate-pulse rounded-full bg-gold align-middle" />
              Running OpenCV detection…
            </div>
          )}
        </main>

        {/* right: review */}
        <aside aria-label="Detection review" className="flex w-[304px] shrink-0 flex-col border-l border-border bg-surface/50">
          <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
            <span className="overline">Review</span>
          </div>
          <div className="flex-1 overflow-y-auto">
            <div className="border-b border-border px-4 py-3.5">
              <div className="overline mb-2">Detection</div>
              {detected ? (
                <div className="rounded-lg border border-[#15B8A6]/30 bg-[#15B8A6]/5 px-3 py-2.5">
                  <div className="flex items-center gap-2 text-[13px] text-fg">
                    <span className="h-[2px] w-4 bg-[#15B8A6]" />
                    {detected.count} wall segments
                  </div>
                  <p className="mt-1 font-mono text-[11px] text-fg-subtle">
                    OpenCV Hough · {detected.ms} ms · teal overlay
                  </p>
                </div>
              ) : (
                <p className="text-[13px] leading-relaxed text-fg-muted">
                  Run <span className="text-fg">CV detect</span> to find wall segments in the
                  blueprint, or AI detect with a vision key. Proposals overlay in teal for review.
                </p>
              )}
              {!showRaster && meta && (
                <p className="mt-2 text-[11px] leading-snug text-warning">
                  This import was drawn on a scaled-down canvas, so the full-resolution sheet
                  can’t be overlaid 1:1 — showing the committed geometry as a schematic instead.
                </p>
              )}
            </div>

            <div className="border-b border-border px-4 py-3.5">
              <div className="overline mb-2">Geometry</div>
              <div className="flex items-center justify-between py-1.5"><span className="text-[13px] text-fg-muted">Walls</span><span className="font-mono text-[13px] text-fg">{counts.walls}</span></div>
              <div className="flex items-center justify-between py-1.5"><span className="text-[13px] text-fg-muted">Tracking zones</span><span className="font-mono text-[13px] text-fg">{counts.zones}</span></div>
              <div className="py-1.5">
                <div className="mb-1 text-[13px] text-fg-muted">Obstacles · {counts.obstacles}</div>
                <div className="flex flex-wrap gap-1.5">
                  {Object.entries(obstacleTypes).map(([t, n]) => (
                    <Badge key={t} tone="sky">{t} ×{n}</Badge>
                  ))}
                </div>
              </div>
              {(counts.walls > 0 || counts.obstacles > 0 || counts.zones > 0) && (
                <div className="mt-2 flex items-center gap-3">
                  {showRaster && (
                    <button
                      type="button"
                      onClick={fitToBlueprint}
                      title="Snap drawn geometry onto the blueprint (fixes older misaligned drawings)"
                      className="text-[12px] text-gold hover:text-gold-hover"
                    >
                      Fit to blueprint
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={clearAll}
                    className="text-[12px] text-fg-subtle hover:text-danger"
                  >
                    Clear all geometry
                  </button>
                </div>
              )}
            </div>

            <div className="border-b border-border px-4 py-3.5">
              <div className="overline mb-2">Scale</div>
              <div className="flex items-center justify-between py-1">
                <span className="text-[13px] text-fg-muted">Resolution</span>
                <span className="font-mono text-[13px] text-fg">{data.project.scale_real_per_px.toFixed(4)} m/px</span>
              </div>
              {meta && (
                <div className="flex items-center justify-between py-1">
                  <span className="text-[13px] text-fg-muted">Sheet</span>
                  <span className="font-mono text-[13px] text-fg">{meta.w_m} × {meta.h_m} m</span>
                </div>
              )}
            </div>

            <div className="px-4 py-3.5">
              <Button
                variant="primary"
                className="w-full"
                disabled={!detected || accepting}
                onClick={async () => {
                  if (!detected) return;
                  setAccepting(true);
                  try {
                    await api.annotateWalls(detected.walls);
                    setDetected(null);
                    await refreshGeo();
                  } finally {
                    setAccepting(false);
                  }
                }}
              >
                <Check className="h-4 w-4" />
                {accepting ? "Accepting…" : `Accept ${detected ? detected.count : ""} detected walls`}
              </Button>
              <p className="mt-2 text-[11px] leading-relaxed text-fg-subtle">
                Commits the detected walls. Manual draws (Wall / Obstacle / Zone tools) save
                automatically as you place them.
              </p>
            </div>
          </div>
        </aside>
      </div>
      <StatusBar cursor={cursor} zoomPct={zoomPct} sitePass={sitePass}
        candidates={data.preflight.candidates} gridPoints={data.preflight.grid_points}
        hardware={data.project.hardware_profile_id} onFit={() => setFitSignal((s) => s + 1)} />
    </div>
  );
}
