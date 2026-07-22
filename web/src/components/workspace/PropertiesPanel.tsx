import { Play, X } from "lucide-react";
import type { Coverage } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { formatCurrency, percentileLabel } from "@/lib/format";

function Field({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between py-1.5">
      <span className="text-[13px] text-fg-muted">{label}</span>
      <span className="font-mono text-[13px] tabular-nums text-fg">{value}</span>
    </div>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="border-b border-border px-4 py-3.5 last:border-0">
      <div className="overline mb-2">{title}</div>
      {children}
    </div>
  );
}

interface Props {
  coverage: Coverage | null;
  loading: boolean;
  error: string | null;
  selected: number | null;
  onDeselect: () => void;
  onRunProfile: (grid: number, cand: number) => void;
}

// Speed profiles — same grid / candidate spacing as the original mvp.
const PROFILES = [
  { label: "Fast", grid: 4, cand: 10 },
  { label: "Medium", grid: 3, cand: 8 },
  { label: "Slow", grid: 2, cand: 5 },
];

export function PropertiesPanel({ coverage, loading, error, selected, onDeselect, onRunProfile }: Props) {
  const anchor = selected !== null ? coverage?.placements[selected] : undefined;

  return (
    <aside className="flex w-[304px] shrink-0 flex-col border-l border-border bg-surface/50">
      <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
        <span className="overline">{anchor ? `Anchor A${selected! + 1}` : "Inspector"}</span>
        {anchor ? (
          <button
            type="button"
            onClick={onDeselect}
            className="flex items-center gap-1 font-mono text-[11px] text-fg-subtle hover:text-fg"
          >
            <X className="h-3 w-3" /> clear
          </button>
        ) : (
          coverage && (
            <Badge tone={coverage.site_pass ? "success" : "danger"}>
              {coverage.site_pass ? "Site pass" : "Site fail"}
            </Badge>
          )
        )}
      </div>

      <div className="flex-1 overflow-y-auto">
        {anchor ? (
          /* ── selected anchor ──────────────────────────── */
          <>
            <Section title="Identity">
              <Field label="ID" value={anchor.id} />
              <Field label="Mount" value={anchor.mount_type} />
              <Field label="Source" value={anchor.source} />
            </Section>
            <Section title="Position (m)">
              <Field label="X" value={anchor.x.toFixed(3)} />
              <Field label="Y" value={anchor.y.toFixed(3)} />
              <Field label="Z" value={anchor.z.toFixed(3)} />
            </Section>
            <Section title="Role">
              <p className="text-[13px] leading-relaxed text-fg-muted">
                One of {coverage?.anchors} anchors in the committed solution. Use
                Results → what-if to test removing or banning it.
              </p>
            </Section>
          </>
        ) : error ? (
          <Section title="Coverage">
            <p className="text-[13px] leading-relaxed text-danger">
              Coverage solve failed. The schematic shows geometry only.
            </p>
            <p className="mt-2 font-mono text-[11px] text-fg-subtle">{error}</p>
          </Section>
        ) : loading ? (
          /* ── solving skeleton ─────────────────────────── */
          <Section title="Coverage">
            <Skeleton className="h-10 w-28" />
            <Skeleton className="mt-3 h-2 w-full" />
            <Skeleton className="mt-4 h-12 w-full" />
            <Skeleton className="mt-2 h-12 w-full" />
          </Section>
        ) : !coverage ? (
          /* ── not solved yet — pick a speed profile ─────── */
          <Section title="Run optimization">
            <p className="text-[13px] leading-relaxed text-fg-muted">
              No solve yet. Pick a speed profile to place anchors and compute coverage.
            </p>
            <div className="mt-3 space-y-1.5">
              {PROFILES.map((p) => (
                <button
                  key={p.label}
                  type="button"
                  onClick={() => onRunProfile(p.grid, p.cand)}
                  className="flex w-full items-center justify-between rounded-md border border-border bg-surface-2/50 px-3 py-2 text-[13px] text-fg transition-colors hover:border-gold/50 hover:bg-gold/10"
                >
                  <span className="flex items-center gap-2">
                    <Play className="h-3.5 w-3.5 text-gold" />
                    {p.label}
                  </span>
                  <span className="font-mono text-[11px] text-fg-subtle">
                    grid {p.grid} m
                  </span>
                </button>
              ))}
            </div>
            <p className="mt-2.5 text-[11px] text-fg-subtle">
              More profiles + parameters on the Optimize tab.
            </p>
          </Section>
        ) : (
          /* ── coverage analysis ────────────────────────── */
          <>
            <Section title="Coverage">
              <div className="flex items-end gap-1.5">
                <span className="font-display text-[36px] font-bold leading-none tabular-nums text-success">
                  {coverage.pass_pct.toFixed(1)}
                </span>
                <span className="pb-1 font-display text-lg font-semibold text-fg-muted">%</span>
                <span className="ml-auto pb-1 font-mono text-[11px] text-fg-subtle">
                  {coverage.fidelity}
                </span>
              </div>
              <div className="mt-2.5 h-1.5 w-full overflow-hidden rounded-full bg-surface-2">
                <div
                  className="h-full rounded-full bg-success transition-all duration-700"
                  style={{ width: `${coverage.pass_pct}%` }}
                />
              </div>
            </Section>

            <Section title="Accuracy targets">
              <div className="space-y-2.5">
                {coverage.per_target.map((t, i) => (
                  <div key={i}>
                    <div className="flex items-center justify-between">
                      <span className="font-mono text-[13px] text-fg">
                        {percentileLabel(t.percentile)} ≤ {t.threshold_m} m
                      </span>
                      <Badge tone={t.passes ? "success" : "danger"}>
                        {t.passes ? "Pass" : "Fail"}
                      </Badge>
                    </div>
                    <div className="mt-1.5 flex items-center gap-2">
                      <div className="h-1 flex-1 overflow-hidden rounded-full bg-surface-2">
                        <div
                          className={t.passes ? "h-full bg-success" : "h-full bg-danger"}
                          style={{ width: `${Math.min(100, t.area_pct_passing)}%` }}
                        />
                      </div>
                      <span className="font-mono text-[11px] text-fg-subtle">
                        {t.area_pct_passing}% / {t.required_area_pct}%
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </Section>

            <Section title="Solution">
              <Field label="Anchors" value={coverage.anchors} />
              <Field label="Install cost" value={formatCurrency(coverage.cost, coverage.currency)} />
              <Field label="Outage area" value={`${coverage.outage_pct}%`} />
              <Field label="Visibility" value={`${coverage.visibility_pct}%`} />
              <Field label="GDOP pass" value={`${coverage.gdop_pct}%`} />
              <Field label="Solve time" value={`${coverage.elapsed_s}s`} />
            </Section>
          </>
        )}
      </div>
    </aside>
  );
}
