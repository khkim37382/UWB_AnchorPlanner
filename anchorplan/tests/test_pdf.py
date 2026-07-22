"""PDF report end-to-end test."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from anchorplan.cv.wall_detect import render_synthetic_blueprint
from anchorplan.optimize import optimize
from anchorplan.reports import generate_pdf
from anchorplan.schema import (
    Blueprint,
    ManualCandidate,
    Point2D,
    ReferencePoint,
    Scale,
    ScaleLine,
    SiteModel,
    Tag,
    TrackingZone,
    load_hardware_profile,
    load_material_library,
)
from anchorplan.validate import monte_carlo_validate


@pytest.fixture
def hardware():
    return load_hardware_profile()


@pytest.fixture
def materials():
    return load_material_library()


@pytest.fixture
def site_with_corners() -> SiteModel:
    """4-corner square site that the optimizer can easily satisfy."""
    return SiteModel(
        project_name="PDF Smoke Test",
        units="m",
        blueprint=Blueprint(
            image_filename="b.png",
            scale=Scale(
                real_per_px=0.05,
                scale_line=ScaleLine(
                    x1=0, y1=0, x2=100, y2=0, real_distance=5.0
                ),
            ),
        ),
        tag=Tag(type="worker-worn", height_m=1.2),
        tracking_zones=[
            TrackingZone(
                id="tz",
                polygon=[
                    Point2D(x=0, y=0),
                    Point2D(x=20, y=0),
                    Point2D(x=20, y=20),
                    Point2D(x=0, y=20),
                ],
                mount_height_default_m=3.0,
            )
        ],
        manual_candidates=[
            ManualCandidate(id="c1", x=0, y=0, mount_type="wall", mount_height_m=3.0),
            ManualCandidate(
                id="c2", x=20, y=0, mount_type="wall", mount_height_m=3.0
            ),
            ManualCandidate(
                id="c3", x=20, y=20, mount_type="wall", mount_height_m=3.0
            ),
            ManualCandidate(
                id="c4", x=0, y=20, mount_type="wall", mount_height_m=3.0
            ),
        ],
        reference_point=ReferencePoint(x=0, y=0, label="SW"),
        settings={"grid_spacing_m": 2.0, "wall_candidate_spacing_m": 5.0},
    )


def test_pdf_generates_non_empty_file(
    tmp_path: Path, site_with_corners, hardware, materials
):
    result = optimize(site_with_corners, hardware, materials)
    assert result.evaluation is not None
    assert result.evaluation.num_anchors > 0

    out_path = generate_pdf(
        site_with_corners,
        hardware,
        materials,
        optimization=result,
        mc=None,
        blueprint_bytes=None,
        output_path=tmp_path / "report.pdf",
    )
    assert out_path.exists()
    # PDF should be at least a few KB
    assert out_path.stat().st_size > 5_000
    # Crude PDF sanity: starts with %PDF header
    with out_path.open("rb") as f:
        header = f.read(5)
    assert header == b"%PDF-"


def test_pdf_with_monte_carlo(
    tmp_path: Path, site_with_corners, hardware, materials
):
    """Generating with MC data should succeed and embed the observed worst
    metric (no assertion on the visual; just that it builds)."""
    result = optimize(site_with_corners, hardware, materials)
    mc = monte_carlo_validate(
        result.table,
        result.selected_candidate_ids,
        site_with_corners,
        n_trials=30,
        rng=np.random.default_rng(0),
    )
    out_path = generate_pdf(
        site_with_corners,
        hardware,
        materials,
        optimization=result,
        mc=mc,
        blueprint_bytes=None,
        output_path=tmp_path / "report_mc.pdf",
    )
    assert out_path.stat().st_size > 5_000


def test_pdf_with_blueprint_image(
    tmp_path: Path, site_with_corners, hardware, materials
):
    """A blueprint PNG should embed in the annotated blueprint figure
    without raising."""
    png_bytes = render_synthetic_blueprint(
        [((50, 50), (550, 50)), ((50, 50), (50, 350))],
        width=600,
        height=400,
    )
    result = optimize(site_with_corners, hardware, materials)
    out_path = generate_pdf(
        site_with_corners,
        hardware,
        materials,
        optimization=result,
        mc=None,
        blueprint_bytes=png_bytes,
        output_path=tmp_path / "report_blueprint.pdf",
    )
    assert out_path.stat().st_size > 5_000


def test_pdf_rejects_unoptimized_site(
    tmp_path: Path, site_with_corners, hardware, materials
):
    from anchorplan.optimize.solver import OptimizationResult

    bare = OptimizationResult(
        selected_candidates=[],
        selected_candidate_ids=[],
        evaluation=None,
        candidates=[],
        grid_points=[],
        table=None,
        feasibility=None,  # type: ignore[arg-type]
        greedy=None,
        refinement=None,
        redundancy=None,
    )
    with pytest.raises(ValueError):
        generate_pdf(
            site_with_corners,
            hardware,
            materials,
            optimization=bare,
            mc=None,
            blueprint_bytes=None,
            output_path=tmp_path / "should_not_exist.pdf",
        )
