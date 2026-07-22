import { Rabbit, Scale, Turtle, Zap, type LucideIcon } from "lucide-react";
import { cn } from "@/lib/utils";

export interface Preset {
  key: string;
  label: string;
  icon: LucideIcon;
  grid: number;
  cand: number;
  est: string;
  blurb: string;
}

export const PRESETS: Preset[] = [
  { key: "xfast", label: "Incredibly fast", icon: Rabbit, grid: 6, cand: 16, est: "~2 s", blurb: "Rough preview — surface blockers in seconds." },
  { key: "fast", label: "Fast", icon: Zap, grid: 4, cand: 10, est: "~4 s", blurb: "Quick iterations while tuning the site." },
  { key: "medium", label: "Medium", icon: Scale, grid: 3, cand: 8, est: "~9 s", blurb: "Balanced speed and resolution." },
  { key: "accurate", label: "Slow / accurate", icon: Turtle, grid: 2, cand: 5, est: "~22 s", blurb: "High-resolution final run before export." },
];

function NumberField({
  label,
  value,
  onChange,
  min,
  step,
  suffix,
}: {
  label: string;
  value: number;
  onChange: (v: number) => void;
  min: number;
  step: number;
  suffix?: string;
}) {
  return (
    <label className="flex items-center justify-between py-1.5">
      <span className="text-[13px] text-fg-muted">{label}</span>
      <span className="flex items-center gap-1">
        <input
          type="number"
          value={value}
          min={min}
          step={step}
          onChange={(e) => onChange(Number(e.target.value))}
          className="h-7 w-16 rounded-md border border-border bg-surface-2 px-2 text-right font-mono text-[13px] text-fg focus:border-gold/60 focus:outline-none"
        />
        {suffix && <span className="font-mono text-[11px] text-fg-subtle">{suffix}</span>}
      </span>
    </label>
  );
}

interface Props {
  active: string;
  onSelect: (key: string) => void;
  maxAnchors: number;
  onMaxAnchors: (v: number) => void;
  minSpacing: number;
  onMinSpacing: (v: number) => void;
  refine: boolean;
  onRefine: (v: boolean) => void;
}

export function SolverPanel({
  active,
  onSelect,
  maxAnchors,
  onMaxAnchors,
  minSpacing,
  onMinSpacing,
  refine,
  onRefine,
}: Props) {
  return (
    <aside aria-label="Solver settings" className="flex w-[268px] shrink-0 flex-col border-r border-border bg-surface/50">
      <div className="flex items-center justify-between border-b border-border px-3.5 py-2.5">
        <span className="overline">Solver</span>
      </div>
      <div className="flex-1 overflow-y-auto p-3">
        <div className="overline mb-2 px-1">Speed preset</div>
        <div className="space-y-1.5">
          {PRESETS.map((p) => {
            const Icon = p.icon;
            const isActive = p.key === active;
            return (
              <button
                key={p.key}
                type="button"
                aria-pressed={isActive}
                onClick={() => onSelect(p.key)}
                className={cn(
                  "w-full rounded-lg border px-3 py-2.5 text-left transition-colors",
                  isActive
                    ? "border-gold/50 bg-gold/10"
                    : "border-border bg-surface-2/40 hover:border-border-strong",
                )}
              >
                <div className="flex items-center gap-2">
                  <Icon className={cn("h-4 w-4", isActive ? "text-gold" : "text-fg-subtle")} strokeWidth={2} />
                  <span className={cn("text-[13px] font-medium", isActive ? "text-fg" : "text-fg-muted")}>
                    {p.label}
                  </span>
                  <span className="ml-auto font-mono text-[11px] text-fg-subtle">{p.est}</span>
                </div>
                <div className="mt-1 pl-6 font-mono text-[10px] text-fg-subtle">
                  grid {p.grid} m · cand {p.cand} m
                </div>
                <p className="mt-1 pl-6 text-[11px] leading-snug text-fg-subtle">{p.blurb}</p>
              </button>
            );
          })}
        </div>

        <div className="mt-4 border-t border-border pt-3">
          <div className="overline mb-1 px-1">Parameters</div>
          <p className="mb-2 px-1 text-[11px] leading-relaxed text-fg-subtle">
            The solver places the fewest anchors that reach full coverage and stops there.
            These are limits, not targets.
          </p>
          <NumberField label="Anchor cap" value={maxAnchors} onChange={onMaxAnchors} min={1} step={5} />
          <NumberField label="Min spacing" value={minSpacing} onChange={onMinSpacing} min={0} step={1} suffix="m" />
          <button
            type="button"
            role="switch"
            aria-checked={refine}
            onClick={() => onRefine(!refine)}
            className="flex w-full items-center justify-between py-1.5 text-[13px] text-fg-muted"
          >
            <span>Local-search refinement</span>
            <span
              className={cn(
                "relative h-4 w-7 rounded-full transition-colors",
                refine ? "bg-gold/80" : "bg-surface-2 border border-border-strong",
              )}
            >
              <span
                className={cn(
                  "absolute top-0.5 h-3 w-3 rounded-full bg-bg transition-all",
                  refine ? "left-3.5" : "left-0.5",
                )}
              />
            </span>
          </button>
        </div>
      </div>
    </aside>
  );
}
