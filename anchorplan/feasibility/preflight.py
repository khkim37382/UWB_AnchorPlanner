"""Feasibility pre-flight warnings.

Catches obvious 'this run can't possibly succeed' or 'this run is going to
return junk' situations BEFORE the optimizer eats minutes of compute. Two
classes of checks:

  - site-only checks (no compute required) — run before candidate generation
  - post-candidate checks — run after candidates and grid points exist

The orchestrator calls run_preflight() once after both stages. Blockers
abort the run; warnings/info are reported but don't gate execution.

Each Warning is tagged with:
  severity: one of {blocker, warning, info}
  code: stable identifier the UI/CSV/PDF can look up
  message: human-readable
  related_object_ids: which SiteModel objects the warning refers to
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from shapely.geometry import Polygon as ShapelyPolygon

from anchorplan.schema.hardware import HardwareProfile
from anchorplan.schema.material import MaterialLibrary
from anchorplan.schema.site import Point2D, SiteModel

# `anchorplan.optimize.*` imports `run_preflight` at module load via
# `solver.py`, so we can't pull `Candidate` / `GridPoint` at the top of
# this module without a circular import. Use TYPE_CHECKING for type
# annotations only — these aren't needed at runtime here.
if TYPE_CHECKING:
    from anchorplan.optimize.candidates import Candidate
    from anchorplan.optimize.grid import GridPoint

WarningSeverity = Literal["blocker", "warning", "info"]


@dataclass(frozen=True)
class Warning:
    severity: WarningSeverity
    code: str
    message: str
    related_object_ids: list[str] = field(default_factory=list)


@dataclass
class FeasibilityReport:
    warnings: list[Warning]

    @property
    def blockers(self) -> list[Warning]:
        return [w for w in self.warnings if w.severity == "blocker"]

    @property
    def has_blockers(self) -> bool:
        return any(w.severity == "blocker" for w in self.warnings)

    @property
    def by_severity(self) -> dict[str, list[Warning]]:
        out: dict[str, list[Warning]] = {"blocker": [], "warning": [], "info": []}
        for w in self.warnings:
            out[w.severity].append(w)
        return out


# ---------------------------------------------------------------- helpers


def _polygon_area(points: list[Point2D]) -> float:
    return float(ShapelyPolygon([(p.x, p.y) for p in points]).area)


# ---------------------------------------------------------------- checks


def _site_only_checks(
    site: SiteModel, hardware: HardwareProfile, materials: MaterialLibrary
) -> list[Warning]:
    out: list[Warning] = []

    # No tracking zones → nothing to score
    if not site.tracking_zones:
        out.append(
            Warning(
                severity="blocker",
                code="no_tracking_zone",
                message="No tracking zones defined. Draw at least one tracking polygon.",
            )
        )

    # Hardware profile id must match the one provided
    if site.hardware_profile_id != hardware.id:
        out.append(
            Warning(
                severity="blocker",
                code="unknown_hardware_profile",
                message=(
                    f"Site references hardware_profile_id={site.hardware_profile_id!r} "
                    f"but the loaded profile is {hardware.id!r}."
                ),
            )
        )

    # Default material must resolve in the library
    if not materials.has(site.default_material_id):
        out.append(
            Warning(
                severity="blocker",
                code="unknown_default_material",
                message=(
                    f"default_material_id={site.default_material_id!r} not in the "
                    f"material library (available: {materials.ids()})."
                ),
            )
        )

    # Per-object material references must resolve (else CRLB will fall back
    # to the default — usually a silent mistake)
    missing: list[tuple[str, str]] = []
    for w in site.walls:
        if w.material_id and not materials.has(w.material_id):
            missing.append((w.id, w.material_id))
    for o in site.obstacles:
        if o.material_id and not materials.has(o.material_id):
            missing.append((o.id, o.material_id))
    for c in site.columns:
        if c.material_id and not materials.has(c.material_id):
            missing.append((c.id, c.material_id))
    for r in site.racks:
        if r.material_id and not materials.has(r.material_id):
            missing.append((r.id, r.material_id))
    if missing:
        ids = [m[0] for m in missing]
        unknown = sorted({m[1] for m in missing})
        out.append(
            Warning(
                severity="warning",
                code="referenced_material_missing",
                message=(
                    f"{len(missing)} geometry object(s) reference material(s) "
                    f"{unknown} not in the library — they will use "
                    f"default_material_id={site.default_material_id!r}."
                ),
                related_object_ids=ids,
            )
        )

    # Obstacle dominance — if an obstacle covers >30% of a tracking zone the
    # plan is probably mis-annotated (an obstacle that big usually means the
    # tracking zone was drawn over a forbidden area).
    for zone in site.tracking_zones:
        zone_area = _polygon_area(zone.polygon)
        if zone_area <= 0:
            continue
        zone_poly = ShapelyPolygon([(p.x, p.y) for p in zone.polygon])
        for obs in site.obstacles:
            obs_poly = ShapelyPolygon([(p.x, p.y) for p in obs.polygon])
            inter = zone_poly.intersection(obs_poly).area
            if inter > 0.3 * zone_area:
                out.append(
                    Warning(
                        severity="warning",
                        code="obstacle_dominates_tracking_zone",
                        message=(
                            f"Obstacle {obs.id!r} covers "
                            f"{100 * inter / zone_area:.0f}% of tracking_zone {zone.id!r}. "
                            "Confirm the tracking polygon is correct."
                        ),
                        related_object_ids=[zone.id, obs.id],
                    )
                )

    return out


def _post_candidate_checks(
    site: SiteModel,
    hardware: HardwareProfile,
    candidates: list[Candidate],
    grid_points: list[GridPoint],
) -> list[Warning]:
    out: list[Warning] = []

    if not candidates:
        out.append(
            Warning(
                severity="blocker",
                code="no_candidates_generated",
                message=(
                    "No anchor candidates were generated. Check walls/columns/"
                    "ceiling_zones/manual_candidates and the banned_candidate_ids list."
                ),
            )
        )

    if not grid_points:
        out.append(
            Warning(
                severity="blocker",
                code="no_grid_points_sampled",
                message=(
                    "No grid points sampled. Check tracking_zones and "
                    "settings.grid_spacing_m."
                ),
            )
        )

    # Forced IDs must actually exist in the candidate pool (else greedy
    # would silently never include them)
    candidate_ids = {c.id for c in candidates}
    missing_forced = [
        fid
        for fid in site.constraints.forced_candidate_ids
        if fid not in candidate_ids
    ]
    if missing_forced:
        out.append(
            Warning(
                severity="blocker",
                code="forced_id_not_in_candidates",
                message=(
                    f"forced_candidate_ids include {missing_forced} which do not "
                    "exist in the generated candidate set. They may have been "
                    "removed by a no_mount_zone or by being banned."
                ),
                related_object_ids=missing_forced,
            )
        )

    banned_redundant = [
        bid
        for bid in site.constraints.banned_candidate_ids
        if bid not in candidate_ids
        # If the id isn't in the pool the ban has no effect → info only
    ]
    if banned_redundant:
        out.append(
            Warning(
                severity="info",
                code="banned_id_not_in_candidates",
                message=(
                    f"{len(banned_redundant)} banned IDs are not in the generated "
                    "candidate set (already filtered or never existed). Harmless."
                ),
                related_object_ids=banned_redundant,
            )
        )

    # Candidate count vs. visibility floor — even greedy can't make a layout
    # pass if there are fewer candidates than required_detectable.
    needed = site.settings.required_detectable
    if 0 < len(candidates) < needed:
        out.append(
            Warning(
                severity="blocker",
                code="candidate_count_below_visibility_floor",
                message=(
                    f"Only {len(candidates)} candidates available but "
                    f"required_detectable={needed}. Layout cannot satisfy visibility."
                ),
            )
        )

    # Candidate density — rule of thumb: ≥1 candidate per (max_range/3)² m² of
    # tracking area. With max_range=50 m that's 1 candidate per ~278 m².
    total_tracking_area = sum(_polygon_area(z.polygon) for z in site.tracking_zones)
    if total_tracking_area > 0 and candidates:
        density_threshold_area = (hardware.max_range_m / 3.0) ** 2
        expected_min = max(needed, int(total_tracking_area / density_threshold_area))
        if len(candidates) < expected_min:
            out.append(
                Warning(
                    severity="warning",
                    code="candidate_density_low",
                    message=(
                        f"Candidate density is low for the tracking area "
                        f"({len(candidates)} candidates over {total_tracking_area:.0f} m²). "
                        "Optimizer may struggle to satisfy accuracy targets — "
                        "consider tighter wall_candidate_spacing_m or more ceiling zones."
                    ),
                )
            )

    # Unreachable grid points: at least one candidate within max_range
    if candidates and grid_points:
        from anchorplan.physics import _sim_bridge  # noqa: F401
        import numpy as np

        # Vectorized distance check
        c_xy = np.array([(c.x, c.y) for c in candidates])
        g_xy = np.array([(p.x, p.y) for p in grid_points])
        d = np.linalg.norm(c_xy[None, :, :] - g_xy[:, None, :], axis=2)  # (P, C)
        # Number of candidates within max_range for each point
        within = (d <= hardware.max_range_m).any(axis=1)
        unreachable = int((~within).sum())
        if unreachable > 0:
            pct = 100.0 * unreachable / len(grid_points)
            out.append(
                Warning(
                    severity="warning",
                    code="unreachable_grid_points",
                    message=(
                        f"{unreachable} grid points ({pct:.1f}%) have no candidate "
                        f"within hardware.max_range_m={hardware.max_range_m:.0f} m. "
                        "These will be in outage in every layout."
                    ),
                )
            )

    return out


# ---------------------------------------------------------------- entry


def run_preflight(
    site: SiteModel,
    hardware: HardwareProfile,
    materials: MaterialLibrary,
    candidates: list[Candidate] | None = None,
    grid_points: list[GridPoint] | None = None,
) -> FeasibilityReport:
    """Run all feasibility checks and return a FeasibilityReport.

    Pass `candidates` + `grid_points` if they've already been generated to
    enable the post-candidate checks; otherwise only the site-only checks
    run.
    """
    warnings: list[Warning] = []
    warnings.extend(_site_only_checks(site, hardware, materials))
    if candidates is not None and grid_points is not None:
        warnings.extend(
            _post_candidate_checks(site, hardware, candidates, grid_points)
        )
    return FeasibilityReport(warnings=warnings)
