import { useCallback, useMemo, useState } from "react";
import type { Coverage, OptimizeResult, Overview } from "@/lib/api";
import { api } from "@/lib/api";
import { IconRail } from "@/components/workspace/IconRail";
import { Ribbon } from "@/components/workspace/Ribbon";
import { BlueprintCanvas } from "@/components/workspace/BlueprintCanvas";
import { StatusBar } from "@/components/workspace/StatusBar";
import { SolverPanel, PRESETS } from "@/components/optimize/SolverPanel";
import { RunPanel } from "@/components/optimize/RunPanel";

interface Props {
  data: Overview;
  coverage: Coverage | null;
  onNavigate: (screen: string) => void;
  onReoptimized: () => void;
}

export function Optimize({ data, coverage, onNavigate, onReoptimized }: Props) {
  const [presetKey, setPresetKey] = useState("fast");
  const [maxAnchors, setMaxAnchors] = useState(80);
  const [minSpacing, setMinSpacing] = useState(5);
  const [refine, setRefine] = useState(true);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<OptimizeResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [tool, setTool] = useState("select");
  const [selected, setSelected] = useState<number | null>(null);
  const [cursor, setCursor] = useState<{ x: number; y: number } | null>(null);
  const [zoomPct, setZoomPct] = useState(100);
  const [fitSignal, setFitSignal] = useState(0);

  const preset = PRESETS.find((p) => p.key === presetKey) ?? PRESETS[1];

  const anchorCoords = useMemo<[number, number][] | null>(() => {
    const src = result?.placements ?? coverage?.placements ?? null;
    return src ? src.map((p) => [p.x, p.y] as [number, number]) : null;
  }, [result, coverage]);

  const run = useCallback(async () => {
    setRunning(true);
    setError(null);
    try {
      const r = await api.optimize({
        grid: preset.grid,
        cand: preset.cand,
        max_anchors: maxAnchors,
        refine,
        min_separation_m: minSpacing,
      });
      setResult(r);
      onReoptimized();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setRunning(false);
    }
  }, [preset, maxAnchors, refine, minSpacing, onReoptimized]);

  return (
    <div className="flex h-screen flex-col bg-bg">
      <Ribbon projectName={data.project.name} tool={tool} onTool={setTool} solving={running} />
      <div className="flex min-h-0 flex-1">
        <IconRail active="optimize" onNavigate={onNavigate} />
        <SolverPanel
          active={presetKey}
          onSelect={setPresetKey}
          maxAnchors={maxAnchors}
          onMaxAnchors={setMaxAnchors}
          minSpacing={minSpacing}
          onMinSpacing={setMinSpacing}
          refine={refine}
          onRefine={setRefine}
        />
        <main aria-label="Layout canvas" className="relative min-w-0 flex-1">
          <BlueprintCanvas
            geometry={data.geometry}
            anchors={anchorCoords}
            projectName={data.project.name}
            selected={selected}
            onSelect={setSelected}
            onHover={setCursor}
            onZoom={setZoomPct}
            fitSignal={fitSignal}
          />
          {running && (
            <div
              role="status"
              aria-live="polite"
              className="pointer-events-none absolute left-1/2 top-4 -translate-x-1/2 rounded-md border border-border bg-bg/85 px-3 py-1.5 font-mono text-[11px] text-gold backdrop-blur"
            >
              <span className="mr-2 inline-block h-1.5 w-1.5 animate-pulse rounded-full bg-gold align-middle" />
              Running optimizer ({preset.label})…
            </div>
          )}
        </main>
        <RunPanel
          candidates={result?.candidates ?? data.preflight.candidates}
          gridPoints={result?.grid_points ?? data.preflight.grid_points}
          blockers={result?.blockers ?? data.preflight.blockers}
          warnings={result?.warnings ?? data.preflight.warnings}
          estLabel={preset.est}
          running={running}
          result={result}
          error={error}
          onRun={run}
        />
      </div>
      <StatusBar
        cursor={cursor}
        zoomPct={zoomPct}
        sitePass={result?.site_pass ?? coverage?.site_pass ?? null}
        candidates={result?.candidates ?? data.preflight.candidates}
        gridPoints={result?.grid_points ?? data.preflight.grid_points}
        hardware={data.project.hardware_profile_id}
        onFit={() => setFitSignal((s) => s + 1)}
      />
    </div>
  );
}
