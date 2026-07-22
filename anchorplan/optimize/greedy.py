"""Greedy anchor-set construction.

Starts from the constraint-forced anchors and repeatedly adds the
candidate whose marginal contribution best improves the site quality
score, where the score is dominated by passing grid-point count and
penalises outage. Cost is the tie-breaker. Banned candidates are
already filtered out at PhysicsTable construction time.

This is the v1 inner solver. Greedy is set-cover-style and gives
≈(1 − 1/e) of optimal under submodular gain (our gain isn't strictly
submodular, but the heuristic is fast and effective in practice). For
non-passing-after-saturation sites the algorithm terminates and reports
the best layout it could find — that signals to the user that either
the constraints are infeasible or the candidate set is too sparse.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Literal

from anchorplan.optimize.evaluation import (
    EvaluationResult,
    PerPointResult,
    evaluate_layout,
)
from anchorplan.optimize.physics_table import PhysicsTable
from anchorplan.schema.cost import CostModel
from anchorplan.schema.site import AccuracyTarget, Settings, SiteModel

TerminationReason = Literal["site_pass", "no_improvement", "max_anchors", "empty_candidates"]


@dataclass
class GreedyResult:
    selected_candidate_ids: list[str]
    evaluation: EvaluationResult
    iterations: int
    termination_reason: TerminationReason


# ---------------------------------------------------------------- scoring


def _point_pass_margin(
    p: PerPointResult, settings: Settings, targets: list[AccuracyTarget]
) -> float:
    """A smooth "distance to passing" for one grid point, in [0, n_terms].

    Each pass sub-constraint contributes ``min(1, satisfied_ratio)`` — 1.0 when
    that constraint is met, a fraction when it's partially met. The terms sum
    to their maximum only when the point fully passes, so a point that already
    passes stops rewarding extra anchors (each term is capped at 1).

    The point of this — versus the old "sum of detectable count" term — is that
    the gradient now tracks *whatever is actually failing*. A point that has
    plenty of detectable anchors but no line-of-sight scores low on its LOS
    term, so an anchor that gives it a clear sightline is rewarded. Likewise
    for GDOP, angular spread, and per-target accuracy. This is what lets greedy
    keep placing anchors to fix LOS-/geometry-bound points instead of stalling
    at ``no_improvement`` while the site still fails.
    """
    eps = 1e-9
    terms: list[float] = []

    # --- Visibility (detectable, plus LOS where the mode requires it) ---------
    rd = max(settings.required_detectable, 1)
    mode = settings.visibility_mode
    if mode == "los_only":
        terms.append(min(1.0, p.los_count / rd))
    else:
        terms.append(min(1.0, p.detectable_count / rd))
        if mode == "mixed" and settings.required_los > 0:
            terms.append(min(1.0, p.los_count / settings.required_los))

    # --- Solvability + geometric dilution (only meaningful once solvable) -----
    if p.crlb_solvable:
        terms.append(1.0)
        terms.append(min(1.0, settings.gdop_threshold / max(p.gdop, eps)))
    else:
        # Progress toward the 3-anchor solvability floor keeps the gradient
        # alive before a fix is even computable.
        terms.append(min(1.0, p.detectable_count / 3.0))
        terms.append(0.0)

    # --- Angular spread -------------------------------------------------------
    if settings.angular_spread_min_deg > 0:
        terms.append(
            min(1.0, p.angular_spread_deg / settings.angular_spread_min_deg)
        )

    # --- Per-target accuracy (NLOS bias / σ push these up near walls) ---------
    for k, t in enumerate(targets):
        err = (
            p.errors_at_targets_m[k]
            if k < len(p.errors_at_targets_m)
            else float("inf")
        )
        # inf (unsolvable) or NaN → no credit; else reward shrinking error.
        terms.append(0.0 if (err != err or err == float("inf")) else min(1.0, t.threshold_m / max(err, eps)))

    return sum(terms)


def _site_quality_score(result: EvaluationResult, settings: Settings) -> float:
    """Higher is better. Strictly increasing as the layout moves any failing
    point closer to passing, so greedy can always find a positive-gain step
    until either every point passes or no candidate helps any failing point.

    Tier-1 (1e9):   site passes — dominates everything.
    Tier-2 (1e3/pt): per fully-passing grid point — pulls points all the way
                     over the line rather than leaving many half-covered.
    Tier-3 (1e2·Σ):  per-point pass margin (see `_point_pass_margin`) — the
                     smooth gradient that tracks the *actual* deficit (LOS,
                     GDOP, spread, accuracy), scaled well above the cost term
                     so genuine progress is never out-weighed by install cost.
    Penalty (0.01):  per cost unit — pure tie-breaker.
    """
    n = result.n_grid_points
    if n == 0:
        return 0.0
    targets = list(settings.accuracy_targets)
    pass_bonus = 1e9 if result.passes_site else 0.0
    margin = sum(_point_pass_margin(p, settings, targets) for p in result.per_point)
    return (
        pass_bonus
        + 1000.0 * float(result.n_passing_overall)
        + 100.0 * margin
        - 0.01 * result.total_cost
    )


# ---------------------------------------------------------------- core


def greedy_construct(
    table: PhysicsTable,
    site: SiteModel,
    cost_model: CostModel | None = None,
    max_anchors: int | None = None,
    min_separation_m: float = 0.0,
    progress_cb: Callable[[int], None] | None = None,
) -> GreedyResult:
    """Greedy anchor-set construction.

    Parameters
    ----------
    table
        Precomputed PhysicsTable (Phase 3 output).
    site
        Provides settings, constraints, and the default cost_model.
    cost_model
        Optional CostModel override. Defaults to `site.cost_model`.
    max_anchors
        Hard safety cap on selected anchors. None = no cap (only termination
        is site-pass or no-improvement). Recommended 200 for huge sites.
    min_separation_m
        Minimum 3-D distance between any two selected anchors. Candidates
        within this radius of an already-selected anchor are skipped, which
        prevents greedy from stacking near-coincident anchors and spreads the
        layout out. 0.0 (default) disables the guard. Keep well below the
        natural anchor spacing for the site so it can't starve the solver.
    progress_cb
        If given, called with the running count of selected anchors after each
        iteration (and once up front). Used to drive a live progress bar. Must
        be cheap and must not raise.
    """
    all_ids = [c.id for c in table.candidates]
    all_ids_set = set(all_ids)
    # Defensive: drop forced IDs that aren't in the candidate pool. The
    # preflight surfaces this as a blocker; if the caller passed
    # halt_on_blockers=False we still don't want to crash here.
    forced = [
        f for f in site.constraints.forced_candidate_ids if f in all_ids_set
    ]
    selected: list[str] = list(forced)

    # Candidate positions for the min-separation guard.
    pos = {c.id: (c.x, c.y, c.z) for c in table.candidates}
    sep_sq = min_separation_m * min_separation_m

    def _too_close(cid: str, chosen: list[str]) -> bool:
        if min_separation_m <= 0.0:
            return False
        x, y, z = pos[cid]
        for sid in chosen:
            sx, sy, sz = pos[sid]
            if (x - sx) ** 2 + (y - sy) ** 2 + (z - sz) ** 2 < sep_sq:
                return True
        return False

    if not all_ids:
        empty_result = evaluate_layout(selected, table, site, cost_model)
        return GreedyResult(
            selected_candidate_ids=selected,
            evaluation=empty_result,
            iterations=0,
            termination_reason="empty_candidates",
        )

    available = [cid for cid in all_ids if cid not in selected]
    current = evaluate_layout(selected, table, site, cost_model)
    current_score = _site_quality_score(current, site.settings)

    if current.passes_site:
        return GreedyResult(
            selected_candidate_ids=selected,
            evaluation=current,
            iterations=0,
            termination_reason="site_pass",
        )

    if progress_cb is not None:
        progress_cb(len(selected))

    iterations = 0
    while available:
        if max_anchors is not None and len(selected) >= max_anchors:
            return GreedyResult(
                selected_candidate_ids=selected,
                evaluation=current,
                iterations=iterations,
                termination_reason="max_anchors",
            )

        best_id: str | None = None
        best_score = current_score
        best_eval: EvaluationResult | None = None

        for cid in available:
            if _too_close(cid, selected):
                continue
            trial = evaluate_layout(selected + [cid], table, site, cost_model)
            trial_score = _site_quality_score(trial, site.settings)
            # Strict improvement; ties resolve by leaving best_id unchanged
            # (i.e., declaration order wins on ties → deterministic).
            if trial_score > best_score:
                best_score = trial_score
                best_id = cid
                best_eval = trial

        if best_id is None:
            # No candidate gives strict improvement
            return GreedyResult(
                selected_candidate_ids=selected,
                evaluation=current,
                iterations=iterations,
                termination_reason="no_improvement",
            )

        iterations += 1
        selected.append(best_id)
        available.remove(best_id)
        current = best_eval  # type: ignore[assignment]
        current_score = best_score

        if progress_cb is not None:
            progress_cb(len(selected))

        if current.passes_site:
            return GreedyResult(
                selected_candidate_ids=selected,
                evaluation=current,
                iterations=iterations,
                termination_reason="site_pass",
            )

    return GreedyResult(
        selected_candidate_ids=selected,
        evaluation=current,
        iterations=iterations,
        termination_reason="no_improvement",
    )
