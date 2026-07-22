import { Maximize2 } from "lucide-react";
import { cn } from "@/lib/utils";

interface Props {
  cursor: { x: number; y: number } | null;
  zoomPct: number;
  sitePass: boolean | null;
  candidates: number;
  gridPoints: number;
  hardware: string;
  onFit: () => void;
}

function Sep() {
  return <span className="h-3 w-px bg-border" />;
}

export function StatusBar({
  cursor,
  zoomPct,
  sitePass,
  candidates,
  gridPoints,
  hardware,
  onFit,
}: Props) {
  return (
    <footer className="flex h-7 shrink-0 items-center justify-between border-t border-border bg-surface/70 px-3 font-mono text-[11px] text-fg-subtle">
      <div className="flex items-center gap-3">
        <span className="tabular-nums text-fg-muted">
          X {cursor ? cursor.x.toFixed(1) : "—"}
          <span className="px-1.5 text-fg-subtle">Y</span>
          {cursor ? cursor.y.toFixed(1) : "—"}
          <span className="pl-1 text-fg-subtle"> m</span>
        </span>
        <Sep />
        <span>grid 1 m · 5 m</span>
        <Sep />
        {sitePass !== null && (
          <span
            className={cn(
              "flex items-center gap-1.5 uppercase tracking-wider",
              sitePass ? "text-success" : "text-danger",
            )}
          >
            <span className={cn("h-1.5 w-1.5 rounded-full", sitePass ? "bg-success" : "bg-danger")} />
            site {sitePass ? "pass" : "fail"}
          </span>
        )}
      </div>

      <div className="flex items-center gap-3">
        <span>{hardware}</span>
        <Sep />
        <span>{candidates} cand · {gridPoints} pts</span>
        <Sep />
        <span className="tabular-nums text-fg-muted">{zoomPct}%</span>
        <button
          type="button"
          onClick={onFit}
          title="Fit to view"
          className="flex items-center gap-1 rounded px-1.5 py-0.5 hover:bg-surface-2 hover:text-fg-muted"
        >
          <Maximize2 className="h-3 w-3" />
          Fit
        </button>
      </div>
    </footer>
  );
}
