// Typed client for the thin FastAPI backend (anchorplan/api/main.py).
// In dev, Vite proxies /api → http://localhost:8000.

export type WorkflowStatus = "done" | "ready" | "todo";

export interface OverviewProject {
  id: string | null;
  name: string;
  units: string;
  schema_version: number;
  hardware_profile_id: string;
  hardware_name: string;
  scale_real_per_px: number;
  blueprint_filename: string;
}

export interface Composition {
  tracking_zones: number;
  walls: number;
  obstacles: number;
  columns: number;
  racks: number;
  manual_candidates: number;
  mount_points: number;
}

export interface AccuracyTarget {
  percentile: number;
  threshold_m: number;
  required_area_pct: number;
}

export interface PreflightItem {
  severity: "blocker" | "warning" | "info";
  code: string;
  message: string;
}

export interface Preflight {
  candidates: number;
  grid_points: number;
  blockers: number;
  warnings: number;
  info: number;
  items: PreflightItem[];
}

export interface Geometry {
  bounds: { minx: number; miny: number; maxx: number; maxy: number };
  zones: [number, number][][];
  walls: [number, number, number, number][];
  obstacles: { type: string; polygon: [number, number][] }[];
  no_ceiling_zones?: [number, number][][];
}

export interface WorkflowStage {
  key: string;
  label: string;
  status: WorkflowStatus;
}

export interface Overview {
  project: OverviewProject;
  composition: Composition;
  accuracy_targets: AccuracyTarget[];
  preflight: Preflight;
  geometry: Geometry;
  workflow: WorkflowStage[];
  coverage_cached: boolean;
}

export interface CoverageTarget {
  percentile: number;
  threshold_m: number;
  required_area_pct: number;
  area_pct_passing: number;
  passes: boolean;
}

export interface AnchorPlacement {
  id: string;
  x: number;
  y: number;
  z: number;
  mount_type: string;
  source: string;
}

export interface Coverage {
  anchors: number;
  pass_pct: number;
  outage_pct: number;
  visibility_pct: number;
  gdop_pct: number;
  cost: number;
  currency: string;
  site_pass: boolean;
  per_target: CoverageTarget[];
  placements: AnchorPlacement[];
  grid_spacing_m: number;
  elapsed_s: number;
  fidelity: string;
}

export interface PerPoint {
  x: number;
  y: number;
  overall_pass: boolean;
  in_outage: boolean;
  detectable: number;
  los: number;
  gdop: number | null;
  angular_spread: number | null;
  p90: number | null;
  p99: number | null;
}

export interface WeakZone {
  id: string;
  severity: string;
  dominant_fail: string;
  area_m2: number;
  failing_points: number;
  suggested_fix: string;
  centroid: [number, number];
  polygon: [number, number][];
}

export interface ResultsData {
  grid_spacing_m: number;
  bounds: { minx: number; miny: number; maxx: number; maxy: number };
  targets: { percentile: number; threshold_m: number }[];
  per_point: PerPoint[];
  weak_zones: WeakZone[];
}

export interface MCPoint {
  x: number;
  y: number;
  mc_p90: number | null;
  mc_worst: number | null;
}

export interface MonteCarlo {
  passes_site: boolean;
  outage_pct: number;
  n_trials: number;
  elapsed_s: number;
  median_p90_cm: number | null;
  worst_p90_cm: number | null;
  per_target: CoverageTarget[];
  per_point: MCPoint[];
}

export interface WhatIf {
  removed_index: number;
  removed_id: string;
  pass_pct: number;
  delta_pass: number;
  outage_pct: number;
  delta_outage: number;
  site_pass: boolean;
  breaks: string[];
}

export interface OptimizeResult {
  elapsed_s: number;
  termination: string;
  anchors: number;
  pass_pct: number;
  cost: number;
  currency: string;
  site_pass: boolean;
  outage_pct: number;
  visibility_pct: number;
  gdop_pct: number;
  angular_spread_pct: number;
  candidates: number;
  grid_points: number;
  blockers: number;
  warnings: number;
  timings: { physics_table_s: number; greedy_s: number; refine_s: number; redundancy_s: number };
  redundancy_verified: boolean | null;
  per_target: CoverageTarget[];
  placements: AnchorPlacement[];
}

export interface OptimizeParams {
  grid: number;
  cand: number;
  max_anchors: number;
  refine: boolean;
  min_separation_m: number;
}

export interface SettingsData {
  accuracy_targets: { percentile: number; threshold_m: number; required_area_pct: number }[];
  coverage_mode: "full_pass" | "no_outage";
  max_outage_area_pct: number;
  visibility_mode: string;
  required_detectable: number;
  required_los: number;
  gdop_threshold: number;
  angular_spread_min_deg: number;
  redundancy_mode: string;
  grid_spacing_m: number;
  wall_candidate_spacing_m: number;
  body_shadow_enabled: boolean;
  ceiling_mount_enabled: boolean;
  ceiling_candidate_spacing_m: number;
  ceiling_mount_height_m: number;
}

export interface DetectResult {
  count: number;
  ms: number;
  walls: [number, number, number, number][];
}

export interface BlueprintMeta {
  w_px: number;
  h_px: number;
  scale: number;
  w_m: number;
  h_m: number;
}

async function getJSON<T>(path: string): Promise<T> {
  const res = await fetch(path, { headers: { Accept: "application/json" }, cache: "no-store" });
  if (!res.ok) {
    const detail = await res.text().catch(() => "");
    throw new Error(`${res.status} ${res.statusText}${detail ? ` — ${detail}` : ""}`);
  }
  return res.json() as Promise<T>;
}

export interface ProjectSummary {
  id: string;
  name: string;
  walls: number;
  obstacles: number;
  tracking_zones: number;
  created: number;
  active: boolean;
}

export interface PointcloudSummary {
  points: number;
  meters_per_pixel: number;
  raster: [number, number];
  floor_z: number;
  ceiling_z: number;
  storey_height_m: number;
  walls: number;
  footprint_area_m2: number;
  leveled_deg: number;
  squared_deg: number;
}

async function postForm<T = unknown>(
  path: string,
  fields?: Record<string, string | File>,
): Promise<T> {
  const opts: RequestInit = { method: "POST" };
  if (fields) {
    const fd = new FormData();
    for (const [k, v] of Object.entries(fields)) fd.append(k, v);
    opts.body = fd;
  }
  const res = await fetch(path, opts);
  if (!res.ok) {
    const detail = await res.text().catch(() => "");
    throw new Error(detail || `${res.status} ${res.statusText}`);
  }
  return res.json() as Promise<T>;
}

async function postJSON<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const detail = await res.text().catch(() => "");
    throw new Error(detail || `${res.status} ${res.statusText}`);
  }
  return res.json() as Promise<T>;
}

async function putJSON<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(path, {
    method: "PUT",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return res.json() as Promise<T>;
}

export const api = {
  overview: () => getJSON<Overview>("/api/overview"),
  coverage: () => getJSON<Coverage>("/api/coverage"),
  results: () => getJSON<ResultsData>("/api/results"),
  montecarlo: () => getJSON<MonteCarlo>("/api/montecarlo"),
  whatifRemove: (anchor: number) =>
    getJSON<WhatIf>(`/api/whatif/remove?anchor=${anchor}`),
  optimize: (p: OptimizeParams) =>
    getJSON<OptimizeResult>(
      `/api/optimize?grid=${p.grid}&cand=${p.cand}&max_anchors=${p.max_anchors}` +
        `&refine=${p.refine}&min_separation_m=${p.min_separation_m}`,
    ),
  settings: () => getJSON<SettingsData>("/api/settings"),
  updateSettings: (patch: Partial<SettingsData>) =>
    putJSON<SettingsData>("/api/settings", patch),
  detect: () => getJSON<DetectResult>("/api/detect"),
  blueprintMeta: () => getJSON<BlueprintMeta>("/api/blueprint/meta"),
  annotateAdd: (kind: "wall" | "obstacle" | "zone" | "no_ceiling", points: [number, number][], object_type?: string) =>
    postJSON<{ ok: boolean; walls: number; obstacles: number; tracking_zones: number }>(
      "/api/annotate/add", { kind, points, object_type },
    ),
  annotateWalls: (walls: [number, number, number, number][]) =>
    postJSON<{ ok: boolean; walls: number }>("/api/annotate/walls", { walls }),
  annotateDelete: (walls: number[], obstacles: number[], zones: number[] = []) =>
    postJSON<{ ok: boolean; walls: number; obstacles: number; tracking_zones: number }>(
      "/api/annotate/delete", { walls, obstacles, zones },
    ),
  annotateScale: (p1: [number, number], p2: [number, number], real_distance: number) =>
    postJSON<{ ok: boolean; factor: number }>("/api/annotate/scale", { p1, p2, real_distance }),
  annotateFit: () => postJSON<{ ok: boolean }>("/api/annotate/fit", {}),
  annotateClear: (what: "all" | "walls" | "zones" = "all") =>
    postJSON<{ ok: boolean; walls: number; obstacles: number; tracking_zones: number }>(
      "/api/annotate/clear", { what },
    ),
  projects: () => getJSON<{ projects: ProjectSummary[]; active_id: string | null }>("/api/projects"),
  openProject: (id: string) => postForm(`/api/projects/${id}/open`),
  deleteProject: async (id: string) => {
    const res = await fetch(`/api/projects/${id}`, { method: "DELETE" });
    if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
    return res.json();
  },
  importProject: (file: File) => postForm("/api/projects/import", { file }),
  newProject: (file: File, name: string) => postForm("/api/projects/new", { file, name }),
  newPointcloud: (file: File, name: string) =>
    postForm<{ ok: boolean; id: string; pointcloud: PointcloudSummary }>(
      "/api/projects/new_pointcloud",
      { file, name },
    ),
  projectThumb: (id: string) => `/api/projects/${id}/thumb`,
  blueprintUrl: (key?: string | null) =>
    `/api/blueprint${key ? `?p=${encodeURIComponent(key)}` : ""}`,
  exportUrls: {
    project: "/api/export/project",
    anchorsCsv: "/api/export/anchors.csv",
    gridCsv: "/api/export/grid.csv",
    pdf: "/api/export/report.pdf",
  },
};
