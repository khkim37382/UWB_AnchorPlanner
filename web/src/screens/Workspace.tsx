import { useMemo, useState } from "react";
import type { Coverage, Overview } from "@/lib/api";
import { IconRail } from "@/components/workspace/IconRail";
import { Ribbon } from "@/components/workspace/Ribbon";
import { ProjectTree } from "@/components/workspace/ProjectTree";
import { BlueprintCanvas } from "@/components/workspace/BlueprintCanvas";
import { PropertiesPanel } from "@/components/workspace/PropertiesPanel";
import { StatusBar } from "@/components/workspace/StatusBar";

interface Props {
  data: Overview;
  coverage: Coverage | null;
  coverageLoading: boolean;
  coverageError: string | null;
  onNavigate: (screen: string) => void;
  onSolve: () => void;
  onRunProfile: (grid: number, cand: number) => void;
}

export function Workspace({ data, coverage, coverageLoading, coverageError, onNavigate, onSolve, onRunProfile }: Props) {
  const [tool, setTool] = useState("select");
  const [selected, setSelected] = useState<number | null>(null);
  const [cursor, setCursor] = useState<{ x: number; y: number } | null>(null);
  const [zoomPct, setZoomPct] = useState(100);
  const [fitSignal, setFitSignal] = useState(0);

  const anchorCoords = useMemo<[number, number][] | null>(
    () => coverage?.placements.map((p) => [p.x, p.y] as [number, number]) ?? null,
    [coverage],
  );

  return (
    <div className="flex h-screen flex-col bg-bg">
      <Ribbon
        projectName={data.project.name}
        tool={tool}
        onTool={setTool}
        solving={coverageLoading}
        onResolve={onSolve}
      />
      <div className="flex min-h-0 flex-1">
        <IconRail active="overview" onNavigate={onNavigate} />
        <ProjectTree
          data={data}
          placements={coverage?.placements ?? null}
          selected={selected}
          onSelect={setSelected}
        />
        <main aria-label="Blueprint canvas" className="relative min-w-0 flex-1">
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
          {coverageLoading && (
            <div
              role="status"
              aria-live="polite"
              className="pointer-events-none absolute left-1/2 top-4 -translate-x-1/2 rounded-md border border-border bg-bg/85 px-3 py-1.5 font-mono text-[11px] text-gold backdrop-blur"
            >
              <span className="mr-2 inline-block h-1.5 w-1.5 animate-pulse rounded-full bg-gold align-middle" />
              Solving placement…
            </div>
          )}
        </main>
        <PropertiesPanel
          coverage={coverage}
          loading={coverageLoading}
          error={coverageError}
          selected={selected}
          onDeselect={() => setSelected(null)}
          onRunProfile={onRunProfile}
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
