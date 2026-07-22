"""SiteModel — full project schema.

A SiteModel is the JSON contract between the React/Konva annotation editor,
the Python optimizer/physics layer, and the .anchorproj persistence layer.
The editor produces it; the optimizer consumes it; the PDF report cites it.

Everything is structured for v2 expansion (per-wall materials, per-anchor
hardware overrides, calibration ingest, scenario diffing). v1 fills in only
the fields it actually uses.
"""
from __future__ import annotations

from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from anchorplan.schema.cost import CostModel, MountType

# ----- enums --------------------------------------------------------------

SCHEMA_VERSION = 1

Units = Literal["ft", "m"]
ObjectType = Literal[
    "wall", "machine", "rack", "column", "room", "obstacle", "unknown"
]
ReflectionRisk = Literal["low", "medium", "high"]
VisibilityMode = Literal["any_detectable", "los_only", "mixed"]
RedundancyMode = Literal["none", "n_minus_1"]
# How much of the tracking grid must be covered for the site to pass. Both
# modes demand 100% of grid points — they differ only in what "covered" means:
#   full_pass — every point must fully pass (visibility, CRLB, GDOP, angular
#               spread, AND every accuracy target). Strictest; matches the
#               all-green coverage map.
#   no_outage — every point must be detectable by >=3 anchors (0% outage);
#               accuracy targets still gate at their configured area %.
CoverageMode = Literal["full_pass", "no_outage"]
TagType = Literal["worker-worn"]  # v1 only
AntennaOrientation = Literal[
    "wall_horizontal", "ceiling_downward", "pole_omni", "manual"
]
WarningSeverity = Literal["blocker", "warning", "info"]

# ----- primitives ---------------------------------------------------------


class Point2D(BaseModel):
    model_config = ConfigDict(extra="forbid")
    x: float
    y: float


def _ring_is_valid(ring: list[Point2D]) -> bool:
    """Polygon needs ≥3 distinct vertices."""
    if len(ring) < 3:
        return False
    distinct = {(round(p.x, 6), round(p.y, 6)) for p in ring}
    return len(distinct) >= 3


# ----- blueprint / scale --------------------------------------------------


class ScaleLine(BaseModel):
    model_config = ConfigDict(extra="forbid")
    x1: float
    y1: float
    x2: float
    y2: float
    real_distance: float = Field(gt=0.0)


class Scale(BaseModel):
    model_config = ConfigDict(extra="forbid")
    real_per_px: float = Field(gt=0.0)
    scale_line: ScaleLine


class Blueprint(BaseModel):
    """References the blueprint image bundled inside the .anchorproj zip."""

    model_config = ConfigDict(extra="forbid")
    image_filename: str = Field(min_length=1)
    scale: Scale


# ----- tag ----------------------------------------------------------------


class Tag(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: TagType = "worker-worn"
    height_m: float = Field(gt=0.0)
    antenna_id: str = Field(min_length=1, default="omnidirectional")


# ----- geometry -----------------------------------------------------------


class TrackingZone(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    polygon: list[Point2D]
    mount_height_default_m: float = Field(gt=0.0)
    allowed_mount_types: list[MountType] = Field(
        default_factory=lambda: ["wall", "ceiling", "column", "rack", "manual"]
    )

    @model_validator(mode="after")
    def _polygon_valid(self) -> "TrackingZone":
        if not _ring_is_valid(self.polygon):
            raise ValueError(
                f"tracking_zone {self.id!r}: polygon must have ≥3 distinct vertices"
            )
        return self


class Wall(BaseModel):
    """Wall as a 2D segment with floor-to-ceiling height (the simulator's
    convention).

    material_id: None means "inherit site default_material_id". Per-wall
    material annotation is supported by the schema but deferred from v1 UI.

    blocks_los: None means "inherit the material's blocks_los flag". An
    explicit True/False overrides the material — useful for e.g. an armored
    door (drywall material but treat as a hard blocker) or a glass curtain
    (concrete frame but mostly LOS).
    """

    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    p1: Point2D
    p2: Point2D
    height_m: float = Field(gt=0.0, default=3.0)
    material_id: str | None = None
    blocks_los: bool | None = None
    reflection_risk: ReflectionRisk = "medium"


class Obstacle(BaseModel):
    """Generic obstacle polygon — machinery, racks (as solid blockers),
    enclosed rooms, etc.

    `blocks_los=None` (default) inherits the material's blocks_los flag;
    explicit True/False overrides it.
    """

    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    polygon: list[Point2D]
    object_type: ObjectType = "obstacle"
    material_id: str | None = None
    blocks_los: bool | None = None
    reflection_risk: ReflectionRisk = "medium"

    @model_validator(mode="after")
    def _polygon_valid(self) -> "Obstacle":
        if not _ring_is_valid(self.polygon):
            raise ValueError(
                f"obstacle {self.id!r}: polygon must have ≥3 distinct vertices"
            )
        return self


class Column(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    x: float
    y: float
    material_id: str | None = None
    mountable: bool = True
    mount_height_m: float = Field(gt=0.0, default=3.0)


class Rack(BaseModel):
    """Rack/shelving. mountable_endcaps are explicit point candidates."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    polygon: list[Point2D]
    material_id: str | None = None
    mountable_endcaps: list[Point2D] = Field(default_factory=list)

    @model_validator(mode="after")
    def _polygon_valid(self) -> "Rack":
        if not _ring_is_valid(self.polygon):
            raise ValueError(
                f"rack {self.id!r}: polygon must have ≥3 distinct vertices"
            )
        return self


class CeilingZone(BaseModel):
    """Zone where ceiling-mount candidates are generated on a grid."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    polygon: list[Point2D]
    grid_spacing_m: float = Field(gt=0.0)
    mount_height_m: float = Field(gt=0.0)

    @model_validator(mode="after")
    def _polygon_valid(self) -> "CeilingZone":
        if not _ring_is_valid(self.polygon):
            raise ValueError(
                f"ceiling_zone {self.id!r}: polygon must have ≥3 distinct vertices"
            )
        return self


class NoMountZone(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    polygon: list[Point2D]

    @model_validator(mode="after")
    def _polygon_valid(self) -> "NoMountZone":
        if not _ring_is_valid(self.polygon):
            raise ValueError(
                f"no_mount_zone {self.id!r}: polygon must have ≥3 distinct vertices"
            )
        return self


class NoCeilingZone(BaseModel):
    """Zone where ceiling-mount candidates are suppressed. Unlike a
    no_mount_zone, wall/column mounts in the same area are still allowed —
    this just marks where an anchor can't go on the ceiling (skylight, atrium,
    open-to-below, high bay, exposed structure)."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    polygon: list[Point2D]

    @model_validator(mode="after")
    def _polygon_valid(self) -> "NoCeilingZone":
        if not _ring_is_valid(self.polygon):
            raise ValueError(
                f"no_ceiling_zone {self.id!r}: polygon must have ≥3 distinct vertices"
            )
        return self


class ManualCandidate(BaseModel):
    """User-marked anchor candidate. `preferred=True` applies the
    CostModel.manual_preference_bonus."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    x: float
    y: float
    mount_type: MountType = "manual"
    mount_height_m: float = Field(gt=0.0)
    antenna_orientation: AntennaOrientation = "manual"
    preferred: bool = False


class ReferencePoint(BaseModel):
    """Origin from which anchor placement offsets are reported in the PDF/CSV."""

    model_config = ConfigDict(extra="forbid")
    x: float
    y: float
    label: str = "reference"


# ----- settings -----------------------------------------------------------


class AccuracyTarget(BaseModel):
    """One row of the generic accuracy floor primitive.

    Example: AccuracyTarget(percentile=90, threshold_m=0.50, required_area_pct=90)
    reads as "p90 of position error must be ≤ 0.50 m across ≥ 90% of the
    tracking area."
    """

    model_config = ConfigDict(extra="forbid")
    percentile: float = Field(gt=0.0, le=100.0)
    threshold_m: float = Field(gt=0.0)
    required_area_pct: float = Field(gt=0.0, le=100.0)


def _default_accuracy_targets() -> list[AccuracyTarget]:
    return [
        AccuracyTarget(percentile=90, threshold_m=0.50, required_area_pct=90),
        AccuracyTarget(percentile=99, threshold_m=1.00, required_area_pct=99),
    ]


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    accuracy_targets: list[AccuracyTarget] = Field(
        default_factory=_default_accuracy_targets
    )
    # The site must cover 100% of the grid. coverage_mode picks the definition
    # of "covered" (see the type alias above). This is the hard pass criterion;
    # max_outage_area_pct below is subsumed by it and kept only for back-compat.
    coverage_mode: CoverageMode = "full_pass"
    max_outage_area_pct: float = Field(default=2.0, ge=0.0, le=100.0)

    visibility_mode: VisibilityMode = "mixed"
    required_detectable: int = Field(default=4, ge=1)
    required_los: int = Field(default=3, ge=0)

    gdop_threshold: float = Field(default=4.0, gt=0.0)
    angular_spread_min_deg: float = Field(default=30.0, ge=0.0, le=360.0)

    redundancy_mode: RedundancyMode = "none"

    grid_spacing_m: float = Field(default=1.0, gt=0.0)
    wall_candidate_spacing_m: float = Field(default=5.0, gt=0.0)
    body_shadow_enabled: bool = False

    # Ceiling mounting. When enabled, the optimizer may place anchors on the
    # ceiling over the tracking area (a grid at ceiling_candidate_spacing_m at
    # height ceiling_mount_height_m) — the only way to give enclosed rooms a
    # clear line of sight. Areas drawn as no_ceiling_zones are excluded.
    ceiling_mount_enabled: bool = True
    ceiling_candidate_spacing_m: float = Field(default=5.0, gt=0.0)
    ceiling_mount_height_m: float = Field(default=3.0, gt=0.0)

    max_saved_scenarios_per_project: int = Field(default=10, ge=1, le=100)

    @model_validator(mode="after")
    def _consistency(self) -> "Settings":
        if self.required_los > self.required_detectable:
            raise ValueError(
                "required_los cannot exceed required_detectable "
                f"({self.required_los} > {self.required_detectable})"
            )
        if not self.accuracy_targets:
            raise ValueError("accuracy_targets must contain at least one target")
        return self


# ----- constraints --------------------------------------------------------


class Constraints(BaseModel):
    """Optimizer constraints set by the user via the editor."""

    model_config = ConfigDict(extra="forbid")
    forced_candidate_ids: list[str] = Field(default_factory=list)
    banned_candidate_ids: list[str] = Field(default_factory=list)
    locked_anchor_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _disjoint(self) -> "Constraints":
        forced = set(self.forced_candidate_ids)
        banned = set(self.banned_candidate_ids)
        overlap = forced & banned
        if overlap:
            raise ValueError(
                f"forced_candidate_ids and banned_candidate_ids must be disjoint; "
                f"overlap: {sorted(overlap)}"
            )
        return self


# ----- validation hooks (schema-only in v1) ------------------------------


class MeasuredAnchorPosition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    anchor_id: str = Field(min_length=1)
    x: float
    y: float
    z: float


class TestTagPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str
    x: float
    y: float
    z: float


class MeasuredErrorSample(BaseModel):
    model_config = ConfigDict(extra="forbid")
    test_tag_label: str
    measured_x: float
    measured_y: float
    truth_x: float
    truth_y: float


class Validation(BaseModel):
    """Schema-only in v1. v2 will ingest these post-install for calibration."""

    model_config = ConfigDict(extra="forbid")
    measured_anchor_positions: list[MeasuredAnchorPosition] = Field(
        default_factory=list
    )
    test_tag_points: list[TestTagPoint] = Field(default_factory=list)
    measured_error_samples: list[MeasuredErrorSample] = Field(default_factory=list)
    post_install_correction_factor: float | None = None


# ----- scenarios ----------------------------------------------------------


class SelectedAnchor(BaseModel):
    """A candidate chosen by the optimizer for a scenario."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    candidate_id: str | None = None
    x: float
    y: float
    z: float
    mount_type: MountType
    antenna_orientation: AntennaOrientation
    hardware_profile_id: str = "dwm3000"


class ScenarioEvaluation(BaseModel):
    """Aggregate metrics produced by evaluate_layout()."""

    model_config = ConfigDict(extra="forbid")
    passes_site: bool
    num_anchors: int = Field(ge=0)
    total_cost: float
    currency: str
    per_target_area_pct: list[float]  # parallel to settings.accuracy_targets
    outage_pct: float
    visibility_pass_pct: float
    gdop_pass_pct: float
    angular_spread_pass_pct: float
    redundancy_verified: bool = False


class WeakZone(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    polygon: list[Point2D]
    area_m2: float = Field(ge=0.0)
    centroid: Point2D
    severity: Literal["low", "medium", "high"]
    dominant_fail_reason: str
    failing_point_count: int = Field(ge=0)
    worst_p_percentile: float | None = None
    worst_p_error_m: float | None = None
    suggested_fix: str = ""


class Scenario(BaseModel):
    """A named layout snapshot. v1 supports save/duplicate/delete; the diff
    view is deferred to v1.5 — the schema is already in place."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    label: str = Field(min_length=1)
    parent_scenario_id: str | None = None
    created_at_iso: str
    selected_anchors: list[SelectedAnchor] = Field(default_factory=list)
    evaluation: ScenarioEvaluation | None = None
    monte_carlo_results_filename: str | None = None
    weak_zones: list[WeakZone] = Field(default_factory=list)
    notes: str = ""


# ----- top-level SiteModel ------------------------------------------------


class SiteModel(BaseModel):
    """Full project — what the editor saves and the optimizer reads."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = SCHEMA_VERSION
    project_name: str = Field(min_length=1)
    units: Units = "m"

    blueprint: Blueprint
    hardware_profile_id: str = "dwm3000"
    default_material_id: str = "default"
    tag: Tag
    settings: Settings = Field(default_factory=Settings)
    cost_model: CostModel = Field(default_factory=CostModel)

    # Geometry
    tracking_zones: list[TrackingZone] = Field(default_factory=list)
    walls: list[Wall] = Field(default_factory=list)
    obstacles: list[Obstacle] = Field(default_factory=list)
    columns: list[Column] = Field(default_factory=list)
    racks: list[Rack] = Field(default_factory=list)
    ceiling_zones: list[CeilingZone] = Field(default_factory=list)
    no_mount_zones: list[NoMountZone] = Field(default_factory=list)
    no_ceiling_zones: list[NoCeilingZone] = Field(default_factory=list)
    manual_candidates: list[ManualCandidate] = Field(default_factory=list)
    reference_point: ReferencePoint | None = None

    constraints: Constraints = Field(default_factory=Constraints)
    validation: Validation = Field(default_factory=Validation)

    scenarios: list[Scenario] = Field(default_factory=list)
    active_scenario_id: str | None = None

    @field_validator("schema_version")
    @classmethod
    def _accepted_version(cls, v: int) -> int:
        if v != SCHEMA_VERSION:
            raise ValueError(
                f"unsupported SiteModel schema_version {v}; "
                f"this build understands version {SCHEMA_VERSION}"
            )
        return v

    @model_validator(mode="after")
    def _cross_checks(self) -> "SiteModel":
        # Unique IDs within each geometry collection
        for name, coll in (
            ("tracking_zones", self.tracking_zones),
            ("walls", self.walls),
            ("obstacles", self.obstacles),
            ("columns", self.columns),
            ("racks", self.racks),
            ("ceiling_zones", self.ceiling_zones),
            ("no_mount_zones", self.no_mount_zones),
            ("no_ceiling_zones", self.no_ceiling_zones),
            ("manual_candidates", self.manual_candidates),
            ("scenarios", self.scenarios),
        ):
            ids = [obj.id for obj in coll]
            dupes = {x for x in ids if ids.count(x) > 1}
            if dupes:
                raise ValueError(f"{name} has duplicate ids: {sorted(dupes)}")

        # Scenarios cap
        if len(self.scenarios) > self.settings.max_saved_scenarios_per_project:
            raise ValueError(
                f"saved scenarios ({len(self.scenarios)}) exceed cap "
                f"({self.settings.max_saved_scenarios_per_project}). "
                "Duplicate/export/delete an existing scenario before saving another."
            )

        # active_scenario_id must resolve
        if self.active_scenario_id is not None:
            scenario_ids = {s.id for s in self.scenarios}
            if self.active_scenario_id not in scenario_ids:
                raise ValueError(
                    f"active_scenario_id {self.active_scenario_id!r} not in scenarios"
                )

        # parent_scenario_id must resolve when set
        scenario_ids = {s.id for s in self.scenarios}
        for s in self.scenarios:
            if s.parent_scenario_id is not None and s.parent_scenario_id not in scenario_ids:
                raise ValueError(
                    f"scenario {s.id!r} parent_scenario_id "
                    f"{s.parent_scenario_id!r} does not resolve"
                )

        return self
