"""Top-level optimize() orchestrator.

End-to-end: SiteModel → Candidates → GridPoints → PhysicsTable → greedy
→ local-search → OptimizationResult. Phase 6 (Monte Carlo) and Phase 7
(redundancy verify+patch) will plug into the same orchestrator without
the call signature changing.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from anchorplan.feasibility import FeasibilityReport, run_preflight
from anchorplan.optimize.candidates import Candidate, generate_candidates
from anchorplan.optimize.evaluation import EvaluationResult, evaluate_layout
from anchorplan.optimize.greedy import (
    GreedyResult,
    TerminationReason,
    greedy_construct,
)
from anchorplan.optimize.grid import GridPoint, sample_grid_points
from anchorplan.optimize.physics_table import PhysicsTable, build_physics_table
from anchorplan.optimize.redundancy import RedundancyResult, patch_for_redundancy
from anchorplan.optimize.refine import RefinementResult, local_search
from anchorplan.schema.cost import CostModel
from anchorplan.schema.hardware import HardwareProfile
from anchorplan.schema.material import MaterialLibrary
from anchorplan.schema.site import SiteModel


@dataclass
class OptimizationResult:
    """End-to-end optimizer output."""

    selected_candidates: list[Candidate]
    selected_candidate_ids: list[str]
    evaluation: EvaluationResult | None

    candidates: list[Candidate]
    grid_points: list[GridPoint]
    table: PhysicsTable | None

    feasibility: FeasibilityReport
    greedy: GreedyResult | None
    refinement: RefinementResult | None
    redundancy: RedundancyResult | None

    elapsed_s: float = 0.0
    physics_table_build_s: float = 0.0
    greedy_s: float = 0.0
    refinement_s: float = 0.0
    redundancy_s: float = 0.0

    termination_reason: TerminationReason = "site_pass"
    notes: list[str] = field(default_factory=list)
    halted_by_preflight: bool = False

    @property
    def redundancy_verified(self) -> bool:
        return self.redundancy is not None and self.redundancy.verified


def optimize(
    site: SiteModel,
    hardware: HardwareProfile,
    materials: MaterialLibrary,
    cost_model: CostModel | None = None,
    max_anchors: int | None = None,
    refine: bool = True,
    halt_on_blockers: bool = True,
    min_separation_m: float = 0.0,
    progress_cb: Callable[[float, str], None] | None = None,
) -> OptimizationResult:
    """Run the full v1 optimizer.

    Parameters
    ----------
    site, hardware, materials
        The usual triple. `cost_model` defaults to `site.cost_model`.
    max_anchors
        Hard safety cap. None disables the cap (greedy still terminates on
        site pass or no-improvement).
    refine
        If False, skips local-search refinement and returns the greedy
        result directly. Useful for benchmarking and tests.
    halt_on_blockers
        When True (default), if pre-flight reports any blocker the
        optimizer returns early with no selection and the feasibility
        report. Set False to attempt optimization anyway (useful in
        scripts or tests where you want to see the partial outcome).
    min_separation_m
        Minimum spacing between selected anchors, forwarded to greedy. 0.0
        (default) disables the guard. Use a few meters on large sites to stop
        anchors stacking near-coincident and spread them toward the edges.
    progress_cb
        If given, called with (overall_fraction in [0, 1], message) as the run
        moves through its stages — physics-table build and greedy report
        real sub-progress, not a timer. Used to drive a live progress bar.
        Must be cheap and must not raise.
    """
    notes: list[str] = []
    t_total = time.perf_counter()

    def _emit(frac: float, msg: str) -> None:
        if progress_cb is not None:
            progress_cb(min(max(frac, 0.0), 1.0), msg)

    # Split the [0,1] bar between the two heavy stages in proportion to their
    # expected cost: the table build is ~73 µs/cell and greedy re-scans the
    # whole grid per anchor at ~18 µs/cell, so greedy dominates as max_anchors
    # grows. Generation/preflight gets a small head, refine/redundancy a tail.
    _ma = max_anchors if max_anchors is not None else 50
    _table_w = 73.0 / (73.0 + _ma * 18.0)
    T0, T1 = 0.02, 0.02 + _table_w * 0.94  # physics-table build span
    G0, G1 = T1, 0.96                       # greedy span

    _emit(0.0, "Generating candidates and grid…")
    candidates = generate_candidates(site, hardware)
    grid_points = sample_grid_points(site)

    _emit(0.01, "Running pre-flight checks…")
    feasibility = run_preflight(
        site, hardware, materials, candidates=candidates, grid_points=grid_points
    )

    if halt_on_blockers and feasibility.has_blockers:
        notes.append(
            f"halted by pre-flight: {len(feasibility.blockers)} blocker(s)"
        )
        return OptimizationResult(
            selected_candidates=[],
            selected_candidate_ids=[],
            evaluation=None,
            candidates=candidates,
            grid_points=grid_points,
            table=None,
            feasibility=feasibility,
            greedy=None,
            refinement=None,
            redundancy=None,
            elapsed_s=time.perf_counter() - t_total,
            notes=notes,
            halted_by_preflight=True,
        )

    if not grid_points:
        notes.append("no grid points sampled — check tracking_zones / grid_spacing_m")

    _emit(T0, f"Building physics table — {len(candidates)} × {len(grid_points)} links…")
    t = time.perf_counter()
    table = build_physics_table(
        site,
        candidates,
        grid_points,
        hardware,
        materials,
        progress_cb=lambda f: _emit(
            T0 + f * (T1 - T0),
            f"Building physics table — {f * 100:.0f}%",
        ),
    )
    physics_table_build_s = time.perf_counter() - t

    _emit(G0, "Placing anchors (greedy)…")
    t = time.perf_counter()
    greedy_result = greedy_construct(
        table,
        site,
        cost_model,
        max_anchors,
        min_separation_m=min_separation_m,
        progress_cb=lambda n: _emit(
            G0 + min(n / _ma, 1.0) * (G1 - G0),
            f"Placing anchors — {n}"
            + (f" / {max_anchors} max" if max_anchors is not None else ""),
        ),
    )
    greedy_s = time.perf_counter() - t

    refinement_result: RefinementResult | None = None
    refinement_s = 0.0
    if refine and greedy_result.evaluation.passes_site:
        _emit(0.97, "Refining (local search)…")
        t = time.perf_counter()
        refinement_result = local_search(
            greedy_result.selected_candidate_ids,
            table,
            site,
            cost_model,
        )
        refinement_s = time.perf_counter() - t

    if refinement_result is not None:
        selected_ids = refinement_result.selected_candidate_ids
        evaluation = refinement_result.evaluation
    else:
        selected_ids = greedy_result.selected_candidate_ids
        evaluation = greedy_result.evaluation

    # n-1 redundancy pass (verify, then patch if needed). Only runs when the
    # site is already passing — patching a failing layout for redundancy
    # would be incoherent.
    redundancy_result: RedundancyResult | None = None
    redundancy_s = 0.0
    if site.settings.redundancy_mode == "n_minus_1" and evaluation.passes_site:
        _emit(0.98, "Verifying n−1 redundancy…")
        t = time.perf_counter()
        redundancy_result = patch_for_redundancy(selected_ids, table, site, cost_model)
        redundancy_s = time.perf_counter() - t
        # Adopt the patched layout regardless of whether verification succeeded:
        # even an unverified result is at least as good as the input.
        selected_ids = redundancy_result.selected_candidate_ids
        evaluation = redundancy_result.evaluation
        if not redundancy_result.verified:
            notes.append(
                f"n-1 redundancy not achieved within patch budget "
                f"({len(redundancy_result.patches_added)} patches added, "
                f"{len(verify_remaining(selected_ids, table, site, cost_model))} subsets still failing)"
            )

    selected_candidates = [
        table.candidates[table.candidate_row(cid)] for cid in selected_ids
    ]

    _emit(1.0, f"Done — {len(selected_ids)} anchors")

    return OptimizationResult(
        selected_candidates=selected_candidates,
        selected_candidate_ids=selected_ids,
        evaluation=evaluation,
        candidates=candidates,
        grid_points=grid_points,
        table=table,
        feasibility=feasibility,
        greedy=greedy_result,
        refinement=refinement_result,
        redundancy=redundancy_result,
        elapsed_s=time.perf_counter() - t_total,
        physics_table_build_s=physics_table_build_s,
        greedy_s=greedy_s,
        refinement_s=refinement_s,
        redundancy_s=redundancy_s,
        termination_reason=greedy_result.termination_reason,
        notes=notes,
    )


def verify_remaining(
    selected_ids: list[str],
    table: PhysicsTable,
    site: SiteModel,
    cost_model: CostModel | None,
) -> list:
    """Helper: re-runs verify so the orchestrator can report exact count
    when patching exits unverified."""
    from anchorplan.optimize.redundancy import verify_n_minus_1
    return verify_n_minus_1(selected_ids, table, site, cost_model)
