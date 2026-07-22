// SiteModel mirror for the editor.
//
// Hand-mirrored from anchorplan/schema/site.py — when the Python schema
// changes, update this file. A future improvement (out of v1 scope) is to
// generate this from the Pydantic JSON schema automatically.

export type Units = "ft" | "m";
export type MountType = "wall" | "ceiling" | "column" | "rack" | "manual";
export type ObjectType =
  | "wall"
  | "machine"
  | "rack"
  | "column"
  | "room"
  | "obstacle"
  | "unknown";
export type ReflectionRisk = "low" | "medium" | "high";
export type VisibilityMode = "any_detectable" | "los_only" | "mixed";
export type RedundancyMode = "none" | "n_minus_1";
export type TagType = "worker-worn";
export type AntennaOrientation =
  | "wall_horizontal"
  | "ceiling_downward"
  | "pole_omni"
  | "manual";

export interface Point2D {
  x: number;
  y: number;
}

export interface ScaleLine {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  real_distance: number;
}

export interface Scale {
  real_per_px: number;
  scale_line: ScaleLine;
}

export interface Blueprint {
  image_filename: string;
  scale: Scale;
}

export interface Tag {
  type: TagType;
  height_m: number;
  antenna_id: string;
}

export interface AccuracyTarget {
  percentile: number;
  threshold_m: number;
  required_area_pct: number;
}

export interface Settings {
  accuracy_targets: AccuracyTarget[];
  max_outage_area_pct: number;
  visibility_mode: VisibilityMode;
  required_detectable: number;
  required_los: number;
  gdop_threshold: number;
  angular_spread_min_deg: number;
  redundancy_mode: RedundancyMode;
  grid_spacing_m: number;
  wall_candidate_spacing_m: number;
  body_shadow_enabled: boolean;
  max_saved_scenarios_per_project: number;
}

export interface CostModel {
  schema_version: number;
  currency: string;
  hardware_unit_cost: Record<string, number>;
  mount_labor_cost_by_type: Record<MountType, number>;
  manual_preference_bonus: number;
}

export interface TrackingZone {
  id: string;
  polygon: Point2D[];
  mount_height_default_m: number;
  allowed_mount_types: MountType[];
}

export interface Wall {
  id: string;
  p1: Point2D;
  p2: Point2D;
  height_m: number;
  material_id: string | null;
  blocks_los: boolean | null;
  reflection_risk: ReflectionRisk;
}

export interface Obstacle {
  id: string;
  polygon: Point2D[];
  object_type: ObjectType;
  material_id: string | null;
  blocks_los: boolean | null;
  reflection_risk: ReflectionRisk;
}

export interface Column {
  id: string;
  x: number;
  y: number;
  material_id: string | null;
  mountable: boolean;
  mount_height_m: number;
}

export interface Rack {
  id: string;
  polygon: Point2D[];
  material_id: string | null;
  mountable_endcaps: Point2D[];
}

export interface CeilingZone {
  id: string;
  polygon: Point2D[];
  grid_spacing_m: number;
  mount_height_m: number;
}

export interface NoMountZone {
  id: string;
  polygon: Point2D[];
}

export interface ManualCandidate {
  id: string;
  x: number;
  y: number;
  mount_type: MountType;
  mount_height_m: number;
  antenna_orientation: AntennaOrientation;
  preferred: boolean;
}

export interface ReferencePoint {
  x: number;
  y: number;
  label: string;
}

export interface Constraints {
  forced_candidate_ids: string[];
  banned_candidate_ids: string[];
  locked_anchor_ids: string[];
}

export interface Validation {
  measured_anchor_positions: never[];
  test_tag_points: never[];
  measured_error_samples: never[];
  post_install_correction_factor: number | null;
}

export interface SelectedAnchor {
  id: string;
  candidate_id: string | null;
  x: number;
  y: number;
  z: number;
  mount_type: MountType;
  antenna_orientation: AntennaOrientation;
  hardware_profile_id: string;
}

export interface ScenarioEvaluation {
  passes_site: boolean;
  num_anchors: number;
  total_cost: number;
  currency: string;
  per_target_area_pct: number[];
  outage_pct: number;
  visibility_pass_pct: number;
  gdop_pass_pct: number;
  angular_spread_pass_pct: number;
  redundancy_verified: boolean;
}

export interface WeakZone {
  id: string;
  polygon: Point2D[];
  area_m2: number;
  centroid: Point2D;
  severity: "low" | "medium" | "high";
  dominant_fail_reason: string;
  failing_point_count: number;
  worst_p_percentile: number | null;
  worst_p_error_m: number | null;
  suggested_fix: string;
}

export interface Scenario {
  id: string;
  label: string;
  parent_scenario_id: string | null;
  created_at_iso: string;
  selected_anchors: SelectedAnchor[];
  evaluation: ScenarioEvaluation | null;
  monte_carlo_results_filename: string | null;
  weak_zones: WeakZone[];
  notes: string;
}

export interface SiteModel {
  schema_version: 1;
  project_name: string;
  units: Units;
  blueprint: Blueprint;
  hardware_profile_id: string;
  default_material_id: string;
  tag: Tag;
  settings: Settings;
  cost_model: CostModel;
  tracking_zones: TrackingZone[];
  walls: Wall[];
  obstacles: Obstacle[];
  columns: Column[];
  racks: Rack[];
  ceiling_zones: CeilingZone[];
  no_mount_zones: NoMountZone[];
  manual_candidates: ManualCandidate[];
  reference_point: ReferencePoint | null;
  constraints: Constraints;
  validation: Validation;
  scenarios: Scenario[];
  active_scenario_id: string | null;
}
