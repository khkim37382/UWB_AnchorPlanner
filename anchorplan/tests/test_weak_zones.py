"""Weak-zone clustering tests."""
from __future__ import annotations

from anchorplan.optimize.evaluation import PerPointResult
from anchorplan.validate import cluster_weak_zones


def _failing_point(
    pid: int, x: float, y: float, reasons: list[str] | None = None
) -> PerPointResult:
    return PerPointResult(
        point_id=pid,
        x=x,
        y=y,
        detectable_count=2,
        los_count=1,
        visibility_pass=False,
        crlb_solvable=False,
        gdop=float("inf"),
        gdop_pass=False,
        angular_spread_deg=0.0,
        angular_spread_pass=False,
        in_outage=True,
        errors_at_targets_m=[float("inf"), float("inf")],
        per_target_pass=[False, False],
        overall_pass=False,
        failure_reasons=reasons or ["outage"],
    )


def _passing_point(pid: int, x: float, y: float) -> PerPointResult:
    return PerPointResult(
        point_id=pid,
        x=x,
        y=y,
        detectable_count=5,
        los_count=4,
        visibility_pass=True,
        crlb_solvable=True,
        gdop=1.2,
        gdop_pass=True,
        angular_spread_deg=280.0,
        angular_spread_pass=True,
        in_outage=False,
        errors_at_targets_m=[0.20, 0.40],
        per_target_pass=[True, True],
        overall_pass=True,
    )


def test_no_failing_points_yields_no_zones():
    points = [_passing_point(i, i, 0) for i in range(5)]
    zones = cluster_weak_zones(points, grid_spacing_m=1.0)
    assert zones == []


def test_single_contiguous_block_clusters_into_one_zone():
    # 3×3 grid of failing points at spacing 1.0
    points = [
        _failing_point(pid, x, y)
        for pid, (x, y) in enumerate(
            (x, y) for x in (0, 1, 2) for y in (0, 1, 2)
        )
    ]
    zones = cluster_weak_zones(points, grid_spacing_m=1.0)
    assert len(zones) == 1
    assert zones[0].failing_point_count == 9
    assert zones[0].dominant_fail_reason == "outage"


def test_isolated_failing_points_stay_separate():
    # Two failing points far apart — should be two zones
    points = [
        _failing_point(0, 0, 0),
        _failing_point(1, 100, 100),
    ]
    zones = cluster_weak_zones(points, grid_spacing_m=1.0)
    assert len(zones) == 2
    for z in zones:
        assert z.failing_point_count == 1


def test_dominant_failure_reason_is_mode():
    # 4 outage, 2 gdop — outage wins
    points = [
        _failing_point(0, 0, 0, ["outage"]),
        _failing_point(1, 0, 1, ["outage"]),
        _failing_point(2, 1, 0, ["outage"]),
        _failing_point(3, 1, 1, ["outage"]),
        _failing_point(4, 0, 2, ["gdop"]),
        _failing_point(5, 2, 0, ["gdop"]),
    ]
    zones = cluster_weak_zones(points, grid_spacing_m=1.0)
    assert len(zones) == 1
    assert zones[0].dominant_fail_reason == "outage"


def test_severity_high_for_outage_reasons():
    points = [_failing_point(0, 0, 0, ["outage"])]
    zones = cluster_weak_zones(points, grid_spacing_m=1.0)
    assert zones[0].severity == "high"


def test_severity_uses_mc_worst_when_visibility_failure():
    p = PerPointResult(
        point_id=42,
        x=0,
        y=0,
        detectable_count=4,
        los_count=2,
        visibility_pass=False,
        crlb_solvable=True,
        gdop=2.0,
        gdop_pass=True,
        angular_spread_deg=200.0,
        angular_spread_pass=True,
        in_outage=False,
        errors_at_targets_m=[0.6, 0.7],
        per_target_pass=[False, True],
        overall_pass=False,
        failure_reasons=["visibility"],
    )
    zones = cluster_weak_zones([p], grid_spacing_m=1.0, mc_worst_errors={42: 2.5})
    # visibility reason → severity "high" regardless of MC error
    assert zones[0].severity == "high"


def test_suggested_fix_is_present():
    points = [_failing_point(0, 0, 0, ["gdop"])]
    zones = cluster_weak_zones(points, grid_spacing_m=1.0)
    assert "Spread anchors" in zones[0].suggested_fix
