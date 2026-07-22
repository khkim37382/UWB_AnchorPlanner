// Typed client for the 3D point-cloud backend (pointcloud_app/backend/main.py).
// Vite proxies /api → http://localhost:8001 in dev.

export interface Bounds {
  min: [number, number, number];
  max: [number, number, number];
}

export interface ScanSummary {
  ok: boolean;
  loaded?: boolean;
  name: string;
  points: number;
  rendered_points: number;
  voxel_size_m: number;
  floor_z: number;
  ceiling_z: number;
  storey_height_m: number;
  leveled_deg: number;
  squared_deg: number;
  bounds: Bounds;
  voxel_dims: [number, number, number];
  occupied_voxels: number;
  effort: string;
  candidates: number;
  candidates_wall: number;
  candidates_ceiling: number;
  volume_points: number;
  has_result: boolean;
  candidates_list?: CandidateDTO[];
  material_options?: MaterialOption[];
  channel_options?: number[];
  result?: OptimizeResult;
}

export interface MaterialOption {
  id: string;
  label: string;
}

export interface CandidateDTO {
  id: string;
  x: number;
  y: number;
  z: number;
  mount_type: string;
}

export interface AnchorDTO extends CandidateDTO {
  source: string;
}

export interface CoveragePoint {
  x: number;
  y: number;
  z: number;
  pass: boolean;
  detectable: number;
  los: number;
  outage: boolean;
  gdop: number | null;
}

export interface KPIs {
  anchors: number;
  pass_pct: number;
  outage_pct: number;
  visibility_pct: number;
  gdop_pct: number;
  angular_spread_pct: number;
  site_pass: boolean;
  cost: number;
  currency: string;
  anchors_wall: number;
  anchors_ceiling: number;
}

export interface TargetResult {
  percentile: number;
  threshold_m: number;
  required_area_pct: number;
  area_pct_passing: number;
  passes: boolean;
}

export interface LevelTrace {
  xy_spacing_m: number;
  z_spacing_m: number;
  grid_points: number;
  anchors: number;
  pass_pct: number;
  outage_pct: number;
  passes_site: boolean;
  elapsed_s: number;
}

export interface RfModel {
  channel: number;
  center_freq_mhz: number;
  tx_eirp_dbm: number;
  antenna_model: "monopole" | "omni";
  wall_material: string;
  atten_db_per_m: number;
  required_los: number;
  required_detectable: number;
}

export interface OptimizeResult {
  adaptive: boolean;
  anchors: AnchorDTO[];
  coverage: CoveragePoint[];
  kpis: KPIs;
  rf?: RfModel;
  per_target: TargetResult[];
  termination: string;
  redundancy_verified: boolean | null;
  coverage_target_pct: number;
  reached_target: boolean;
  coverage_mode: string;
  levels: LevelTrace[];
  timings: {
    total_s: number;
    table_s: number;
    greedy_s: number;
    refine_s: number;
    redundancy_s: number;
  };
  volume_points: number;
  elapsed_s?: number;
}

export type Effort = "fast" | "balanced" | "thorough";

export interface OptimizeParams {
  effort: Effort;
  max_anchors: number;
  min_separation_m: number;
  fine_xy_m: number;
  refine: boolean;
  // DWM3000 RF model (datasheet Rev B)
  channel: number;
  antenna_model: "monopole" | "omni";
  wall_material: string;
  required_los: number;
  required_detectable: number;
}

async function getJSON<T>(path: string): Promise<T> {
  const res = await fetch(path, { headers: { Accept: "application/json" }, cache: "no-store" });
  if (!res.ok) {
    const detail = await res.text().catch(() => "");
    throw new Error(detail || `${res.status} ${res.statusText}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  health: () => getJSON<{ status: string }>("/api/health"),
  state: () => getJSON<ScanSummary>("/api/state"),
  upload: async (file: File): Promise<ScanSummary> => {
    const fd = new FormData();
    fd.append("file", file);
    const res = await fetch("/api/upload", { method: "POST", body: fd });
    if (!res.ok) {
      const detail = await res.text().catch(() => "");
      throw new Error(detail || `${res.status} ${res.statusText}`);
    }
    return res.json() as Promise<ScanSummary>;
  },
  cloud: async (): Promise<Float32Array> => {
    const res = await fetch("/api/cloud", { cache: "no-store" });
    if (!res.ok) throw new Error(`cloud: ${res.status}`);
    const buf = await res.arrayBuffer();
    return new Float32Array(buf);
  },
  optimize: (p: OptimizeParams) =>
    getJSON<OptimizeResult>(
      `/api/optimize?adaptive=true&effort=${p.effort}` +
        `&max_anchors=${p.max_anchors}&min_separation_m=${p.min_separation_m}` +
        `&fine_xy_m=${p.fine_xy_m}&refine=${p.refine}` +
        `&channel=${p.channel}&antenna_model=${p.antenna_model}` +
        `&wall_material=${encodeURIComponent(p.wall_material)}` +
        `&required_los=${p.required_los}&required_detectable=${p.required_detectable}`,
    ),
};
