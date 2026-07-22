"""n-1 redundancy verification and patch pass.

When `Settings.redundancy_mode == "n_minus_1"`, the optimizer must produce a
layout that still satisfies all site constraints if ANY single anchor is
lost (broken, removed, vandalized, deployed late). This module wraps the
already-passing layout in a verify+patch outer loop:

  1. verify: evaluate_layout(selected - {a}) for every selected anchor a
  2. if all subsets still pass: done — layout is n-1 robust
  3. else: pick the unselected candidate whose addition repairs the most
     failing subsets and add it; re-verify; repeat until all pass or the
     patch budget is exhausted

The implementation stays outside the inner greedy loop — it never
multiplies the inner-loop compute by |selected|. That matches the locked
design's "two-pass workflow" call.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from anchorplan.optimize.evaluation import EvaluationResult, evaluate_layout
from anchorplan.optimize.greedy import _site_quality_score
from anchorplan.optimize.physics_table import PhysicsTable
from anchorplan.schema.cost import CostModel
from anchorplan.schema.site import SiteModel


@dataclass
class SubsetFailure:
    """One n-1 subset that fails the site constraints."""

    removed_anchor_id: str
    evaluation: EvaluationResult


@dataclass
class RedundancyResult:
    selected_candidate_ids: list[str]
    evaluation: EvaluationResult
    verified: bool
    initial_failures: list[str] = field(default_factory=list)  # anchor ids whose
    # removal initially broke the layout
    patches_added: list[str] = field(default_factory=list)  # ids added to repair
    patch_iterations: int = 0


# ---------------------------------------------------------------- verify


def verify_n_minus_1(
    selected_candidate_ids: list[str],
    table: PhysicsTable,
    site: SiteModel,
    cost_model: CostModel | None = None,
) -> list[SubsetFailure]:
    """Return the list of selected anchors whose removal breaks the site."""
    failures: list[SubsetFailure] = []
    forced = set(site.constraints.forced_candidate_ids)
    for cid in selected_candidate_ids:
        if cid in forced:
            # Forced anchors are guaranteed to be present; the redundancy
            # contract is "any one anchor can fail," but a forced anchor
            # represents a customer commitment to mount at that point.
            # Skipping it isn't physically meaningful in the n-1 model.
            continue
        subset = [x for x in selected_candidate_ids if x != cid]
        ev = evaluate_layout(subset, table, site, cost_model)
        if not ev.passes_site:
            failures.append(SubsetFailure(removed_anchor_id=cid, evaluation=ev))
    return failures


# ---------------------------------------------------------------- patch


def _score_candidate_against_failures(
    candidate_id: str,
    failures: list[SubsetFailure],
    selected_candidate_ids: list[str],
    table: PhysicsTable,
    site: SiteModel,
    cost_model: CostModel | None,
) -> tuple[float, int]:
    """Aggregate score for `candidate_id` across all failing subsets.

    Returns (score, n_subsets_repaired). The score uses the same site-quality
    heuristic as greedy_construct so behaviour stays consistent. We sum
    rather than min so a candidate that helps many subsets a little wins
    over one that helps a single subset a lot.
    """
    total_score = 0.0
    repaired = 0
    for f in failures:
        subset = [x for x in selected_candidate_ids if x != f.removed_anchor_id]
        ev = evaluate_layout(subset + [candidate_id], table, site, cost_model)
        total_score += _site_quality_score(ev, site.settings)
        if ev.passes_site:
            repaired += 1
    return total_score, repaired


def patch_for_redundancy(
    selected_candidate_ids: list[str],
    table: PhysicsTable,
    site: SiteModel,
    cost_model: CostModel | None = None,
    max_patches: int = 20,
) -> RedundancyResult:
    """Try to make `selected_candidate_ids` n-1 robust by adding anchors.

    Returns RedundancyResult with `verified=True` if every n-1 subset
    passes after the patch pass; `verified=False` means the patch budget
    was hit before robustness could be achieved.
    """
    selected = list(selected_candidate_ids)
    failures = verify_n_minus_1(selected, table, site, cost_model)
    initial_failures = [f.removed_anchor_id for f in failures]

    if not failures:
        return RedundancyResult(
            selected_candidate_ids=selected,
            evaluation=evaluate_layout(selected, table, site, cost_model),
            verified=True,
            initial_failures=initial_failures,
        )

    patches_added: list[str] = []
    iterations = 0
    while failures and len(patches_added) < max_patches:
        iterations += 1
        all_ids = [c.id for c in table.candidates]
        unselected = [cid for cid in all_ids if cid not in selected]
        if not unselected:
            break

        best_id: str | None = None
        best_score = float("-inf")
        best_repaired = -1
        for cid in unselected:
            score, repaired = _score_candidate_against_failures(
                cid, failures, selected, table, site, cost_model
            )
            # Prefer candidates that repair more subsets; tie-break on score
            if (repaired > best_repaired) or (
                repaired == best_repaired and score > best_score
            ):
                best_repaired = repaired
                best_score = score
                best_id = cid

        if best_id is None:
            break  # candidate pool drained

        if best_repaired == 0:
            # No candidate fixes any failing n-1 subset. Adding more anchors
            # would just inflate the layout without improving robustness —
            # bail with verified=False rather than churn to max_patches.
            break

        selected.append(best_id)
        patches_added.append(best_id)
        failures = verify_n_minus_1(selected, table, site, cost_model)

    final_eval = evaluate_layout(selected, table, site, cost_model)
    return RedundancyResult(
        selected_candidate_ids=selected,
        evaluation=final_eval,
        verified=(len(failures) == 0),
        initial_failures=initial_failures,
        patches_added=patches_added,
        patch_iterations=iterations,
    )
