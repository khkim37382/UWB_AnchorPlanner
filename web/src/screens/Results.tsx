import { useCallback, useMemo, useState } from "react";
import { Play } from "lucide-react";
import type { Coverage, MonteCarlo, Overview, ResultsData, WhatIf } from "@/lib/api";
import { api } from "@/lib/api";
import { buildCells, METRICS, type MetricKey } from "@/lib/metrics";
import { IconRail } from "@/components/workspace/IconRail";
import { Ribbon } from "@/components/workspace/Ribbon";
import { BlueprintCanvas } from "@/components/workspace/BlueprintCanvas";
import { StatusBar } from "@/components/workspace/StatusBar";
import { AnalysisPanel } from "@/components/results/AnalysisPanel";
import { ResultsInspector } from "@/components/results/ResultsInspector";
import { Button } from "@/components/ui/button";

interface Props {
  data: Overview;
  coverage: Coverage | null;
  results: ResultsData | null;
  loading: boolean;
  onNavigate: (screen: string) => void;
  onSolve: () => void;
}

export function Results({ data, coverage, results, loading, onNavigate, onSolve }: Props) {
  const [metric, setMetric] = useState<MetricKey>("overall_pass");
  const [layers, setLayers] = useState({ anchors: true, weakZones: true });
  const [tool, setTool] = useState("select");
  const [selected, setSelected] = useState<number | null>(null);
  const [cursor, setCursor] = useState<{ x: number; y: number } | null>(null);
  const [zoomPct, setZoomPct] = useState(100);
  const [fitSignal, setFitSignal] = useState(0);

  const [mc, setMc] = useState<MonteCarlo | null>(null);
  const [mcLoading, setMcLoading] = useState(false);
  const [mcError, setMcError] = useState<string | null>(null);
  const [whatif, setWhatif] = useState<WhatIf | null>(null);
  const [whatifLoading, setWhatifLoading] = useState<number | null>(null);

  const { cells, legend } = useMemo(
    () =>
      results
        ? buildCells(metric, results, mc)
        : { cells: [], legend: { kind: "bool" as const } },
    [metric, results, mc],
  );
  const anchorCoords = useMemo<[number, number][] | null>(
    () => coverage?.placements.map((p) => [p.x, p.y] as [number, number]) ?? null,
    [coverage],
  );
  const metricLabel = METRICS.find((m) => m.key === metric)?.label ?? "";

  const runMC = useCallback(async () => {
    setMcLoading(true);
    setMcError(null);
    try {
      setMc(await api.montecarlo());
    } catch (e) {
      setMcError(e instanceof Error ? e.message : String(e));
    } finally {
      setMcLoading(false);
    }
  }, []);

  const runWhatIf = useCallback(async (i: number) => {
    setWhatifLoading(i);
    try {
      setWhatif(await api.whatifRemove(i));
      setSelected(i);
    } finally {
      setWhatifLoading(null);
    }
  }, []);

  if (!results) {
    return (
      <div className="flex h-screen flex-col bg-bg">
        <Ribbon projectName={data.project.name} tool="select" onTool={() => {}} solving={loading} onResolve={onSolve} />
        <div className="flex min-h-0 flex-1">
          <IconRail active="results" onNavigate={onNavigate} />
          <main className="grid flex-1 place-items-center">
            <div className="max-w-sm rounded-xl border border-border bg-surface p-8 text-center shadow-card">
              <div className="mx-auto mb-4 grid h-12 w-12 place-items-center rounded-lg border border-gold/30 bg-gold/10">
                <Play className="h-5 w-5 text-gold" />
              </div>
              <h2 className="font-display text-lg font-semibold text-fg">No coverage yet</h2>
              <p className="mt-2 text-sm leading-relaxed text-fg-muted">
                Run the optimizer to compute the coverage heatmap, weak zones, and what-if
                analysis for this project.
              </p>
              <Button variant="primary" className="mt-5" disabled={loading} onClick={onSolve}>
                <Play className="h-4 w-4" /> {loading ? "Solving…" : "Run optimization"}
              </Button>
            </div>
          </main>
        </div>
        <StatusBar cursor={null} zoomPct={100} sitePass={null}
          candidates={data.preflight.candidates} gridPoints={data.preflight.grid_points}
          hardware={data.project.hardware_profile_id} onFit={() => {}} />
      </div>
    );
  }

  return (
    <div className="flex h-screen flex-col bg-bg">
      <Ribbon projectName={data.project.name} tool={tool} onTool={setTool} solving={loading || mcLoading} onResolve={onSolve} />
      <div className="flex min-h-0 flex-1">
        <IconRail active="results" onNavigate={onNavigate} />
        <AnalysisPanel
          metric={metric}
          onMetric={setMetric}
          mcReady={mc !== null}
          layers={layers}
          onToggle={(k) => setLayers((l) => ({ ...l, [k]: !l[k] }))}
        />
        <main aria-label="Coverage heatmap" className="relative min-w-0 flex-1">
          <BlueprintCanvas
            geometry={data.geometry}
            anchors={anchorCoords}
            projectName={data.project.name}
            selected={selected}
            onSelect={setSelected}
            onHover={setCursor}
            onZoom={setZoomPct}
            fitSignal={fitSignal}
            heatCells={cells}
            cellSize={results.grid_spacing_m}
            zoneLabels={
              layers.weakZones
                ? results.weak_zones.map((z) => ({
                    x: z.centroid[0],
                    y: z.centroid[1],
                    label: z.id,
                  }))
                : null
            }
            showAnchors={layers.anchors}
            anchorColor="#161616"
          />
        </main>
        <ResultsInspector
          metricLabel={metricLabel}
          legend={legend}
          mc={mc}
          mcLoading={mcLoading}
          mcError={mcError}
          onRunMC={runMC}
          weakZones={results.weak_zones}
          placements={coverage?.placements ?? []}
          whatif={whatif}
          whatifLoading={whatifLoading}
          onWhatIf={runWhatIf}
          onResetWhatIf={() => {
            setWhatif(null);
            setSelected(null);
          }}
        />
      </div>
      <StatusBar
        cursor={cursor}
        zoomPct={zoomPct}
        sitePass={coverage?.site_pass ?? null}
        candidates={data.preflight.candidates}
        gridPoints={data.preflight.grid_points}
        hardware={data.project.hardware_profile_id}
        onFit={() => setFitSignal((s) => s + 1)}
      />
    </div>
  );
}
