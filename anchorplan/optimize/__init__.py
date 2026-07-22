"""Candidate generation, grid sampling, physics-table precompute,
`evaluate_layout()` scoring, and the greedy + local-search optimizer."""

from anchorplan.optimize.candidates import (
    Candidate,
    CandidateSource,
    filter_iterable_by_ids,
    generate_candidates,
)
from anchorplan.optimize.evaluation import (
    EvaluationResult,
    PerPointResult,
    TargetResult,
    evaluate_layout,
)
from anchorplan.optimize.greedy import GreedyResult, greedy_construct
from anchorplan.optimize.grid import GridPoint, sample_grid_points
from anchorplan.optimize.physics_table import PhysicsTable, build_physics_table
from anchorplan.optimize.redundancy import (
    RedundancyResult,
    SubsetFailure,
    patch_for_redundancy,
    verify_n_minus_1,
)
from anchorplan.optimize.refine import RefinementResult, local_search
from anchorplan.optimize.solver import OptimizationResult, optimize

__all__ = [
    "Candidate",
    "CandidateSource",
    "EvaluationResult",
    "GreedyResult",
    "GridPoint",
    "OptimizationResult",
    "PerPointResult",
    "PhysicsTable",
    "RedundancyResult",
    "RefinementResult",
    "SubsetFailure",
    "TargetResult",
    "build_physics_table",
    "evaluate_layout",
    "filter_iterable_by_ids",
    "generate_candidates",
    "greedy_construct",
    "local_search",
    "optimize",
    "patch_for_redundancy",
    "sample_grid_points",
    "verify_n_minus_1",
]
