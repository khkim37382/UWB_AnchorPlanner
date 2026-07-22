"""evaluate_layout — pure scoring function for a candidate selection.

This is the optimizer's seam: greedy/local-search/MILP/SA all call into
evaluate_layout() with a candidate-id subset and read pass/fail + per-point
diagnostics back. Implementation reads only from PhysicsTable (precomputed)
+ SiteModel.settings + SiteModel.cost_model.

Per-point pass semantics (AND of all constraints):

  1. visibility:
        detectable_count >= settings.required_detectable
        AND  (if mode == "mixed")  los_count >= settings.required_los
        OR   (if mode == "los_only") los_count >= settings.required_detectable
        OR   (if mode == "any_detectable") no LOS check
  2. CRLB solvable: ≥3 detectable anchors with finite σ
  3. GDOP <= settings.gdop_threshold
  4. angular_spread >= settings.angular_spread_min_deg
  5. for every AccuracyTarget T:  error_at_percentile(T.percentile, bias) <= T.threshold_m

A point is in OUTAGE if detectable_count < 3 (cannot localize at all). Outage
is counted separately so the site-level constraint
`outage_pct <= max_outage_area_pct` can fail independently of the accuracy
targets.

Site passes iff:
    outage_pct <= settings.max_outage_area_pct
    AND  for every AccuracyTarget T:
            area_pct_passing(T) >= T.required_area_pct
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from anchorplan.optimize.candidates import Candidate
from anchorplan.optimize.physics_table import PhysicsTable
from anchorplan.physics import error_at_percentile, position_crlb_2d
from anchorplan.physics.crlb import _angular_spread_deg
from anchorplan.schema.cost import CostModel
from anchorplan.schema.site import AccuracyTarget, Settings, SiteModel


# ---------------------------------------------------------------- results


@dataclass
class TargetResult:
    """Aggregate stats for one accuracy_target row."""

    percentile: float
    threshold_m: float
    required_area_pct: float
    area_pct_passing: float
    target_passes_site: bool


@dataclass
class PerPointResult:
    """Detailed status for one grid point. Used by the report / heatmap /
    weak-zone clustering."""

    point_id: int
    x: float
    y: float
    detectable_count: int
    los_count: int
    visibility_pass: bool
    crlb_solvable: bool
    gdop: float
    gdop_pass: bool
    angular_spread_deg: float
    angular_spread_pass: bool
    in_outage: bool
    errors_at_targets_m: list[float]
    per_target_pass: list[bool]
    overall_pass: bool
    failure_reasons: list[str] = field(default_factory=list)


@dataclass
class EvaluationResult:
    """Top-level return value of evaluate_layout."""

    passes_site: bool
    num_anchors: int
    total_cost: float
    currency: str

    n_grid_points: int
    n_passing_overall: int
    overall_pass_pct: float
    outage_pct: float
    visibility_pass_pct: float
    gdop_pass_pct: float
    angular_spread_pass_pct: float

    per_target: list[TargetResult]
    per_point: list[PerPointResult]

    selected_candidate_ids: list[str]
    site_pass_reasons: list[str]

    @property
    def weak_points(self) -> list[PerPointResult]:
        return [p for p in self.per_point if not p.overall_pass]


# ---------------------------------------------------------------- visibility


def _visibility_pass(
    detectable_count: int, los_count: int, settings: Settings
) -> bool:
    mode = settings.visibility_mode
    if mode == "any_detectable":
        return detectable_count >= settings.required_detectable
    if mode == "los_only":
        return los_count >= settings.required_detectable
    # mixed
    return (
        detectable_count >= settings.required_detectable
        and los_count >= settings.required_los
    )


# ---------------------------------------------------------------- main entry


def evaluate_layout(
    selected_candidate_ids: list[str],
    table: PhysicsTable,
    site: SiteModel,
    cost_model: CostModel | None = None,
) -> EvaluationResult:
    """Score a candidate layout against the site's pass/fail constraints.

    Parameters
    ----------
    selected_candidate_ids
        IDs of the candidates picked for this layout. Unknown IDs raise.
    table
        The precomputed PhysicsTable for `site`.
    site
        Source of Settings + AccuracyTargets + CostModel (unless overridden).
    cost_model
        Optional CostModel override. Defaults to `site.cost_model`.
    """
    cost_model = cost_model or site.cost_model
    settings = site.settings
    targets: list[AccuracyTarget] = list(settings.accuracy_targets)
    n_targets = len(targets)

    # Resolve selected → row indices into the physics table
    rows = np.array(
        [table.candidate_row(cid) for cid in selected_candidate_ids], dtype=int
    )
    selected_candidates: list[Candidate] = (
        [table.candidates[r] for r in rows] if rows.size else []
    )
    selected_xy = (
        np.array([(c.x, c.y) for c in selected_candidates], dtype=float)
        if selected_candidates
        else np.zeros((0, 2), dtype=float)
    )
    num_anchors = len(rows)

    # Cost
    total_cost = sum(
        cost_model.cost_of(c.mount_type, c.hardware_profile_id, c.preferred)
        for c in selected_candidates
    )

    # Slice the physics table down to the selected anchors
    if rows.size:
        det = table.detectable[rows]  # (|S|, P)
        los = table.los_clear[rows] & det  # LOS counts only among detectable
        sigma = table.sigma_m[rows]
        bias_mean = table.bias_mean_m[rows]
    else:
        det = np.zeros((0, table.n_grid_points), dtype=bool)
        los = np.zeros_like(det)
        sigma = np.zeros((0, table.n_grid_points), dtype=float)
        bias_mean = np.zeros_like(sigma)

    detectable_count = det.sum(axis=0).astype(int)  # (P,)
    los_count = los.sum(axis=0).astype(int)

    per_point: list[PerPointResult] = []
    in_outage = detectable_count < 3

    # Per-target aggregates
    target_pass_counts = np.zeros(n_targets, dtype=int)
    visibility_pass_count = 0
    gdop_pass_count = 0
    angular_spread_pass_count = 0
    overall_pass_count = 0

    gdop_threshold = settings.gdop_threshold
    spread_threshold = settings.angular_spread_min_deg
    los_only = settings.visibility_mode == "los_only"

    for j, gp in enumerate(table.grid_points):
        det_mask = det[:, j]
        # For los_only mode, restrict CRLB anchors to LOS-clear only
        crlb_mask = (los[:, j] if los_only else det_mask)

        d_count = int(detectable_count[j])
        l_count = int(los_count[j])
        outage = bool(in_outage[j])
        vis_ok = _visibility_pass(d_count, l_count, settings)

        crlb_solvable = False
        gdop = float("inf")
        spread_deg = (
            _angular_spread_deg(selected_xy, np.array((gp.x, gp.y)))
            if selected_xy.size
            else 0.0
        )
        errors = [float("inf")] * n_targets
        target_pass = [False] * n_targets

        if crlb_mask.sum() >= 3:
            anchors_xy = np.array(
                [(c.x, c.y) for c, m in zip(selected_candidates, crlb_mask) if m],
                dtype=float,
            )
            sigmas = sigma[crlb_mask, j]
            biases = bias_mean[crlb_mask, j]
            tag_pos = np.array((gp.x, gp.y), dtype=float)
            bound = position_crlb_2d(anchors_xy, sigmas, tag_pos)
            if bound.is_solvable():
                crlb_solvable = True
                gdop = float(bound.gdop)
                # NLOS bias pushes radial error up. It does NOT sum across
                # anchors — the position is a weighted least-squares fit, so
                # the effective position bias is the inverse-variance-weighted
                # mean of the per-anchor range biases (the close, low-σ, LOS
                # anchors that pin the fix dominate, and their bias is ~0).
                # Summing here made predicted error grow with anchor count,
                # which is backwards.
                _w = 1.0 / np.maximum(sigmas, 1e-9) ** 2
                bias_total = float((_w * biases).sum() / _w.sum())
                for k, t in enumerate(targets):
                    errors[k] = error_at_percentile(
                        bound, t.percentile, bias_m=bias_total
                    )
                    target_pass[k] = (
                        vis_ok
                        and (gdop <= gdop_threshold)
                        and (spread_deg >= spread_threshold)
                        and (errors[k] <= t.threshold_m)
                    )

        gdop_ok = crlb_solvable and (gdop <= gdop_threshold)
        spread_ok = spread_deg >= spread_threshold

        overall = vis_ok and crlb_solvable and gdop_ok and spread_ok and all(target_pass)

        reasons: list[str] = []
        if outage:
            reasons.append("outage")
        if not vis_ok:
            reasons.append("visibility")
        if not crlb_solvable:
            reasons.append("crlb_unsolvable")
        if not gdop_ok and crlb_solvable:
            reasons.append("gdop")
        if not spread_ok:
            reasons.append("angular_spread")
        for k, ok in enumerate(target_pass):
            if not ok and crlb_solvable and vis_ok and gdop_ok and spread_ok:
                # Only flag target failure when the prerequisites are met,
                # to keep the failure list pointing at the *root* cause.
                reasons.append(f"target_p{int(targets[k].percentile)}")

        per_point.append(
            PerPointResult(
                point_id=gp.id,
                x=gp.x,
                y=gp.y,
                detectable_count=d_count,
                los_count=l_count,
                visibility_pass=vis_ok,
                crlb_solvable=crlb_solvable,
                gdop=gdop,
                gdop_pass=gdop_ok,
                angular_spread_deg=spread_deg,
                angular_spread_pass=spread_ok,
                in_outage=outage,
                errors_at_targets_m=errors,
                per_target_pass=target_pass,
                overall_pass=overall,
                failure_reasons=reasons,
            )
        )

        if vis_ok:
            visibility_pass_count += 1
        if gdop_ok:
            gdop_pass_count += 1
        if spread_ok:
            angular_spread_pass_count += 1
        for k, ok in enumerate(target_pass):
            if ok:
                target_pass_counts[k] += 1
        if overall:
            overall_pass_count += 1

    n = table.n_grid_points
    pct = (lambda c: 100.0 * c / n) if n > 0 else (lambda c: 0.0)

    n_outage = int(in_outage.sum())
    outage_pct = pct(n_outage)
    overall_pass_pct = pct(overall_pass_count)
    visibility_pass_pct = pct(visibility_pass_count)
    gdop_pass_pct = pct(gdop_pass_count)
    angular_spread_pass_pct = pct(angular_spread_pass_count)

    per_target_results = []
    for k, t in enumerate(targets):
        area = pct(int(target_pass_counts[k]))
        per_target_results.append(
            TargetResult(
                percentile=t.percentile,
                threshold_m=t.threshold_m,
                required_area_pct=t.required_area_pct,
                area_pct_passing=area,
                target_passes_site=area >= t.required_area_pct,
            )
        )

    # Site-level pass
    site_reasons: list[str] = []
    if outage_pct > settings.max_outage_area_pct:
        site_reasons.append(
            f"outage_pct={outage_pct:.2f}% exceeds max_outage_area_pct="
            f"{settings.max_outage_area_pct:.2f}%"
        )
    for k, tr in enumerate(per_target_results):
        if not tr.target_passes_site:
            site_reasons.append(
                f"p{int(tr.percentile)}≤{tr.threshold_m}m only passes at "
                f"{tr.area_pct_passing:.2f}% (need ≥{tr.required_area_pct:.2f}%)"
            )

    # Hard 100%-coverage requirement. coverage_mode is the authority on what
    # "covered" means (see Settings.coverage_mode); both modes demand every
    # grid point be covered, so any shortfall fails the site. This is what the
    # greedy optimizer drives toward — it keeps adding anchors until passes_site
    # is True or it exhausts candidates / the anchor cap.
    if settings.coverage_mode == "full_pass":
        n_failing = n - overall_pass_count
        if n_failing > 0:
            site_reasons.append(
                f"{n_failing} of {n} grid point(s) do not fully pass "
                f"(coverage_mode=full_pass requires 100% overall pass)"
            )
    elif settings.coverage_mode == "no_outage":
        if n_outage > 0:
            site_reasons.append(
                f"{n_outage} of {n} grid point(s) in outage "
                f"(coverage_mode=no_outage requires 0% outage)"
            )

    passes_site = len(site_reasons) == 0

    return EvaluationResult(
        passes_site=passes_site,
        num_anchors=num_anchors,
        total_cost=float(total_cost),
        currency=cost_model.currency,
        n_grid_points=n,
        n_passing_overall=overall_pass_count,
        overall_pass_pct=overall_pass_pct,
        outage_pct=outage_pct,
        visibility_pass_pct=visibility_pass_pct,
        gdop_pass_pct=gdop_pass_pct,
        angular_spread_pass_pct=angular_spread_pass_pct,
        per_target=per_target_results,
        per_point=per_point,
        selected_candidate_ids=list(selected_candidate_ids),
        site_pass_reasons=site_reasons,
    )
