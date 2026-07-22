import { Anchor, Check, Layers, TriangleAlert } from "lucide-react";
import { METRICS, type MetricKey } from "@/lib/metrics";
import { cn } from "@/lib/utils";

interface Props {
  metric: MetricKey;
  onMetric: (m: MetricKey) => void;
  mcReady: boolean;
  layers: { anchors: boolean; weakZones: boolean };
  onToggle: (k: "anchors" | "weakZones") => void;
}

export function AnalysisPanel({ metric, onMetric, mcReady, layers, onToggle }: Props) {
  const groups = ["CRLB", "Monte Carlo"] as const;
  return (
    <aside aria-label="Analysis controls" className="flex w-[252px] shrink-0 flex-col border-r border-border bg-surface/50">
      <div className="flex items-center justify-between border-b border-border px-3.5 py-2.5">
        <span className="overline">Analysis</span>
        <Layers className="h-3.5 w-3.5 text-fg-subtle" />
      </div>
      <div className="flex-1 overflow-y-auto p-3">
        {groups.map((g) => (
          <div key={g} className="mb-4">
            <div className="overline mb-1.5 px-1">{g} metric</div>
            <div className="space-y-0.5">
              {METRICS.filter((m) => m.group === g).map((m) => {
                const disabled = Boolean(m.needsMC) && !mcReady;
                const active = metric === m.key;
                return (
                  <button
                    key={m.key}
                    type="button"
                    disabled={disabled}
                    title={disabled ? "Run Monte Carlo first" : undefined}
                    onClick={() => onMetric(m.key)}
                    className={cn(
                      "flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-[13px] transition-colors",
                      active
                        ? "bg-gold/10 text-gold"
                        : disabled
                          ? "cursor-not-allowed text-fg-subtle/50"
                          : "text-fg-muted hover:bg-surface-2/60 hover:text-fg",
                    )}
                  >
                    <span
                      className={cn(
                        "h-1.5 w-1.5 rounded-full",
                        active ? "bg-gold" : "bg-fg-subtle/40",
                      )}
                    />
                    {m.label}
                    {disabled && <span className="ml-auto font-mono text-[10px]">locked</span>}
                  </button>
                );
              })}
            </div>
          </div>
        ))}

        <div className="mt-2 border-t border-border pt-3">
          <div className="overline mb-1.5 px-1">Layers</div>
          <Toggle
            icon={<Anchor className="h-4 w-4" />}
            label="Anchors"
            on={layers.anchors}
            onClick={() => onToggle("anchors")}
          />
          <Toggle
            icon={<TriangleAlert className="h-4 w-4" />}
            label="Weak zones"
            on={layers.weakZones}
            onClick={() => onToggle("weakZones")}
          />
        </div>
      </div>
    </aside>
  );
}

function Toggle({
  icon,
  label,
  on,
  onClick,
}: {
  icon: React.ReactNode;
  label: string;
  on: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      onClick={onClick}
      className="flex w-full items-center gap-2.5 rounded-md px-2.5 py-1.5 text-[13px] text-fg-muted hover:bg-surface-2/60"
    >
      <span className={on ? "text-gold" : "text-fg-subtle"}>{icon}</span>
      <span className="flex-1 text-left">{label}</span>
      <span
        className={cn(
          "grid h-4 w-4 place-items-center rounded border",
          on ? "border-gold bg-gold/15 text-gold" : "border-border-strong text-transparent",
        )}
      >
        <Check className="h-3 w-3" strokeWidth={3} />
      </span>
    </button>
  );
}
