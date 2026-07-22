import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  Boxes,
  CheckCircle2,
  Layers,
  Play,
  RotateCcw,
  Upload,
  XCircle,
} from "lucide-react";
import { api, type Effort, type OptimizeResult, type ScanSummary } from "@/lib/api";
import { Scene } from "@/scene/Scene";
import { cn } from "@/lib/utils";

const num = (n: number) => n.toLocaleString("en-US");

export default function App() {
  const [summary, setSummary] = useState<ScanSummary | null>(null);
  const [points, setPoints] = useState<Float32Array | null>(null);
  const [result, setResult] = useState<OptimizeResult | null>(null);
  const [uploading, setUploading] = useState(false);
  const [optimizing, setOptimizing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [effort, setEffort] = useState<Effort>("balanced");
  const [maxAnchors, setMaxAnchors] = useState(80);
  const [minSep, setMinSep] = useState(2.0);
  const [fineRes, setFineRes] = useState(1.5);
  const [refine, setRefine] = useState(true);

  // DWM3000 RF model (datasheet Rev B)
  const [channel, setChannel] = useState(5);
  const [antennaModel, setAntennaModel] = useState<"monopole" | "omni">("monopole");
  const [wallMaterial, setWallMaterial] = useState("generic");
  const [requiredLos, setRequiredLos] = useState(3);
  const [requiredDetectable, setRequiredDetectable] = useState(4);

  const [showCloud, setShowCloud] = useState(true);
  const [dotSize, setDotSize] = useState(0.07);
  const [showCandidates, setShowCandidates] = useState(true);
  const [showCoverage, setShowCoverage] = useState(true);
  const [showRoof, setShowRoof] = useState(true);

  const fileRef = useRef<HTMLInputElement>(null);

  // Restore any in-progress session on load.
  useEffect(() => {
    void (async () => {
      try {
        const s = await api.state();
        if (s.loaded) {
          setSummary(s);
          setPoints(await api.cloud());
          if (s.result) setResult(s.result);
        }
      } catch {
        /* backend not up yet — show empty state */
      }
    })();
  }, []);

  const onUpload = useCallback(async (file: File) => {
    setUploading(true);
    setError(null);
    setResult(null);
    setPoints(null);
    try {
      const s = await api.upload(file);
      setSummary(s);
      setPoints(await api.cloud());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setUploading(false);
    }
  }, []);

  const onOptimize = useCallback(async () => {
    setOptimizing(true);
    setError(null);
    try {
      const r = await api.optimize({
        effort,
        max_anchors: maxAnchors,
        min_separation_m: minSep,
        fine_xy_m: fineRes,
        refine,
        channel,
        antenna_model: antennaModel,
        wall_material: wallMaterial,
        required_los: requiredLos,
        required_detectable: requiredDetectable,
      });
      setResult(r);
      setShowCoverage(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setOptimizing(false);
    }
  }, [
    effort, maxAnchors, minSep, fineRes, refine,
    channel, antennaModel, wallMaterial, requiredLos, requiredDetectable,
  ]);

  return (
    <div className="flex h-screen flex-col bg-bg text-fg">
      <Header
        summary={summary}
        onPick={() => fileRef.current?.click()}
        uploading={uploading}
      />
      <input
        ref={fileRef}
        type="file"
        accept=".las,.laz"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) void onUpload(f);
          e.target.value = "";
        }}
      />

      {error && (
        <div className="flex items-start gap-2 border-b border-danger/30 bg-danger/10 px-5 py-2 text-[13px] text-danger">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span className="font-mono">{error}</span>
        </div>
      )}

      <div className="flex min-h-0 flex-1">
        <main className="relative min-w-0 flex-1">
          {summary ? (
            <Scene
              points={points}
              summary={summary}
              anchors={result?.anchors ?? []}
              candidates={summary.candidates_list ?? []}
              coverage={result?.coverage ?? []}
              showCloud={showCloud}
              dotSize={dotSize}
              showCandidates={showCandidates}
              showCoverage={showCoverage}
              showRoof={showRoof}
            />
          ) : (
            <EmptyState onPick={() => fileRef.current?.click()} uploading={uploading} />
          )}
          {summary && <Legend hasResult={!!result} />}
          {optimizing && <OptimizingOverlay />}
        </main>

        {summary && (
          <aside className="w-[340px] shrink-0 overflow-y-auto border-l border-border bg-surface">
            <SidePanel
              summary={summary}
              result={result}
              effort={effort}
              setEffort={setEffort}
              maxAnchors={maxAnchors}
              setMaxAnchors={setMaxAnchors}
              minSep={minSep}
              setMinSep={setMinSep}
              fineRes={fineRes}
              setFineRes={setFineRes}
              refine={refine}
              setRefine={setRefine}
              channel={channel}
              setChannel={setChannel}
              antennaModel={antennaModel}
              setAntennaModel={setAntennaModel}
              wallMaterial={wallMaterial}
              setWallMaterial={setWallMaterial}
              requiredLos={requiredLos}
              setRequiredLos={setRequiredLos}
              requiredDetectable={requiredDetectable}
              setRequiredDetectable={setRequiredDetectable}
              optimizing={optimizing}
              onOptimize={onOptimize}
              showCloud={showCloud}
              setShowCloud={setShowCloud}
              dotSize={dotSize}
              setDotSize={setDotSize}
              showCandidates={showCandidates}
              setShowCandidates={setShowCandidates}
              showCoverage={showCoverage}
              setShowCoverage={setShowCoverage}
              showRoof={showRoof}
              setShowRoof={setShowRoof}
            />
          </aside>
        )}
      </div>
    </div>
  );
}

function Header({
  summary,
  onPick,
  uploading,
}: {
  summary: ScanSummary | null;
  onPick: () => void;
  uploading: boolean;
}) {
  return (
    <header className="flex items-center justify-between border-b border-border bg-surface px-5 py-3">
      <div className="flex items-center gap-3">
        <span className="grid h-9 w-9 place-items-center rounded-lg border border-gold/30 bg-gold/10">
          <Boxes className="h-5 w-5 text-gold" strokeWidth={1.75} />
        </span>
        <div>
          <div className="font-display text-[15px] font-bold leading-none tracking-tight">
            AnchorPlan 3D
          </div>
          <div className="mt-0.5 text-[11px] text-fg-subtle">
            Point-cloud anchor planner · true-3D line-of-sight
          </div>
        </div>
        {summary && (
          <span className="ml-3 truncate rounded-md border border-border bg-surface-2 px-2 py-1 font-mono text-[11px] text-fg-muted">
            {summary.name}
          </span>
        )}
      </div>
      <button
        type="button"
        onClick={onPick}
        disabled={uploading}
        className="inline-flex items-center gap-2 rounded-lg border border-border-strong bg-surface-2 px-3 py-1.5 text-[13px] font-medium text-fg transition-colors hover:border-gold/40 disabled:opacity-50"
      >
        <Upload className="h-4 w-4" />
        {uploading ? "Uploading…" : summary ? "New scan" : "Upload .las / .laz"}
      </button>
    </header>
  );
}

function EmptyState({ onPick, uploading }: { onPick: () => void; uploading: boolean }) {
  return (
    <div className="grid h-full place-items-center px-6">
      <button
        type="button"
        onClick={onPick}
        disabled={uploading}
        className="group flex max-w-md flex-col items-center gap-4 rounded-2xl border border-dashed border-border-strong bg-surface/40 px-12 py-14 text-center transition-colors hover:border-gold/50 disabled:opacity-60"
      >
        <span className="grid h-16 w-16 place-items-center rounded-2xl border border-gold/30 bg-gold/10">
          <Upload className="h-7 w-7 text-gold" strokeWidth={1.5} />
        </span>
        <div>
          <div className="font-display text-lg font-semibold">
            {uploading ? "Processing scan…" : "Upload a point cloud"}
          </div>
          <p className="mt-1.5 max-w-sm text-[13px] leading-relaxed text-fg-muted">
            Drop in a <span className="font-mono text-fg">.las</span> /{" "}
            <span className="font-mono text-fg">.laz</span> scan. It's leveled, squared, and
            voxelized — then anchors are placed against true 3D line-of-sight, no floor plan
            needed.
          </p>
        </div>
      </button>
    </div>
  );
}

function OptimizingOverlay() {
  return (
    <div className="absolute inset-x-0 top-0 z-10 flex items-center gap-3 bg-gold/10 px-5 py-2 text-[13px] text-gold backdrop-blur-sm">
      <span className="h-1.5 w-32 overflow-hidden rounded-full bg-gold/20">
        <span className="block h-full w-1/3 animate-indeterminate rounded-full bg-gold" />
      </span>
      Refining coarse → fine toward full coverage — verifying at the finest grid…
    </div>
  );
}

function Legend({ hasResult }: { hasResult: boolean }) {
  const items: [string, string][] = [
    ["#5a96f0", "Wall anchor"],
    ["#fdaf07", "Ceiling anchor"],
  ];
  if (hasResult) {
    items.push(["#3cc882", "Covered"], ["#f05a54", "Not covered"]);
  }
  return (
    <div className="absolute bottom-4 left-4 flex flex-col gap-1.5 rounded-lg border border-border bg-surface/80 px-3 py-2.5 backdrop-blur-sm">
      {items.map(([c, label]) => (
        <div key={label} className="flex items-center gap-2 text-[12px] text-fg-muted">
          <span className="h-2.5 w-2.5 rounded-full" style={{ background: c }} />
          {label}
        </div>
      ))}
    </div>
  );
}

function SidePanel(props: {
  summary: ScanSummary;
  result: OptimizeResult | null;
  effort: Effort;
  setEffort: (e: Effort) => void;
  maxAnchors: number;
  setMaxAnchors: (n: number) => void;
  minSep: number;
  setMinSep: (n: number) => void;
  fineRes: number;
  setFineRes: (n: number) => void;
  refine: boolean;
  setRefine: (b: boolean) => void;
  channel: number;
  setChannel: (n: number) => void;
  antennaModel: "monopole" | "omni";
  setAntennaModel: (m: "monopole" | "omni") => void;
  wallMaterial: string;
  setWallMaterial: (s: string) => void;
  requiredLos: number;
  setRequiredLos: (n: number) => void;
  requiredDetectable: number;
  setRequiredDetectable: (n: number) => void;
  optimizing: boolean;
  onOptimize: () => void;
  showCloud: boolean;
  setShowCloud: (b: boolean) => void;
  dotSize: number;
  setDotSize: (n: number) => void;
  showCandidates: boolean;
  setShowCandidates: (b: boolean) => void;
  showCoverage: boolean;
  setShowCoverage: (b: boolean) => void;
  showRoof: boolean;
  setShowRoof: (b: boolean) => void;
}) {
  const { summary, result } = props;
  return (
    <div className="flex flex-col gap-5 p-4">
      <Section title="Scan">
        <Stat label="Points" value={num(summary.points)} />
        <Stat label="Storey height" value={`${summary.storey_height_m.toFixed(2)} m`} />
        <Stat
          label="Footprint"
          value={`${(summary.bounds.max[0] - summary.bounds.min[0]).toFixed(1)} × ${(
            summary.bounds.max[1] - summary.bounds.min[1]
          ).toFixed(1)} m`}
        />
        <Stat label="Voxel grid" value={summary.voxel_dims.join(" × ")} />
        <Stat
          label="Mount candidates"
          value={`${summary.candidates} (${summary.candidates_wall}W / ${summary.candidates_ceiling}C)`}
        />
        <Stat label="Tracking grid" value={`${num(summary.volume_points)} pts`} />
        <Stat label="Leveled / squared" value={`${summary.leveled_deg}° / ${summary.squared_deg}°`} />
      </Section>

      <Section title="Optimize">
        <p className="-mt-0.5 text-[11px] leading-relaxed text-fg-subtle">
          Scores a tag-height floor plane. Solves a coarse grid first, then refines step by
          step toward 100% coverage — fast, and verified at the finest grid.
        </p>
        <div>
          <div className="mb-1.5 text-[12px] text-fg-muted">Coverage effort</div>
          <div className="grid grid-cols-3 gap-1 rounded-lg border border-border bg-bg p-1">
            {(["fast", "balanced", "thorough"] as Effort[]).map((e) => (
              <button
                key={e}
                type="button"
                onClick={() => props.setEffort(e)}
                className={cn(
                  "rounded-md px-2 py-1.5 text-[12px] font-medium capitalize transition-colors",
                  props.effort === e
                    ? "bg-gold text-black"
                    : "text-fg-muted hover:bg-surface-2 hover:text-fg",
                )}
              >
                {e}
              </button>
            ))}
          </div>
          <div className="mt-1 text-[11px] text-fg-subtle">
            {props.effort === "fast"
              ? "Sparse candidates — quickest, lower ceiling."
              : props.effort === "thorough"
                ? "Dense candidates at two heights — highest coverage, slower."
                : "Two mount heights, moderate density."}
          </div>
        </div>
        <label className="block">
          <div className="mb-1 flex items-center justify-between text-[12px] text-fg-muted">
            <span>Max anchors</span>
            <span className="font-mono text-fg">{props.maxAnchors}</span>
          </div>
          <input
            type="range"
            min={10}
            max={200}
            step={5}
            value={props.maxAnchors}
            onChange={(e) => props.setMaxAnchors(Number(e.target.value))}
            className="w-full accent-gold"
          />
        </label>
        <label className="block">
          <div className="mb-1 flex items-center justify-between text-[12px] text-fg-muted">
            <span>Coverage detail</span>
            <span className="font-mono text-fg">{props.fineRes.toFixed(1)} m grid</span>
          </div>
          <input
            type="range"
            min={1.0}
            max={3.0}
            step={0.25}
            // Slider left = finer (smaller spacing); invert so left→thorough reads naturally.
            value={4.0 - props.fineRes}
            onChange={(e) => props.setFineRes(4.0 - Number(e.target.value))}
            className="w-full accent-gold"
          />
        </label>
        <label className="block">
          <div className="mb-1 flex items-center justify-between text-[12px] text-fg-muted">
            <span>Min separation</span>
            <span className="font-mono text-fg">{props.minSep.toFixed(1)} m</span>
          </div>
          <input
            type="range"
            min={0}
            max={6}
            step={0.5}
            value={props.minSep}
            onChange={(e) => props.setMinSep(Number(e.target.value))}
            className="w-full accent-gold"
          />
        </label>
        <label className="flex items-center gap-2 text-[13px] text-fg-muted">
          <input
            type="checkbox"
            checked={props.refine}
            onChange={(e) => props.setRefine(e.target.checked)}
            className="accent-gold"
          />
          Local-search refine
        </label>
        <button
          type="button"
          onClick={props.onOptimize}
          disabled={props.optimizing}
          className="mt-1 inline-flex w-full items-center justify-center gap-2 rounded-lg bg-gold px-3 py-2 text-[13px] font-semibold text-black transition-colors hover:bg-gold-hover disabled:opacity-60"
        >
          {props.optimizing ? (
            <>
              <RotateCcw className="h-4 w-4 animate-spin" /> Optimizing…
            </>
          ) : (
            <>
              <Play className="h-4 w-4" /> {result ? "Re-run optimization" : "Run optimization"}
            </>
          )}
        </button>
      </Section>

      <Section title="RF model · DWM3000">
        <p className="-mt-0.5 text-[11px] leading-relaxed text-fg-subtle">
          Qorvo DWM3000 (datasheet Rev B): a vertical-monopole antenna modeled in 3D under
          the −14.3 dBm EIRP mask. Tags ride co-polarised near the floor.
        </p>
        <Field label="UWB channel">
          <Segmented
            options={[
              { value: 5, label: "Ch 5 · 6.5 GHz" },
              { value: 9, label: "Ch 9 · 8.0 GHz" },
            ]}
            value={props.channel}
            onChange={(v) => props.setChannel(Number(v))}
          />
        </Field>
        <Field label="Antenna pattern">
          <Segmented
            options={[
              { value: "monopole", label: "Monopole" },
              { value: "omni", label: "Omni" },
            ]}
            value={props.antennaModel}
            onChange={(v) => props.setAntennaModel(v as "monopole" | "omni")}
          />
          <div className="mt-1 text-[11px] leading-relaxed text-fg-subtle">
            {props.antennaModel === "monopole"
              ? "Toroid — omni sideways, null straight up/down; weakens overhead links."
              : "Isotropic 0 dB — ignores the antenna shape."}
          </div>
        </Field>
        <label className="block">
          <div className="mb-1.5 text-[12px] text-fg-muted">Wall material</div>
          <Select
            value={props.wallMaterial}
            onChange={props.setWallMaterial}
            options={summary.material_options ?? [{ id: "generic", label: "Generic interior" }]}
          />
        </label>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Min LOS anchors">
            <Segmented
              options={[2, 3, 4].map((n) => ({ value: n, label: String(n) }))}
              value={props.requiredLos}
              onChange={(v) => props.setRequiredLos(Number(v))}
            />
          </Field>
          <Field label="Min detectable">
            <Segmented
              options={[3, 4, 5].map((n) => ({ value: n, label: String(n) }))}
              value={props.requiredDetectable}
              onChange={(v) => props.setRequiredDetectable(Number(v))}
            />
          </Field>
        </div>
        <div className="text-[11px] leading-relaxed text-fg-subtle">
          3 clear lines-of-sight give an unambiguous, NLOS-robust 2D fix. Dropping to 2 raises
          coverage — at the cost of ambiguity-prone two-anchor positioning.
        </div>
      </Section>

      {result && <Results result={result} />}

      <Section title="Layers">
        <Toggle label="Point cloud" checked={props.showCloud} onChange={props.setShowCloud} />
        {props.showCloud && (
          <label className="block pl-1">
            <div className="mb-1 flex items-center justify-between text-[12px] text-fg-muted">
              <span>Dot size</span>
              <span className="font-mono text-fg">{props.dotSize.toFixed(2)} m</span>
            </div>
            <input
              type="range"
              min={0.03}
              max={0.18}
              step={0.005}
              value={props.dotSize}
              onChange={(e) => props.setDotSize(Number(e.target.value))}
              className="w-full accent-gold"
            />
          </label>
        )}
        <Toggle
          label="Candidates"
          checked={props.showCandidates}
          onChange={props.setShowCandidates}
        />
        <Toggle label="Coverage grid" checked={props.showCoverage} onChange={props.setShowCoverage} />
        <Toggle label="Synthesized roof" checked={props.showRoof} onChange={props.setShowRoof} />
      </Section>
    </div>
  );
}

function Results({ result }: { result: OptimizeResult }) {
  const k = result.kpis;
  const rf = result.rf;
  const los = rf?.required_los ?? 3;
  const target = result.coverage_target_pct ?? 100;
  const reached = result.reached_target;
  // When coverage stalls below target it's almost always the line-of-sight
  // requirement (interior points behind walls), not the loop.
  const losBound = !reached && k.outage_pct < 1 && k.pass_pct < target;
  return (
    <Section title="Result">
      <div
        className={cn(
          "mb-1 flex items-center gap-2 rounded-md border px-2.5 py-1.5 text-[13px] font-medium",
          reached
            ? "border-success/30 bg-success/10 text-success"
            : "border-warning/30 bg-warning/10 text-warning",
        )}
      >
        {reached ? <CheckCircle2 className="h-4 w-4" /> : <XCircle className="h-4 w-4" />}
        {reached
          ? `${k.pass_pct}% coverage — target reached`
          : `${k.pass_pct}% covered (target ${target}%)`}
      </div>
      <Stat label="Anchors" value={`${k.anchors} (${k.anchors_wall}W / ${k.anchors_ceiling}C)`} />
      <Stat label="Floor covered" value={`${k.pass_pct}%`} />
      <Stat label="Outage" value={`${k.outage_pct}%`} />
      <Stat label={`Visibility (≥${los} LOS)`} value={`${k.visibility_pct}%`} />
      <Stat label="GDOP pass" value={`${k.gdop_pct}%`} />
      <Stat label="Est. cost" value={`${k.cost.toLocaleString("en-US")} ${k.currency}`} />

      {rf && (
        <div className="mt-1.5 border-t border-border pt-2 text-[11px] text-fg-subtle">
          <span className="font-mono text-fg-muted">
            {rf.antenna_model === "monopole" ? "monopole" : "omni"} · Ch{rf.channel} ·{" "}
            {rf.center_freq_mhz >= 1000
              ? `${(rf.center_freq_mhz / 1000).toFixed(1)} GHz`
              : `${rf.center_freq_mhz} MHz`}{" "}
            · {rf.atten_db_per_m} dB/m · LOS≥{rf.required_los}/det≥{rf.required_detectable}
          </span>
        </div>
      )}

      {result.levels.length > 0 && (
        <div className="mt-1.5 border-t border-border pt-2">
          <div className="mb-1 text-[11px] font-medium text-fg-muted">
            Refinement — coarse → fine
          </div>
          <div className="space-y-0.5">
            {result.levels.map((lv, i) => (
              <div
                key={i}
                className="flex items-center justify-between font-mono text-[11px] text-fg-subtle"
              >
                <span className="text-fg-muted">{lv.xy_spacing_m.toFixed(2)} m grid</span>
                <span>{num(lv.grid_points)} pts</span>
                <span>{lv.anchors} anc</span>
                <span className={cn(lv.passes_site ? "text-success" : "text-fg")}>
                  {lv.pass_pct}%
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="mt-1.5 space-y-1 border-t border-border pt-2">
        {result.per_target.map((t) => (
          <div key={t.percentile} className="flex items-center justify-between text-[12px]">
            <span className="text-fg-muted">
              p{t.percentile} ≤ {t.threshold_m} m
            </span>
            <span className={cn("font-mono", t.passes ? "text-success" : "text-warning")}>
              {t.area_pct_passing}% / {t.required_area_pct}%
            </span>
          </div>
        ))}
      </div>

      {losBound && (
        <p className="mt-1.5 rounded-md border border-border bg-bg px-2.5 py-2 text-[11px] leading-relaxed text-fg-muted">
          Remaining points are locatable but lack the required {los} clear lines-of-sight
          (walls block interior spots). Raise <span className="text-fg">effort</span> or{" "}
          <span className="text-fg">max anchors</span>, lower{" "}
          <span className="text-fg">min separation</span>, or relax{" "}
          <span className="text-fg">min LOS anchors</span> to push coverage higher.
        </p>
      )}

      <div className="mt-1 text-[11px] text-fg-subtle">
        {result.termination} · {result.timings.total_s}s ({result.timings.greedy_s}s greedy ·{" "}
        {num(result.volume_points)} pts)
      </div>
    </Section>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section>
      <div className="overline mb-2">{title}</div>
      <div className="space-y-2">{children}</div>
    </section>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between text-[13px]">
      <span className="text-fg-muted">{label}</span>
      <span className="font-mono text-fg">{value}</span>
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <div className="mb-1.5 text-[12px] text-fg-muted">{label}</div>
      {children}
    </div>
  );
}

function Segmented<T extends string | number>({
  options,
  value,
  onChange,
}: {
  options: { value: T; label: string }[];
  value: T;
  onChange: (v: T) => void;
}) {
  return (
    <div
      className="grid gap-1 rounded-lg border border-border bg-bg p-1"
      style={{ gridTemplateColumns: `repeat(${options.length}, minmax(0, 1fr))` }}
    >
      {options.map((o) => (
        <button
          key={String(o.value)}
          type="button"
          onClick={() => onChange(o.value)}
          className={cn(
            "rounded-md px-2 py-1.5 text-[12px] font-medium transition-colors",
            value === o.value
              ? "bg-gold text-black"
              : "text-fg-muted hover:bg-surface-2 hover:text-fg",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

function Select({
  value,
  onChange,
  options,
}: {
  value: string;
  onChange: (s: string) => void;
  options: { id: string; label: string }[];
}) {
  return (
    <select
      value={value}
      onChange={(e) => onChange(e.target.value)}
      className="w-full rounded-lg border border-border bg-bg px-2.5 py-1.5 text-[12px] text-fg outline-none transition-colors focus-visible:border-gold/50 focus-visible:ring-1 focus-visible:ring-gold/40"
    >
      {options.map((o) => (
        <option key={o.id} value={o.id} className="bg-surface text-fg">
          {o.label}
        </option>
      ))}
    </select>
  );
}

function Toggle({
  label,
  checked,
  onChange,
}: {
  label: string;
  checked: boolean;
  onChange: (b: boolean) => void;
}) {
  return (
    <label className="flex items-center gap-2 text-[13px] text-fg-muted">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} className="accent-gold" />
      <Layers className="h-3.5 w-3.5 text-fg-subtle" />
      {label}
    </label>
  );
}
