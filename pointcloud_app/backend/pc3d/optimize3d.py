"""3D optimizer — the blueprint meta-strategy, unchanged, on a 3D table.

This mirrors ``anchorplan.optimize.solver.optimize`` step for step:

    build physics table → greedy construct → (local-search if passing) →
    (n-1 redundancy patch if passing & enabled)

The only substitutions are the inputs: a voxel-LOS ``PhysicsTable`` instead of a
wall-LOS one, 3D surface candidates instead of wall candidates, and a 3D-volume
grid instead of a 2D tag-plane grid. The greedy / refine / redundancy functions
and ``evaluate_layout`` are imported and called verbatim — nothing is
reimplemented.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from anchorplan.optimize.candidates import Candidate
from anchorplan.optimize.evaluation import EvaluationResult, evaluate_layout
from anchorplan.optimize.greedy import greedy_construct
from anchorplan.optimize.grid import GridPoint
from anchorplan.optimize.physics_table import PhysicsTable
from anchorplan.optimize.redundancy import patch_for_redundancy
from anchorplan.optimize.refine import local_search
from anchorplan.schema.hardware import HardwareProfile
from anchorplan.schema.site import SiteModel

from .physics3d import build_physics_table_3d
from .volume import sample_volume
from .voxel import VoxelGrid


@dataclass
class Optimize3DResult:
    selected_candidates: list[Candidate]
    selected_candidate_ids: list[str]
    evaluation: EvaluationResult
    table: PhysicsTable
    candidates: list[Candidate]
    grid_points: list[GridPoint]
    termination_reason: str
    redundancy_verified: bool | None
    elapsed_s: float
    table_build_s: float
    greedy_s: float
    refine_s: float
    redundancy_s: float


def optimize_3d(
    vg: VoxelGrid,
    candidates: list[Candidate],
    grid_points: list[GridPoint],
    site: SiteModel,
    hardware: HardwareProfile,
    *,
    max_anchors: int | None = 50,
    refine: bool = True,
    min_separation_m: float = 2.0,
    atten_db_per_m: float | None = None,
    hard_block_m: float | None = None,
    rf: dict | None = None,
    progress_cb: Callable[[float, str], None] | None = None,
) -> Optimize3DResult:
    """Run the full 3D placement. See module docstring.

    ``rf`` is a dict of extra ``build_physics_table_3d`` kwargs (antenna model,
    material-derived attenuation + NLOS bias). Explicit ``atten_db_per_m`` /
    ``hard_block_m`` override whatever ``rf`` carries.
    """
    t_total = time.perf_counter()

    def _emit(frac: float, msg: str) -> None:
        if progress_cb is not None:
            progress_cb(min(max(frac, 0.0), 1.0), msg)

    table_kwargs: dict = dict(rf or {})
    if atten_db_per_m is not None:
        table_kwargs["atten_db_per_m"] = atten_db_per_m
    if hard_block_m is not None:
        table_kwargs["hard_block_m"] = hard_block_m

    _emit(0.0, f"Building 3D physics table — {len(candidates)} × {len(grid_points)} links…")
    t = time.perf_counter()
    table = build_physics_table_3d(
        vg,
        candidates,
        grid_points,
        hardware,
        progress_cb=lambda fr: _emit(0.02 + fr * 0.58, f"Tracing line-of-sight — {fr * 100:.0f}%"),
        **table_kwargs,
    )
    table_build_s = time.perf_counter() - t

    _emit(0.62, "Placing anchors (greedy)…")
    t = time.perf_counter()
    _ma = max_anchors if max_anchors is not None else 50
    greedy = greedy_construct(
        table,
        site,
        None,
        max_anchors,
        min_separation_m=min_separation_m,
        progress_cb=lambda n: _emit(0.62 + min(n / _ma, 1.0) * 0.3, f"Placing anchors — {n}"),
    )
    greedy_s = time.perf_counter() - t
    selected = greedy.selected_candidate_ids
    evaluation = greedy.evaluation

    refine_s = 0.0
    if refine and evaluation.passes_site:
        _emit(0.93, "Refining (local search)…")
        t = time.perf_counter()
        ref = local_search(selected, table, site)
        refine_s = time.perf_counter() - t
        selected = ref.selected_candidate_ids
        evaluation = ref.evaluation

    redundancy_verified: bool | None = None
    redundancy_s = 0.0
    if site.settings.redundancy_mode == "n_minus_1" and evaluation.passes_site:
        _emit(0.97, "Verifying n−1 redundancy…")
        t = time.perf_counter()
        red = patch_for_redundancy(selected, table, site)
        redundancy_s = time.perf_counter() - t
        selected = red.selected_candidate_ids
        evaluation = red.evaluation
        redundancy_verified = red.verified

    selected_candidates = [table.candidates[table.candidate_row(cid)] for cid in selected]
    _emit(1.0, f"Done — {len(selected)} anchors")

    return Optimize3DResult(
        selected_candidates=selected_candidates,
        selected_candidate_ids=selected,
        evaluation=evaluation,
        table=table,
        candidates=candidates,
        grid_points=grid_points,
        termination_reason=greedy.termination_reason,
        redundancy_verified=redundancy_verified,
        elapsed_s=time.perf_counter() - t_total,
        table_build_s=table_build_s,
        greedy_s=greedy_s,
        refine_s=refine_s,
        redundancy_s=redundancy_s,
    )


# ---------------------------------------------------------------------------
# Adaptive coarse→fine solver
# ---------------------------------------------------------------------------
#
# The cost of a run is dominated by greedy construction, which is roughly
# O(iterations × candidates × grid_points): every trial anchor is scored against
# every grid point. So a fine grid is expensive twice over — more points per
# evaluation *and* more anchors to place. The trick is that the anchor set that
# covers a coarse grid is most of the anchor set that covers the fine one. So we
# solve coarse first (cheap), then *warm-start* each finer level with the anchors
# already chosen — greedy only places the few extra anchors the finer grid
# reveals as gaps. Most of the placement work happens where points are few; the
# fine grid mostly just validates and patches. This is the fastest route to a
# 100%-coverage layout that is *verified at fine resolution*.
#
# Warm-start uses the same seam greedy already exposes: it seeds its selection
# from ``site.constraints.forced_candidate_ids``. We carry the previous level's
# anchors forward through that field. The cap (``max_anchors``) is cumulative —
# if a coarse level already exhausts it, finer levels add nothing and we report
# the best the budget allows.


@dataclass
class LevelTrace:
    """One refinement level's outcome, for reporting how the run converged."""

    xy_spacing_m: float
    z_spacing_m: float
    grid_points: int
    anchors: int
    overall_pass_pct: float
    outage_pct: float
    passes_site: bool
    termination_reason: str
    table_build_s: float
    greedy_s: float
    elapsed_s: float


@dataclass
class Adaptive3DResult:
    selected_candidates: list[Candidate]
    selected_candidate_ids: list[str]
    evaluation: EvaluationResult  # measured on the finest grid
    table: PhysicsTable  # finest grid
    candidates: list[Candidate]
    grid_points: list[GridPoint]  # finest grid
    levels: list[LevelTrace]
    coverage_target_pct: float
    reached_target: bool
    coverage_mode: str
    termination_reason: str
    redundancy_verified: bool | None
    refine_s: float
    redundancy_s: float
    elapsed_s: float


def _grid_schedule(
    coarse_xy: float,
    coarse_z: float,
    fine_xy: float,
    fine_z: float,
    shrink: float,
    max_levels: int,
) -> list[tuple[float, float]]:
    """Build a list of (xy_spacing, z_spacing) from coarse down to exactly fine.

    Each step multiplies the spacing by ``shrink`` (<1). The last level is always
    the requested fine spacing, and the z spacing tracks xy by the coarse ratio
    (so vertical resolution refines in step), floored at ``fine_z``.
    """
    fine_xy = max(float(fine_xy), 0.1)
    fine_z = max(float(fine_z), 0.1)
    coarse_xy = max(float(coarse_xy), fine_xy)
    coarse_z = max(float(coarse_z), fine_z)
    shrink = min(max(float(shrink), 0.3), 0.95)
    ratio = coarse_z / coarse_xy

    xs: list[float] = []
    v = coarse_xy
    while v > fine_xy * 1.01 and len(xs) < max(1, max_levels) - 1:
        xs.append(v)
        v *= shrink
    xs.append(fine_xy)

    out: list[tuple[float, float]] = []
    for xy in xs:
        z = max(fine_z, round(xy * ratio, 3))
        lv = (round(xy, 3), z)
        if not out or out[-1][0] != lv[0]:
            out.append(lv)
    return out


def _site_for_level(site: SiteModel, forced_ids: list[str], coverage_mode: str) -> SiteModel:
    """A copy of the site with the warm-start anchors forced and the chosen
    coverage definition applied. Forcing makes greedy keep those anchors and only
    add to them; clearing the list (``forced_ids=[]``) lets local-search prune."""
    s = site.model_copy(deep=True)
    s.settings.coverage_mode = coverage_mode  # type: ignore[assignment]
    s.constraints.forced_candidate_ids = list(forced_ids)
    return s


def optimize_3d_adaptive(
    vg: VoxelGrid,
    candidates: list[Candidate],
    site: SiteModel,
    hardware: HardwareProfile,
    *,
    coarse_xy_m: float = 4.0,
    coarse_z_m: float = 2.0,
    fine_xy_m: float = 1.5,
    fine_z_m: float = 1.0,
    shrink: float = 0.66,
    max_levels: int = 4,
    coverage_target_pct: float = 100.0,
    coverage_mode: str = "full_pass",
    tag_height_m: float = 1.2,
    coverage_volume: bool = False,
    max_anchors: int | None = 150,
    refine: bool = True,
    min_separation_m: float = 2.0,
    atten_db_per_m: float | None = None,
    hard_block_m: float | None = None,
    rf: dict | None = None,
    progress_cb: Callable[[float, str], None] | None = None,
) -> Adaptive3DResult:
    """Coarse→fine adaptive placement (see module note above).

    Runs greedy on a sequence of grids from ``coarse_xy_m`` down to ``fine_xy_m``,
    warm-starting each level with the previous level's anchors, driving toward
    ``coverage_target_pct`` under ``coverage_mode`` ("full_pass" = every point
    meets the full spec; "no_outage" = every point locatable). The returned
    evaluation / table / grid_points are the finest level — the layout is always
    verified at fine resolution. ``levels`` records how it converged.
    """
    t_total = time.perf_counter()

    def _emit(frac: float, msg: str) -> None:
        if progress_cb is not None:
            progress_cb(min(max(frac, 0.0), 1.0), msg)

    table_kwargs: dict = dict(rf or {})
    if atten_db_per_m is not None:
        table_kwargs["atten_db_per_m"] = atten_db_per_m
    if hard_block_m is not None:
        table_kwargs["hard_block_m"] = hard_block_m

    schedule = _grid_schedule(coarse_xy_m, coarse_z_m, fine_xy_m, fine_z_m, shrink, max_levels)
    n_levels = len(schedule)

    selected: list[str] = list(site.constraints.forced_candidate_ids)
    levels: list[LevelTrace] = []
    table: PhysicsTable | None = None
    grid_points: list[GridPoint] = []
    evaluation: EvaluationResult | None = None
    termination = "empty_candidates"
    _ma = max_anchors if max_anchors is not None else 150

    for idx, (xy, z) in enumerate(schedule):
        lvl_t = time.perf_counter()
        base = idx / n_levels
        span = 1.0 / n_levels
        _emit(base, f"Level {idx + 1}/{n_levels}: sampling volume at {xy:.2f} m…")

        grid_points = sample_volume(
            vg,
            xy_spacing_m=xy,
            z_spacing_m=z,
            tag_height_m=tag_height_m,
            coverage_volume=coverage_volume,
        )
        if not grid_points:
            continue

        t = time.perf_counter()
        table = build_physics_table_3d(
            vg,
            candidates,
            grid_points,
            hardware,
            progress_cb=lambda fr, b=base, s=span, i=idx: _emit(
                b + fr * s * 0.4, f"Level {i + 1}/{n_levels}: tracing line-of-sight — {fr * 100:.0f}%"
            ),
            **table_kwargs,
        )
        table_build_s = time.perf_counter() - t

        level_site = _site_for_level(site, selected, coverage_mode)
        t = time.perf_counter()
        greedy = greedy_construct(
            table,
            level_site,
            None,
            max_anchors,
            min_separation_m=min_separation_m,
            progress_cb=lambda n, b=base, s=span, i=idx: _emit(
                b + s * 0.4 + min(n / _ma, 1.0) * s * 0.6,
                f"Level {i + 1}/{n_levels}: placing anchors — {n}",
            ),
        )
        greedy_s = time.perf_counter() - t
        selected = greedy.selected_candidate_ids
        evaluation = greedy.evaluation
        termination = greedy.termination_reason

        levels.append(
            LevelTrace(
                xy_spacing_m=xy,
                z_spacing_m=z,
                grid_points=len(grid_points),
                anchors=len(selected),
                overall_pass_pct=round(evaluation.overall_pass_pct, 1),
                outage_pct=round(evaluation.outage_pct, 1),
                passes_site=evaluation.passes_site,
                termination_reason=greedy.termination_reason,
                table_build_s=round(table_build_s, 2),
                greedy_s=round(greedy_s, 2),
                elapsed_s=round(time.perf_counter() - lvl_t, 2),
            )
        )

    # Final polish on the finest grid. Forced is cleared so local-search can drop
    # any warm-start anchor the finer grid made redundant (it only removes while
    # the site still passes). No-op unless the finest level actually reached pass.
    refine_s = 0.0
    if refine and evaluation is not None and table is not None and evaluation.passes_site:
        polish_site = _site_for_level(site, [], coverage_mode)
        _emit(0.97, "Refining (local search)…")
        t = time.perf_counter()
        ref = local_search(selected, table, polish_site)
        refine_s = time.perf_counter() - t
        selected = ref.selected_candidate_ids
        evaluation = ref.evaluation

    redundancy_verified: bool | None = None
    redundancy_s = 0.0
    if (
        site.settings.redundancy_mode == "n_minus_1"
        and evaluation is not None
        and table is not None
        and evaluation.passes_site
    ):
        polish_site = _site_for_level(site, [], coverage_mode)
        _emit(0.99, "Verifying n−1 redundancy…")
        t = time.perf_counter()
        red = patch_for_redundancy(selected, table, polish_site)
        redundancy_s = time.perf_counter() - t
        selected = red.selected_candidate_ids
        evaluation = red.evaluation
        redundancy_verified = red.verified

    assert table is not None and evaluation is not None  # schedule always has ≥1 level
    selected_candidates = [table.candidates[table.candidate_row(cid)] for cid in selected]
    reached = evaluation.overall_pass_pct >= coverage_target_pct - 1e-6
    _emit(1.0, f"Done — {len(selected)} anchors, {evaluation.overall_pass_pct:.0f}% covered")

    return Adaptive3DResult(
        selected_candidates=selected_candidates,
        selected_candidate_ids=selected,
        evaluation=evaluation,
        table=table,
        candidates=candidates,
        grid_points=grid_points,
        levels=levels,
        coverage_target_pct=coverage_target_pct,
        reached_target=reached,
        coverage_mode=coverage_mode,
        termination_reason=termination,
        redundancy_verified=redundancy_verified,
        refine_s=refine_s,
        redundancy_s=redundancy_s,
        elapsed_s=time.perf_counter() - t_total,
    )
