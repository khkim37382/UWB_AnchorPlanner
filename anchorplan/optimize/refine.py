"""Local-search refinement.

Operates on a layout that already passes the site constraints and tries to
shrink it (fewer / cheaper anchors) without breaking the pass. Two passes:

  remove  : try dropping each non-immutable anchor; accept if site still
            passes (this is the lexicographic-anchor-count optimization)
  swap    : try replacing each non-immutable anchor with each unselected
            candidate; accept if site still passes AND cost decreases

The loop runs until a full pass yields no improvement. Immutable anchors:
forced (must be in the layout), locked (existing field deployments the
user does not want re-optimized).

We do NOT swap when only the cost decreases without keeping the layout
strictly passing — that would risk dropping below site pass. Phase 7
adds n-1 redundancy verification on top, which catches any geometry
fragilities the cost optimization might introduce.
"""
from __future__ import annotations

from dataclasses import dataclass

from anchorplan.optimize.evaluation import EvaluationResult, evaluate_layout
from anchorplan.optimize.physics_table import PhysicsTable
from anchorplan.schema.cost import CostModel
from anchorplan.schema.site import SiteModel


@dataclass
class RefinementResult:
    selected_candidate_ids: list[str]
    evaluation: EvaluationResult
    removes: int
    swaps: int
    iterations: int


def _immutable_ids(site: SiteModel, locked_anchor_ids: list[str] | None) -> set[str]:
    return set(site.constraints.forced_candidate_ids) | set(locked_anchor_ids or [])


def local_search(
    selected_candidate_ids: list[str],
    table: PhysicsTable,
    site: SiteModel,
    cost_model: CostModel | None = None,
    locked_anchor_ids: list[str] | None = None,
) -> RefinementResult:
    """Refine a passing layout to use fewer / cheaper anchors.

    No-op (returns the input) if the layout doesn't pass — refinement only
    runs on passing solutions. To attempt repair of a failing layout, run
    `greedy_construct` first.
    """
    selected = list(selected_candidate_ids)
    immutable = _immutable_ids(site, locked_anchor_ids)
    current = evaluate_layout(selected, table, site, cost_model)

    if not current.passes_site:
        return RefinementResult(
            selected_candidate_ids=selected,
            evaluation=current,
            removes=0,
            swaps=0,
            iterations=0,
        )

    removes = 0
    swaps = 0
    iterations = 0

    while True:
        iterations += 1
        progress = False

        # --- remove pass: drop the most-expensive non-immutable anchor that
        # the site no longer needs to pass. Restart the pass after every
        # successful drop because indices shift.
        i = 0
        while i < len(selected):
            cid = selected[i]
            if cid in immutable:
                i += 1
                continue
            trial = selected[:i] + selected[i + 1 :]
            r = evaluate_layout(trial, table, site, cost_model)
            if r.passes_site:
                selected = trial
                current = r
                removes += 1
                progress = True
                # restart from the beginning so we keep removing while we can
                i = 0
                continue
            i += 1

        # --- swap pass: replace each anchor with a cheaper unselected candidate
        all_ids = [c.id for c in table.candidates]
        unselected = [cid for cid in all_ids if cid not in selected]

        for i, cid in enumerate(list(selected)):
            if cid in immutable:
                continue
            cur_cand = table.candidates[table.candidate_row(cid)]
            cur_cost = (cost_model or site.cost_model).cost_of(
                cur_cand.mount_type, cur_cand.hardware_profile_id, cur_cand.preferred
            )
            for nid in unselected:
                new_cand = table.candidates[table.candidate_row(nid)]
                new_cost = (cost_model or site.cost_model).cost_of(
                    new_cand.mount_type,
                    new_cand.hardware_profile_id,
                    new_cand.preferred,
                )
                if new_cost >= cur_cost:
                    continue  # not cheaper — skip
                trial = list(selected)
                trial[i] = nid
                r = evaluate_layout(trial, table, site, cost_model)
                if r.passes_site and r.total_cost < current.total_cost:
                    selected = trial
                    current = r
                    swaps += 1
                    progress = True
                    # Re-derive unselected — index `i` now refers to a different
                    # candidate; break out so the outer while-loop restarts.
                    break
            if progress:
                break

        if not progress:
            break

    return RefinementResult(
        selected_candidate_ids=selected,
        evaluation=current,
        removes=removes,
        swaps=swaps,
        iterations=iterations,
    )
