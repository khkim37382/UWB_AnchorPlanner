"""Annotate-tab smoke + apply-logic tests via Streamlit's AppTest.

The full app can't mount in AppTest (the custom editor component needs a
browser), so these tests drive the tab's pure helpers directly with a
fake session_state — exactly what `state.py`'s ss-as-argument design is
for.
"""
from __future__ import annotations

from anchorplan.app import state as S
from anchorplan.app.tabs import annotate
from anchorplan.cv.fuse import FusedWall
from anchorplan.cv.scale_estimate import ScaleCandidate, ScaleEstimate
from anchorplan.cv.wall_detect import _angle_of, _length
from anchorplan.schema import Point2D


class _FakeSession(dict):
    """Quacks enough like st.session_state for state.py."""


def _fused(x1, y1, x2, y2, conf=0.9, source="both") -> FusedWall:
    p1, p2 = Point2D(x=x1, y=y1), Point2D(x=x2, y=y2)
    return FusedWall(
        p1=p1, p2=p2, length_px=_length(p1, p2), confidence=conf,
        angle_deg=_angle_of(p1, p2), source=source,
    )


def _detection() -> dict:
    est = ScaleEstimate(
        real_per_px=0.05,
        n_used=2,
        n_rejected=0,
        spread_pct=1.0,
        candidates=[
            ScaleCandidate(
                text="10 m", meters=10.0, px=200.0, real_per_px=0.05,
                p1=Point2D(x=0, y=5), p2=Point2D(x=200, y=5), used=True,
            )
        ],
    )
    return {
        "source": "ai",
        "walls": [
            _fused(0, 0, 400, 0, conf=0.95),
            _fused(0, 0, 0, 300, conf=0.3),  # below default threshold
        ],
        "cv_only": [_fused(50, 250, 350, 250, conf=0.3, source="cv")],
        "obstacles": [
            {
                "polygon": [
                    Point2D(x=100, y=100), Point2D(x=200, y=100),
                    Point2D(x=200, y=180), Point2D(x=100, y=180),
                ],
                "type": "machine",
                "label": "CNC-3",
                "material": "metal",
                "confidence": 0.9,
                "include": True,
            },
            {
                "polygon": [
                    Point2D(x=300, y=100), Point2D(x=340, y=100),
                    Point2D(x=340, y=140), Point2D(x=300, y=140),
                ],
                "type": "column",
                "label": "",
                "material": "concrete",
                "confidence": 0.8,
                "include": False,  # user unchecked it
            },
        ],
        "zone": [
            Point2D(x=5, y=5), Point2D(x=395, y=5), Point2D(x=395, y=295),
            Point2D(x=5, y=295),
        ],
        "scale": est,
        "notes": "",
        "image_hash": "x",
    }


def _run_apply(monkeypatch, det, **kwargs):
    """Run _apply_detection against a fresh fake session; return the site."""
    ss = _FakeSession()
    S.ensure_initialized(ss)
    monkeypatch.setattr(annotate.st, "session_state", ss, raising=False)
    defaults = dict(
        obstacle_rows=det["obstacles"],
        conf_threshold=0.4,
        include_cv_only=False,
        apply_scale=True,
        replace_zone=True,
        display_scale=0.5,
    )
    defaults.update(kwargs)
    added = annotate._apply_detection(det, **defaults)
    return S.get_site(ss), added


def test_apply_filters_walls_by_confidence(monkeypatch) -> None:
    site, _ = _run_apply(monkeypatch, _detection())
    # Only the 0.95-confidence wall passes the 0.4 threshold.
    assert len(site.walls) == 1
    # display_scale 0.5: source 400 px → canvas 200 px.
    assert site.walls[0].p2.x == 200.0


def test_apply_includes_cv_only_when_opted_in(monkeypatch) -> None:
    site, _ = _run_apply(monkeypatch, _detection(), include_cv_only=True)
    assert len(site.walls) == 2


def test_apply_respects_obstacle_include_flags(monkeypatch) -> None:
    site, _ = _run_apply(monkeypatch, _detection())
    assert len(site.obstacles) == 1
    obs = site.obstacles[0]
    assert obs.object_type == "machine"
    assert obs.material_id == "metal"
    assert obs.polygon[0].x == 50.0  # 100 × 0.5


def test_apply_replaces_placeholder_zone(monkeypatch) -> None:
    site, _ = _run_apply(monkeypatch, _detection())
    assert len(site.tracking_zones) == 1
    z = site.tracking_zones[0]
    assert z.polygon[2].x == 197.5  # 395 × 0.5 — detected, not placeholder


def test_apply_sets_scale_in_canvas_pixels(monkeypatch) -> None:
    site, _ = _run_apply(monkeypatch, _detection())
    # meters-per-canvas-px = 0.05 / 0.5 display scale.
    assert site.blueprint.scale.real_per_px == 0.1
    assert site.blueprint.scale.scale_line.real_distance == 10.0


def test_apply_without_scale_keeps_existing(monkeypatch) -> None:
    site, _ = _run_apply(monkeypatch, _detection(), apply_scale=False)
    assert site.blueprint.scale.real_per_px == 0.05  # default untouched


def test_placeholder_zone_detection() -> None:
    ss = _FakeSession()
    S.ensure_initialized(ss)
    assert annotate._is_placeholder_zone(S.get_site(ss))


def test_overlay_renders_png(monkeypatch) -> None:
    from anchorplan.cv.wall_detect import render_synthetic_blueprint

    img = render_synthetic_blueprint(
        [((0, 0), (400, 0))], width=400, height=300
    )
    det = _detection()
    out = annotate._overlay_png(
        img, det, conf_threshold=0.4, show_cv_only=True,
        obstacle_rows=det["obstacles"],
    )
    assert out[:8] == b"\x89PNG\r\n\x1a\n"
    assert out != img  # something was drawn
