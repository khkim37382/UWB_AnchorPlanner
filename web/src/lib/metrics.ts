import type { MonteCarlo, ResultsData } from "@/lib/api";

export type MetricKey =
  | "overall_pass"
  | "p90"
  | "p99"
  | "detectable"
  | "gdop"
  | "mc_p90"
  | "mc_worst";

export interface MetricDef {
  key: MetricKey;
  label: string;
  group: "CRLB" | "Monte Carlo";
  needsMC?: boolean;
}

export const METRICS: MetricDef[] = [
  { key: "overall_pass", label: "Pass / fail", group: "CRLB" },
  { key: "p90", label: "p90 error", group: "CRLB" },
  { key: "p99", label: "p99 error", group: "CRLB" },
  { key: "detectable", label: "Detectable anchors", group: "CRLB" },
  { key: "gdop", label: "GDOP", group: "CRLB" },
  { key: "mc_p90", label: "p90 error", group: "Monte Carlo", needsMC: true },
  { key: "mc_worst", label: "Worst error", group: "Monte Carlo", needsMC: true },
];

// ── color math ─────────────────────────────────────────────────────────
const GREEN = "#3CC882";
const AMBER = "#F5A524";
const RED = "#F05A54";
const OUTAGE = "#B23A36"; // infinite-error / outage points
const SKY_LO = "#C7D9F5";
const SKY_HI = "#3B82F6";

const clamp = (v: number, a: number, b: number) => Math.min(b, Math.max(a, v));
const hex = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
const toHex = (rgb: number[]) =>
  "#" + rgb.map((v) => Math.round(clamp(v, 0, 255)).toString(16).padStart(2, "0")).join("");
function mix(a: string, b: string, t: number) {
  const ca = hex(a);
  const cb = hex(b);
  return toHex(ca.map((v, i) => v + (cb[i] - v) * clamp(t, 0, 1)));
}
function errColor(value: number | null, threshold: number) {
  if (value === null) return OUTAGE;
  const r = value / threshold;
  return r <= 1 ? mix(GREEN, AMBER, r) : mix(AMBER, RED, clamp((r - 1) / 0.6, 0, 1));
}

export interface Cell {
  x: number;
  y: number;
  color: string;
}

export interface Legend {
  kind: "bool" | "error" | "seq";
  gradient?: string;
  left?: string;
  mid?: string;
  right?: string;
  chips?: { color: string; label: string }[];
  note?: string;
}

function finiteDomain(vals: (number | null)[]): [number, number] {
  const f = vals.filter((v): v is number => v !== null && Number.isFinite(v));
  if (!f.length) return [0, 1];
  return [Math.min(...f), Math.max(...f)];
}

/** Build colored heatmap cells + a legend for the active metric. */
export function buildCells(
  metric: MetricKey,
  results: ResultsData,
  mc: MonteCarlo | null,
): { cells: Cell[]; legend: Legend } {
  const thr = (pct: number) =>
    results.targets.find((t) => Math.round(t.percentile) === pct)?.threshold_m ?? 1;

  if (metric === "mc_p90" || metric === "mc_worst") {
    const pts = mc?.per_point ?? [];
    const threshold = metric === "mc_p90" ? thr(90) : thr(99);
    const cells = pts.map((p) => ({
      x: p.x,
      y: p.y,
      color: errColor(metric === "mc_p90" ? p.mc_p90 : p.mc_worst, threshold),
    }));
    return {
      cells,
      legend: {
        kind: "error",
        gradient: `linear-gradient(90deg, ${GREEN}, ${AMBER}, ${RED})`,
        left: "0",
        mid: `${threshold} m`,
        right: `≥${(threshold * 1.6).toFixed(1)} m`,
        chips: [{ color: OUTAGE, label: "outage" }],
        note: `Observed over ${mc?.n_trials ?? 0} trials`,
      },
    };
  }

  const pp = results.per_point;

  if (metric === "overall_pass") {
    return {
      cells: pp.map((p) => ({ x: p.x, y: p.y, color: p.overall_pass ? GREEN : RED })),
      legend: {
        kind: "bool",
        chips: [
          { color: GREEN, label: "Pass" },
          { color: RED, label: "Fail" },
        ],
      },
    };
  }

  if (metric === "p90" || metric === "p99") {
    const threshold = metric === "p90" ? thr(90) : thr(99);
    return {
      cells: pp.map((p) => ({ x: p.x, y: p.y, color: errColor(p[metric], threshold) })),
      legend: {
        kind: "error",
        gradient: `linear-gradient(90deg, ${GREEN}, ${AMBER}, ${RED})`,
        left: "0",
        mid: `${threshold} m`,
        right: `≥${(threshold * 1.6).toFixed(1)} m`,
        chips: [{ color: OUTAGE, label: "outage" }],
      },
    };
  }

  if (metric === "detectable") {
    const [lo, hi] = finiteDomain(pp.map((p) => p.detectable));
    const span = hi - lo || 1;
    return {
      cells: pp.map((p) => ({ x: p.x, y: p.y, color: mix(SKY_LO, SKY_HI, (p.detectable - lo) / span) })),
      legend: {
        kind: "seq",
        gradient: `linear-gradient(90deg, ${SKY_LO}, ${SKY_HI})`,
        left: `${lo}`,
        right: `${hi}`,
        note: "anchors in range (higher is better)",
      },
    };
  }

  // gdop — lower is better
  const [lo, hi] = finiteDomain(pp.map((p) => p.gdop));
  const span = hi - lo || 1;
  return {
    cells: pp.map((p) => ({
      x: p.x,
      y: p.y,
      color: p.gdop === null ? OUTAGE : mix(GREEN, RED, (p.gdop - lo) / span),
    })),
    legend: {
      kind: "seq",
      gradient: `linear-gradient(90deg, ${GREEN}, ${RED})`,
      left: lo.toFixed(1),
      right: hi.toFixed(1),
      note: "geometric dilution (lower is better)",
    },
  };
}
