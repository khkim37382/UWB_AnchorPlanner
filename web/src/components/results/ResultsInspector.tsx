import { Play, RotateCcw, TriangleAlert } from "lucide-react";
import type { AnchorPlacement, MonteCarlo, WeakZone, WhatIf } from "@/lib/api";
import type { Legend } from "@/lib/metrics";
import { Badge, type BadgeProps } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

function Section({ title, right, children }: { title: string; right?: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="border-b border-border px-4 py-3.5 last:border-0">
      <div className="mb-2 flex items-center justify-between">
        <span className="overline">{title}</span>
        {right}
      </div>
      {children}
    </div>
  );
}

function Field({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between py-1">
      <span className="text-[13px] text-fg-muted">{label}</span>
      <span className="font-mono text-[13px] tabular-nums text-fg">{value}</span>
    </div>
  );
}

const sevTone: Record<string, BadgeProps["tone"]> = {
  high: "danger",
  medium: "warning",
  low: "sky",
};

interface Props {
  metricLabel: string;
  legend: Legend;
  mc: MonteCarlo | null;
  mcLoading: boolean;
  mcError: string | null;
  onRunMC: () => void;
  weakZones: WeakZone[];
  placements: AnchorPlacement[];
  whatif: WhatIf | null;
  whatifLoading: number | null;
  onWhatIf: (i: number) => void;
  onResetWhatIf: () => void;
}

export function ResultsInspector({
  metricLabel,
  legend,
  mc,
  mcLoading,
  mcError,
  onRunMC,
  weakZones,
  placements,
  whatif,
  whatifLoading,
  onWhatIf,
  onResetWhatIf,
}: Props) {
  return (
    <aside aria-label="Results inspector" className="flex w-[320px] shrink-0 flex-col border-l border-border bg-surface/50">
      <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
        <span className="overline">Inspector</span>
      </div>
      <div className="flex-1 overflow-y-auto">
        {/* legend */}
        <Section title={`Legend · ${metricLabel}`}>
          {legend.chips && (
            <div className="mb-2 flex flex-wrap gap-x-4 gap-y-1">
              {legend.chips.map((c) => (
                <span key={c.label} className="flex items-center gap-1.5 text-xs text-fg-muted">
                  <span className="h-2.5 w-2.5 rounded-[2px]" style={{ background: c.color }} />
                  {c.label}
                </span>
              ))}
            </div>
          )}
          {legend.gradient && (
            <>
              <div className="h-2 w-full rounded-full" style={{ background: legend.gradient }} />
              <div className="mt-1 flex justify-between font-mono text-[10px] text-fg-subtle">
                <span>{legend.left}</span>
                {legend.mid && <span>{legend.mid}</span>}
                <span>{legend.right}</span>
              </div>
            </>
          )}
          {legend.note && <p className="mt-2 text-[11px] text-fg-subtle">{legend.note}</p>}
        </Section>

        {/* monte carlo */}
        <Section
          title="Monte Carlo validation"
          right={mc ? <Badge tone={mc.passes_site ? "success" : "danger"}>{mc.passes_site ? "Pass" : "Fail"}</Badge> : undefined}
        >
          {mcLoading ? (
            <div className="flex items-center gap-2 py-1 text-[13px] text-fg-muted">
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-gold" />
              Running trials… (~10 s)
            </div>
          ) : mcError ? (
            <p className="text-[13px] text-danger">{mcError}</p>
          ) : !mc ? (
            <>
              <p className="mb-2.5 text-[13px] leading-relaxed text-fg-muted">
                Confirm the CRLB prediction with a 120-trial simulation of observed errors.
              </p>
              <Button variant="secondary" size="sm" onClick={onRunMC}>
                <Play className="h-4 w-4" />
                Run Monte Carlo
              </Button>
            </>
          ) : (
            <>
              <Field label="Median p90" value={`${mc.median_p90_cm} cm`} />
              <Field label="Worst p90" value={`${mc.worst_p90_cm} cm`} />
              <Field label="Outage" value={`${mc.outage_pct}%`} />
              <Field label="Trials" value={`${mc.n_trials} · ${mc.elapsed_s}s`} />
              <div className="mt-2 space-y-1.5">
                {mc.per_target.map((t, i) => (
                  <div key={i} className="flex items-center justify-between">
                    <span className="font-mono text-[12px] text-fg-muted">
                      p{Math.round(t.percentile)} ≤ {t.threshold_m} m
                    </span>
                    <span className="font-mono text-[11px] text-fg-subtle">
                      {t.area_pct_passing}% / {t.required_area_pct}%
                    </span>
                  </div>
                ))}
              </div>
              {!mc.passes_site && (
                <p className="mt-2 text-[11px] leading-relaxed text-warning">
                  Observed errors fall below target — CRLB was optimistic here. Map a
                  Monte Carlo metric on the left to see where.
                </p>
              )}
            </>
          )}
        </Section>

        {/* weak zones */}
        <Section title="Weak zones" right={<span className="font-mono text-[11px] text-fg-subtle">{weakZones.length}</span>}>
          {weakZones.length === 0 ? (
            <p className="text-[13px] text-success">No weak zones — every grid point passes.</p>
          ) : (
            <div className="space-y-2.5">
              {weakZones.map((z) => (
                <div key={z.id} className="rounded-lg border border-border bg-surface-2/50 p-2.5">
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-[12px] text-fg">{z.id}</span>
                    <Badge tone={sevTone[z.severity] ?? "neutral"}>{z.severity}</Badge>
                  </div>
                  <div className="mt-1 flex items-center gap-2 text-[11px] text-fg-subtle">
                    <TriangleAlert className="h-3 w-3 text-warning" />
                    {z.dominant_fail} · {z.area_m2} m² · {z.failing_points} pt
                  </div>
                  <p className="mt-1.5 text-[12px] leading-snug text-fg-muted">{z.suggested_fix}</p>
                </div>
              ))}
            </div>
          )}
        </Section>

        {/* what-if */}
        <Section
          title="What-if · remove"
          right={whatif ? (
            <button type="button" onClick={onResetWhatIf} className="flex items-center gap-1 font-mono text-[11px] text-fg-subtle hover:text-fg">
              <RotateCcw className="h-3 w-3" /> reset
            </button>
          ) : undefined}
        >
          {whatif && (
            <div className={`mb-3 rounded-lg border p-2.5 ${whatif.site_pass ? "border-success/25 bg-success/5" : "border-danger/25 bg-danger/5"}`}>
              <div className="text-[12px] font-medium text-fg">
                Without A{whatif.removed_index + 1}
                <span className="ml-1 font-mono text-[11px] text-fg-subtle">({whatif.removed_id})</span>
              </div>
              <div className="mt-1.5 flex items-center gap-3 font-mono text-[12px]">
                <span className="text-fg">{whatif.pass_pct}%</span>
                <span className={whatif.delta_pass < 0 ? "text-danger" : "text-success"}>
                  {whatif.delta_pass > 0 ? "+" : ""}{whatif.delta_pass}%
                </span>
                <Badge tone={whatif.site_pass ? "success" : "danger"}>
                  {whatif.site_pass ? "Still passes" : "Breaks site"}
                </Badge>
              </div>
              {whatif.breaks.length > 0 && (
                <ul className="mt-2 space-y-1">
                  {whatif.breaks.map((b, i) => (
                    <li key={i} className="text-[11px] leading-snug text-fg-muted">• {b}</li>
                  ))}
                </ul>
              )}
            </div>
          )}
          <p className="mb-2 text-[12px] text-fg-subtle">Drop an anchor and re-evaluate instantly.</p>
          <div className="space-y-0.5">
            {placements.map((p, i) => (
              <div
                key={p.id}
                className={`flex items-center justify-between rounded-md px-2 py-1 ${whatif?.removed_index === i ? "bg-surface-2" : ""}`}
              >
                <span className="font-mono text-[12px] text-fg-muted">
                  A{i + 1}
                  <span className="ml-2 text-fg-subtle">{p.x.toFixed(1)}, {p.y.toFixed(1)}</span>
                </span>
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-6 px-2 text-[11px]"
                  disabled={whatifLoading !== null}
                  onClick={() => onWhatIf(i)}
                >
                  {whatifLoading === i ? "…" : "Remove"}
                </Button>
              </div>
            ))}
          </div>
        </Section>
      </div>
    </aside>
  );
}
