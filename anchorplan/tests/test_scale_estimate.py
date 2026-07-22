"""Dimension-text parsing + auto-scale estimation."""
from __future__ import annotations

import math

import pytest

from anchorplan.cv.scale_estimate import estimate_scale, parse_dimension_text
from anchorplan.cv.vision_detect import VisionDimension
from anchorplan.schema import Point2D


def _dim(text: str, x1: float, y1: float, x2: float, y2: float) -> VisionDimension:
    return VisionDimension(
        text=text, p1=Point2D(x=x1, y=y1), p2=Point2D(x=x2, y=y2)
    )


# ---------------------------------------------------------------- parsing


@pytest.mark.parametrize(
    ("text", "meters"),
    [
        ("48'-0\"", 48 / 3.280839895),
        ("48'", 48 / 3.280839895),
        ("12'6\"", 12 / 3.280839895 + 6 / 39.37007874),
        ("6'-3 1/2\"", 6 / 3.280839895 + 3.5 / 39.37007874),
        ("36\"", 36 / 39.37007874),
        ("36.5 m", 36.5),
        ("36,5 m", 36.5),
        ("12 m", 12.0),
        ("450 cm", 4.5),
        ("12500 mm", 12.5),
        ("12 500", 12.5),  # bare metric mm with thousands space
        ("12,500", 12.5),  # …or comma — both are mm-drawing thousands marks
        ("1000", 1.0),  # bare integer >= 1000 → mm
        ("30 ft", 30 / 3.280839895),
        ("36.5", 36.5),  # bare decimal < 100 → meters
        ("48′-0″", 48 / 3.280839895),  # unicode primes
    ],
)
def test_parse_known_formats(text: str, meters: float) -> None:
    got = parse_dimension_text(text)
    assert got is not None
    assert math.isclose(got, meters, rel_tol=1e-6)


@pytest.mark.parametrize(
    "text",
    [
        "48",  # bare small integer: feet or meters? refuse to guess
        "950",  # bare integer < 1000: too ambiguous for mm
        "",
        "OFFICE",
        "A-101",
    ],
)
def test_parse_refuses_ambiguous(text: str) -> None:
    assert parse_dimension_text(text) is None


# ---------------------------------------------------------------- estimation


def test_estimate_median_of_consistent_dims() -> None:
    # Three dimensions all implying 0.05 m/px.
    dims = [
        _dim("10 m", 0, 0, 200, 0),
        _dim("20 m", 0, 0, 0, 400),
        _dim("5 m", 100, 100, 200, 100),
    ]
    est = estimate_scale(dims)
    assert est is not None
    assert math.isclose(est.real_per_px, 0.05, rel_tol=1e-9)
    assert est.n_used == 3
    assert est.n_rejected == 0
    assert est.is_confident


def test_estimate_rejects_outlier() -> None:
    dims = [
        _dim("10 m", 0, 0, 200, 0),  # 0.05
        _dim("20 m", 0, 0, 0, 400),  # 0.05
        _dim("90 m", 0, 0, 300, 0),  # 0.30 — misread digit
    ]
    est = estimate_scale(dims)
    assert est is not None
    assert math.isclose(est.real_per_px, 0.05, rel_tol=1e-9)
    assert est.n_rejected == 1
    rejected = [c for c in est.candidates if not c.used]
    assert len(rejected) == 1 and rejected[0].text == "90 m"


def test_estimate_skips_unparseable_and_short_spans() -> None:
    dims = [
        _dim("OFFICE", 0, 0, 200, 0),  # unparseable text
        _dim("10 m", 0, 0, 5, 0),  # span too short to trust
    ]
    assert estimate_scale(dims) is None
    assert estimate_scale([]) is None


def test_single_dimension_not_confident() -> None:
    est = estimate_scale([_dim("10 m", 0, 0, 200, 0)])
    assert est is not None
    assert est.n_used == 1
    assert not est.is_confident
