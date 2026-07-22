import { useCallback, useEffect, useState } from "react";
import { Check, Plus, Trash2 } from "lucide-react";
import type { Overview, SettingsData } from "@/lib/api";
import { api } from "@/lib/api";
import { IconRail } from "@/components/workspace/IconRail";
import { Ribbon } from "@/components/workspace/Ribbon";
import { StatusBar } from "@/components/workspace/StatusBar";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface Props {
  data: Overview;
  sitePass: boolean | null;
  onNavigate: (s: string) => void;
  onApplied: () => void;
}

const inputCls =
  "h-8 w-20 rounded-md border border-border bg-surface-2 px-2 text-right font-mono text-[13px] text-fg focus:border-gold/60 focus:outline-none";
const selectCls =
  "h-8 rounded-md border border-border bg-surface-2 px-2 text-[13px] text-fg focus:border-gold/60 focus:outline-none";

function FieldRow({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between border-b border-border/60 py-2.5 last:border-0">
      <div>
        <div className="text-sm text-fg">{label}</div>
        {hint && <div className="text-[11px] text-fg-subtle">{hint}</div>}
      </div>
      {children}
    </div>
  );
}

function Num({ value, onChange, min = 0, step = 1 }: { value: number; onChange: (v: number) => void; min?: number; step?: number }) {
  return (
    <input type="number" className={inputCls} value={value} min={min} step={step}
      onChange={(e) => onChange(Number(e.target.value))} />
  );
}

function Toggle({ on, onClick }: { on: boolean; onClick: () => void }) {
  return (
    <button type="button" role="switch" aria-checked={on} onClick={onClick}
      className={cn("relative h-5 w-9 rounded-full transition-colors", on ? "bg-gold/80" : "border border-border-strong bg-surface-2")}>
      <span className={cn("absolute top-0.5 h-4 w-4 rounded-full bg-bg transition-all", on ? "left-4" : "left-0.5")} />
    </button>
  );
}

export function Settings({ data, sitePass, onNavigate, onApplied }: Props) {
  const [s, setS] = useState<SettingsData | null>(null);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    void api.settings().then(setS);
  }, []);

  const patch = useCallback((p: Partial<SettingsData>) => {
    setS((cur) => (cur ? { ...cur, ...p } : cur));
    setDirty(true);
    setSaved(false);
  }, []);

  const apply = useCallback(async () => {
    if (!s) return;
    setSaving(true);
    try {
      const next = await api.updateSettings(s);
      setS(next);
      setDirty(false);
      setSaved(true);
      onApplied();
    } finally {
      setSaving(false);
    }
  }, [s, onApplied]);

  return (
    <div className="flex h-screen flex-col bg-bg">
      <Ribbon projectName={data.project.name} tool="select" onTool={() => {}} solving={saving} />
      <div className="flex min-h-0 flex-1">
        <IconRail active="settings" onNavigate={onNavigate} />
        <div className="flex-1 overflow-y-auto">
          <div className="mx-auto max-w-3xl px-8 py-8">
            <div className="mb-6 flex items-end justify-between">
              <div>
                <div className="overline mb-2 text-gold/80">Project settings</div>
                <h1 className="font-display text-[28px] font-extrabold leading-none tracking-tight text-fg">
                  Targets &amp; constraints
                </h1>
                <p className="mt-2 max-w-prose text-sm text-fg-muted">
                  These feed the optimizer directly. Changing them invalidates the current
                  solve — re-run on the Optimize screen to see the effect.
                </p>
              </div>
              <Button variant="primary" disabled={!dirty || saving} onClick={apply}>
                {saved && !dirty ? <Check className="h-4 w-4" /> : null}
                {saving ? "Applying…" : saved && !dirty ? "Applied" : "Apply changes"}
              </Button>
            </div>

            {!s ? (
              <div className="py-20 text-center font-mono text-xs uppercase tracking-wider text-fg-subtle">
                Loading settings…
              </div>
            ) : (
              <div className="space-y-4">
                <Card>
                  <CardHeader><CardTitle>Coverage requirement</CardTitle></CardHeader>
                  <CardContent>
                    <FieldRow label="Required coverage" hint="Every grid point must be covered. The optimizer adds anchors until it is — or reports the points it can't reach.">
                      <select className={selectCls} value={s.coverage_mode} onChange={(e) => patch({ coverage_mode: e.target.value as SettingsData["coverage_mode"] })}>
                        <option value="full_pass">Full pass — every point</option>
                        <option value="no_outage">No outage — ≥3 anchors</option>
                      </select>
                    </FieldRow>
                    <p className="pt-2 text-[11px] leading-relaxed text-fg-subtle">
                      {s.coverage_mode === "full_pass"
                        ? "Strictest: every point must clear visibility, GDOP, angular spread, and all accuracy targets — the all-green map. May be infeasible near walls; the optimizer will then report which points it couldn't satisfy."
                        : "Every point must be detectable by at least 3 anchors (0% outage). Accuracy targets still gate the site at their configured area %."}
                    </p>
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader>
                    <CardTitle>Accuracy targets</CardTitle>
                    <button type="button" onClick={() =>
                      patch({ accuracy_targets: [...s.accuracy_targets, { percentile: 95, threshold_m: 0.3, required_area_pct: 95 }] })}
                      className="flex items-center gap-1 text-[12px] text-gold hover:text-gold-hover">
                      <Plus className="h-3.5 w-3.5" /> Add target
                    </button>
                  </CardHeader>
                  <CardContent>
                    <div className="mb-2 grid grid-cols-[1fr_1fr_1fr_auto] gap-2 px-1">
                      {["Percentile", "Threshold (m)", "Required area %", ""].map((h) => (
                        <span key={h} className="overline">{h}</span>
                      ))}
                    </div>
                    {s.accuracy_targets.map((t, i) => (
                      <div key={i} className="grid grid-cols-[1fr_1fr_1fr_auto] items-center gap-2 py-1">
                        <input type="number" className={inputCls + " w-full text-left"} value={t.percentile} min={1} max={99.99} step={1}
                          onChange={(e) => { const a = [...s.accuracy_targets]; a[i] = { ...t, percentile: Number(e.target.value) }; patch({ accuracy_targets: a }); }} />
                        <input type="number" className={inputCls + " w-full text-left"} value={t.threshold_m} min={0.01} step={0.05}
                          onChange={(e) => { const a = [...s.accuracy_targets]; a[i] = { ...t, threshold_m: Number(e.target.value) }; patch({ accuracy_targets: a }); }} />
                        <input type="number" className={inputCls + " w-full text-left"} value={t.required_area_pct} min={1} max={100} step={1}
                          onChange={(e) => { const a = [...s.accuracy_targets]; a[i] = { ...t, required_area_pct: Number(e.target.value) }; patch({ accuracy_targets: a }); }} />
                        <button type="button" disabled={s.accuracy_targets.length <= 1}
                          onClick={() => patch({ accuracy_targets: s.accuracy_targets.filter((_, j) => j !== i) })}
                          className="grid h-8 w-8 place-items-center rounded-md text-fg-subtle hover:bg-surface-2 hover:text-danger disabled:opacity-30">
                          <Trash2 className="h-4 w-4" />
                        </button>
                      </div>
                    ))}
                    <div className="mt-2 border-t border-border/60 pt-1">
                      <FieldRow label="Max outage area" hint="Enforced at 0% by the coverage requirement above.">
                        <span className="font-mono text-[12px] text-fg-subtle">0%</span>
                      </FieldRow>
                    </div>
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader><CardTitle>Visibility</CardTitle></CardHeader>
                  <CardContent>
                    <FieldRow label="Visibility mode">
                      <select className={selectCls} value={s.visibility_mode} onChange={(e) => patch({ visibility_mode: e.target.value })}>
                        <option value="mixed">mixed</option>
                        <option value="any_detectable">any_detectable</option>
                        <option value="los_only">los_only</option>
                      </select>
                    </FieldRow>
                    <FieldRow label="Required detectable"><Num value={s.required_detectable} onChange={(v) => patch({ required_detectable: v })} min={1} /></FieldRow>
                    <FieldRow label="Required LOS" hint="Ignored unless visibility mode is 'mixed'."><Num value={s.required_los} onChange={(v) => patch({ required_los: v })} /></FieldRow>
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader><CardTitle>Mounting</CardTitle></CardHeader>
                  <CardContent>
                    <FieldRow label="Ceiling mount" hint="Lets the optimizer place anchors on the ceiling over the tracking area — needed to cover enclosed rooms under line-of-sight.">
                      <Toggle on={s.ceiling_mount_enabled} onClick={() => patch({ ceiling_mount_enabled: !s.ceiling_mount_enabled })} />
                    </FieldRow>
                    {s.ceiling_mount_enabled && (
                      <>
                        <FieldRow label="Ceiling grid spacing" hint="Tighter spacing reaches small rooms; denser = slower solves.">
                          <span className="flex items-center gap-1"><Num value={s.ceiling_candidate_spacing_m} onChange={(v) => patch({ ceiling_candidate_spacing_m: v })} step={0.5} min={0.5} /><span className="font-mono text-[11px] text-fg-subtle">m</span></span>
                        </FieldRow>
                        <FieldRow label="Ceiling mount height">
                          <span className="flex items-center gap-1"><Num value={s.ceiling_mount_height_m} onChange={(v) => patch({ ceiling_mount_height_m: v })} step={0.5} min={0.5} /><span className="font-mono text-[11px] text-fg-subtle">m</span></span>
                        </FieldRow>
                      </>
                    )}
                    <p className="pt-2 text-[11px] leading-relaxed text-fg-subtle">
                      To exclude areas where ceiling mounting isn't possible (skylights, atria, high bays), draw them with the <span className="text-fg-muted">No ceiling</span> tool on the Annotate screen.
                    </p>
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader><CardTitle>Geometry quality</CardTitle></CardHeader>
                  <CardContent>
                    <FieldRow label="GDOP threshold"><Num value={s.gdop_threshold} onChange={(v) => patch({ gdop_threshold: v })} min={0.1} step={0.5} /></FieldRow>
                    <FieldRow label="Min angular spread" hint="Degrees of anchor angular diversity per point.">
                      <span className="flex items-center gap-1"><Num value={s.angular_spread_min_deg} onChange={(v) => patch({ angular_spread_min_deg: v })} step={5} /><span className="font-mono text-[11px] text-fg-subtle">°</span></span>
                    </FieldRow>
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader><CardTitle>Redundancy &amp; sampling</CardTitle></CardHeader>
                  <CardContent>
                    <FieldRow label="Redundancy mode" hint="'n_minus_1' keeps the site passing if any one anchor fails.">
                      <select className={selectCls} value={s.redundancy_mode} onChange={(e) => patch({ redundancy_mode: e.target.value })}>
                        <option value="none">none</option>
                        <option value="n_minus_1">n_minus_1</option>
                      </select>
                    </FieldRow>
                    <FieldRow label="Apply body shadow" hint="Adds ~5 dB orientation-averaged loss to every link.">
                      <Toggle on={s.body_shadow_enabled} onClick={() => patch({ body_shadow_enabled: !s.body_shadow_enabled })} />
                    </FieldRow>
                    <FieldRow label="Grid / candidate spacing" hint="Set per run via the Optimize speed presets.">
                      <span className="font-mono text-[12px] text-fg-subtle">{s.grid_spacing_m} m · {s.wall_candidate_spacing_m} m</span>
                    </FieldRow>
                  </CardContent>
                </Card>
              </div>
            )}
          </div>
        </div>
      </div>
      <StatusBar cursor={null} zoomPct={100} sitePass={sitePass}
        candidates={data.preflight.candidates} gridPoints={data.preflight.grid_points}
        hardware={data.project.hardware_profile_id} onFit={() => {}} />
    </div>
  );
}
