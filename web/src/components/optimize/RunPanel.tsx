import { AlertTriangle, CheckCircle2, Play, ShieldCheck, Timer, XCircle } from "lucide-react";
import type { OptimizeResult } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { formatCurrency } from "@/lib/format";

type Tone = "success" | "warning" | "danger";

interface Outcome {
  tone: Tone;
  badge: string;
  title: string;
  detail: string;
  caption: string;
}

// Translate the solver's raw termination reason + pass state into a plain-language
// outcome. The key distinction: a passing run reports the *minimum* anchors needed,
// while a failing run reports the best partial layout and why full coverage wasn't
// reachable — so the user knows whether to trust the count or change a constraint.
function interpretOutcome(r: OptimizeResult): Outcome {
  if (r.site_pass) {
    return {
      tone: "success",
      badge: "Goal reached",
      title: `Fewest anchors for ${r.pass_pct}% coverage`,
      detail:
        "The solver stopped the instant full coverage was reached — this is the minimum it needed, not a target you set. Positions are shown on the canvas.",
      caption: "minimum for full coverage",
    };
  }
  if (r.termination === "empty_candidates") {
    return {
      tone: "danger",
      badge: "No candidates",
      title: "No mounting positions available",
      detail:
        "There are no candidate anchor locations. Add walls, draw a tracking zone, or enable ceiling mounting in Settings, then run again.",
      caption: "no anchors placed",
    };
  }
  if (r.termination === "max_anchors") {
    return {
      tone: "warning",
      badge: "Hit anchor cap",
      title: `Stopped at the anchor cap — ${r.pass_pct}% coverage`,
      detail:
        "The solver reached the anchor cap before full coverage. Raise the cap, or fix feasibility (lower Min spacing / reduce required LOS) and run again.",
      caption: "capped — not the minimum",
    };
  }
  // no_improvement: no remaining candidate improves coverage → genuinely infeasible.
  return {
    tone: "danger",
    badge: "Goal not reachable",
    title: `100% not reachable here — best is ${r.pass_pct}%`,
    detail:
      "No additional anchor improves coverage, so full coverage isn't feasible under the current constraints. This is almost always line-of-sight: lower Min spacing so anchors can pack into small rooms, or reduce required LOS in Settings, then run again.",
    caption: "best achievable",
  };
}

const TONE_STYLES: Record<Tone, { box: string; icon: string; Icon: typeof CheckCircle2 }> = {
  success: { box: "border-success/30 bg-success/10", icon: "text-success", Icon: CheckCircle2 },
  warning: { box: "border-warning/30 bg-warning/10", icon: "text-warning", Icon: AlertTriangle },
  danger: { box: "border-danger/30 bg-danger/10", icon: "text-danger", Icon: XCircle },
};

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

interface Props {
  candidates: number;
  gridPoints: number;
  blockers: number;
  warnings: number;
  estLabel: string;
  running: boolean;
  result: OptimizeResult | null;
  error: string | null;
  onRun: () => void;
}

export function RunPanel({
  candidates,
  gridPoints,
  blockers,
  warnings,
  estLabel,
  running,
  result,
  error,
  onRun,
}: Props) {
  return (
    <aside aria-label="Run console" className="flex w-[320px] shrink-0 flex-col border-l border-border bg-surface/50">
      <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
        <span className="overline">Run</span>
        <Badge tone={blockers === 0 ? "success" : "danger"}>
          {blockers === 0 ? "Ready" : `${blockers} blocker`}
        </Badge>
      </div>
      <div className="flex-1 overflow-y-auto">
        <Section title="Pre-flight">
          <Field label="Candidates" value={candidates} />
          <Field label="Grid points" value={gridPoints} />
          <Field
            label="Blockers"
            value={
              <span className="inline-flex items-center gap-1.5">
                {blockers === 0 && <ShieldCheck className="h-3.5 w-3.5 text-success" />}
                {blockers}
              </span>
            }
          />
          <Field
            label="Warnings"
            value={
              <span className="inline-flex items-center gap-1.5">
                {warnings === 0 && <CheckCircle2 className="h-3.5 w-3.5 text-success" />}
                {warnings}
              </span>
            }
          />
        </Section>

        <Section title="Optimize">
          <Button
            variant="primary"
            className="w-full"
            disabled={running || blockers > 0}
            onClick={onRun}
          >
            <Play className="h-4 w-4" />
            {running ? "Optimizing…" : "Run optimization"}
          </Button>
          {running ? (
            <div className="mt-3">
              <div className="h-1 w-full overflow-hidden rounded-full bg-surface-2">
                <div className="h-full w-1/4 rounded-full bg-gold animate-indeterminate" />
              </div>
              <p className="mt-2 font-mono text-[11px] text-fg-subtle">
                Greedy construction → refinement → n−1 verify…
              </p>
            </div>
          ) : (
            <p className="mt-2.5 text-[11px] leading-relaxed text-fg-subtle">
              Estimated {estLabel} on this machine. Greedy minimizes anchor count, then
              local search trims cost.
            </p>
          )}
          {error && <p className="mt-2 text-[12px] text-danger">{error}</p>}
        </Section>

        {result && (() => {
          const outcome = interpretOutcome(result);
          const style = TONE_STYLES[outcome.tone];
          const OutcomeIcon = style.Icon;
          return (
          <>
            <Section
              title="Result"
              right={<Badge tone={outcome.tone}>{outcome.badge}</Badge>}
            >
              <div className={cn("mb-3 rounded-lg border px-3 py-2.5", style.box)}>
                <div className="flex items-start gap-2">
                  <OutcomeIcon className={cn("mt-0.5 h-4 w-4 shrink-0", style.icon)} strokeWidth={2} />
                  <div>
                    <p className="text-[13px] font-medium text-fg">{outcome.title}</p>
                    <p className="mt-0.5 text-[11px] leading-relaxed text-fg-muted">{outcome.detail}</p>
                  </div>
                </div>
              </div>
              <div className="mb-2 flex items-end gap-1.5">
                <span className="font-display text-[32px] font-bold leading-none tabular-nums text-gold">
                  {result.anchors}
                </span>
                <span className="pb-1 text-[13px] text-fg-muted">anchors</span>
                <span className="ml-auto pb-1 font-mono text-[11px] text-fg-subtle">
                  {outcome.caption}
                </span>
              </div>
              <Field label="Coverage" value={`${result.pass_pct}%`} />
              <Field label="Install cost" value={formatCurrency(result.cost, result.currency)} />
              <Field label="Outage" value={`${result.outage_pct}%`} />
              <Field label="Visibility" value={`${result.visibility_pct}%`} />
              <Field label="GDOP pass" value={`${result.gdop_pct}%`} />
            </Section>

            <Section title="Accuracy targets">
              <div className="space-y-1.5">
                {result.per_target.map((t, i) => (
                  <div key={i} className="flex items-center justify-between">
                    <span className="font-mono text-[12px] text-fg-muted">
                      p{Math.round(t.percentile)} ≤ {t.threshold_m} m
                    </span>
                    <Badge tone={t.passes ? "success" : "danger"}>
                      {t.area_pct_passing}%
                    </Badge>
                  </div>
                ))}
              </div>
            </Section>

            <Section title="Stage timings" right={<Timer className="h-3.5 w-3.5 text-fg-subtle" />}>
              <Field label="Physics table" value={`${result.timings.physics_table_s}s`} />
              <Field label="Greedy" value={`${result.timings.greedy_s}s`} />
              <Field label="Refinement" value={`${result.timings.refine_s}s`} />
              <Field label="Redundancy" value={`${result.timings.redundancy_s}s`} />
              <Field label="Total" value={`${result.elapsed_s}s`} />
            </Section>
          </>
          );
        })()}
      </div>
    </aside>
  );
}
