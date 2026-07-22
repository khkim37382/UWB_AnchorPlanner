"""CandidateGenerator tests."""
from __future__ import annotations

from collections import Counter

import pytest

from anchorplan.optimize import Candidate, generate_candidates
from anchorplan.schema import (
    Blueprint,
    CeilingZone,
    Column,
    Constraints,
    CostModel,
    ManualCandidate,
    NoMountZone,
    Obstacle,
    Point2D,
    Rack,
    ReferencePoint,
    Scale,
    ScaleLine,
    SiteModel,
    Tag,
    TrackingZone,
    Wall,
    load_hardware_profile,
)


@pytest.fixture
def hardware():
    return load_hardware_profile()


def _build_site(**overrides) -> SiteModel:
    defaults = dict(
        project_name="t",
        blueprint=Blueprint(
            image_filename="b.png",
            scale=Scale(
                real_per_px=0.05,
                scale_line=ScaleLine(x1=0, y1=0, x2=100, y2=0, real_distance=5.0),
            ),
        ),
        tag=Tag(type="worker-worn", height_m=1.2),
        tracking_zones=[
            TrackingZone(
                id="tz",
                polygon=[
                    Point2D(x=0, y=0),
                    Point2D(x=20, y=0),
                    Point2D(x=20, y=15),
                    Point2D(x=0, y=15),
                ],
                mount_height_default_m=3.0,
            )
        ],
        reference_point=ReferencePoint(x=0, y=0, label="SW"),
    )
    defaults.update(overrides)
    return SiteModel(**defaults)


# ----- per-source generation ---------------------------------------------


def test_wall_candidates_count_matches_spacing(hardware):
    """A 20 m wall at 5 m spacing gives candidates at 0, 5, 10, 15, 20."""
    site = _build_site(
        walls=[Wall(id="w", p1=Point2D(x=0, y=0), p2=Point2D(x=20, y=0))]
    )
    cands = [c for c in generate_candidates(site, hardware) if c.source_type == "wall"]
    xs = sorted(c.x for c in cands)
    assert xs == [0.0, 5.0, 10.0, 15.0, 20.0]
    for c in cands:
        assert c.z == hardware.default_anchor_height_m
        assert c.mount_type == "wall"
        assert c.antenna_orientation == "wall_horizontal"


def test_wall_candidates_endpoint_only_added_when_remainder_is_large(hardware):
    """22 m at 5 m → remainder 2 m ≤ spacing/2 → no extra endpoint (5 total).
    23 m at 5 m → remainder 3 m > spacing/2 → endpoint added (6 total)."""
    site22 = _build_site(
        walls=[Wall(id="w", p1=Point2D(x=0, y=0), p2=Point2D(x=22, y=0))]
    )
    cands22 = [c for c in generate_candidates(site22, hardware) if c.source_type == "wall"]
    xs = [c.x for c in cands22]
    assert len(xs) == 5
    assert xs == pytest.approx([0.0, 5.0, 10.0, 15.0, 20.0])

    site23 = _build_site(
        walls=[Wall(id="w", p1=Point2D(x=0, y=0), p2=Point2D(x=23, y=0))]
    )
    cands23 = [c for c in generate_candidates(site23, hardware) if c.source_type == "wall"]
    assert len(cands23) == 6
    assert cands23[-1].x == pytest.approx(23.0)


def test_column_candidates_filter_unmountable(hardware):
    site = _build_site(
        columns=[
            Column(id="ok", x=10, y=10, mountable=True, mount_height_m=3.0),
            Column(id="no", x=11, y=11, mountable=False, mount_height_m=3.0),
        ]
    )
    cands = generate_candidates(site, hardware)
    ids = {c.source_id for c in cands if c.source_type == "column"}
    assert ids == {"ok"}


def test_ceiling_zone_grid_inside_polygon(hardware):
    """Square ceiling zone 16×16 at spacing 4 → ~16 cells, but with the
    cell-center sampling we use (offsets of 0.5·step from min corner), we
    fit only those whose centers lie strictly inside."""
    site = _build_site(
        ceiling_zones=[
            CeilingZone(
                id="cz",
                polygon=[
                    Point2D(x=2, y=2),
                    Point2D(x=18, y=2),
                    Point2D(x=18, y=18),
                    Point2D(x=2, y=18),
                ],
                grid_spacing_m=4.0,
                mount_height_m=4.5,
            )
        ]
    )
    cands = [c for c in generate_candidates(site, hardware) if c.source_type == "ceiling"]
    # 16 m / 4 m = 4 cells per side → up to 16 candidates inside
    assert 1 <= len(cands) <= 16
    for c in cands:
        assert 2 < c.x < 18 and 2 < c.y < 18
        assert c.z == 4.5
        assert c.antenna_orientation == "ceiling_downward"


def test_rack_endcap_candidates(hardware):
    site = _build_site(
        racks=[
            Rack(
                id="r",
                polygon=[
                    Point2D(x=10, y=4),
                    Point2D(x=18, y=4),
                    Point2D(x=18, y=6),
                    Point2D(x=10, y=6),
                ],
                material_id="metal",
                mountable_endcaps=[Point2D(x=10, y=5), Point2D(x=18, y=5)],
            )
        ]
    )
    cands = [c for c in generate_candidates(site, hardware) if c.source_type == "rack"]
    assert len(cands) == 2
    assert {(c.x, c.y) for c in cands} == {(10.0, 5.0), (18.0, 5.0)}


def test_manual_candidate_preserves_metadata(hardware):
    site = _build_site(
        manual_candidates=[
            ManualCandidate(
                id="m1",
                x=5,
                y=10,
                mount_type="ceiling",
                mount_height_m=5.0,
                antenna_orientation="ceiling_downward",
                preferred=True,
            )
        ]
    )
    cands = generate_candidates(site, hardware)
    m = next(c for c in cands if c.source_type == "manual")
    assert m.x == 5 and m.y == 10 and m.z == 5.0
    assert m.mount_type == "ceiling"
    assert m.antenna_orientation == "ceiling_downward"
    assert m.preferred is True
    assert m.id == "manual_m1"


# ----- filters -----------------------------------------------------------


def test_no_mount_zone_filters_candidates(hardware):
    """A no-mount zone covering the SW corner excludes candidates whose
    (x, y) falls inside it."""
    site = _build_site(
        walls=[Wall(id="w", p1=Point2D(x=0, y=0), p2=Point2D(x=20, y=0))],
        manual_candidates=[
            ManualCandidate(
                id="inside_nmz",
                x=1,
                y=0.5,
                mount_type="wall",
                mount_height_m=3.0,
            )
        ],
        no_mount_zones=[
            NoMountZone(
                id="nmz",
                polygon=[
                    Point2D(x=0, y=0),
                    Point2D(x=3, y=0),
                    Point2D(x=3, y=3),
                    Point2D(x=0, y=3),
                ],
            )
        ],
    )
    cands = generate_candidates(site, hardware)
    ids = {c.id for c in cands}
    assert "manual_inside_nmz" not in ids
    # wall_w_0 sits at (0, 0) which is on the no-mount zone boundary;
    # `covers` semantics include boundary, so it's also excluded.
    assert "wall_w_0" not in ids


def test_banned_candidate_ids_filtered(hardware):
    site = _build_site(
        columns=[Column(id="cA", x=10, y=10, mountable=True, mount_height_m=3.0)],
        constraints=Constraints(banned_candidate_ids=["col_cA"]),
    )
    cands = generate_candidates(site, hardware)
    assert not any(c.id == "col_cA" for c in cands)


# ----- CostModel.cost_of -------------------------------------------------


def test_cost_of_combines_components():
    cm = CostModel(
        currency="USD",
        hardware_unit_cost={"dwm3000": 50.0},
        mount_labor_cost_by_type={"wall": 80.0, "ceiling": 120.0, "column": 100.0, "rack": 90.0, "manual": 0.0},
        manual_preference_bonus=25.0,
    )
    assert cm.cost_of("wall", "dwm3000", preferred=False) == 130.0
    assert cm.cost_of("ceiling", "dwm3000", preferred=False) == 170.0
    assert cm.cost_of("wall", "dwm3000", preferred=True) == 105.0  # bonus subtracted


def test_cost_of_missing_keys_default_to_zero():
    cm = CostModel(currency="USD", hardware_unit_cost={}, mount_labor_cost_by_type={})
    assert cm.cost_of("wall", "unknown_hw", preferred=False) == 0.0


# ----- structural --------------------------------------------------------


def test_candidate_is_immutable_and_has_position_helpers(hardware):
    site = _build_site(
        columns=[Column(id="c", x=3.0, y=4.0, mountable=True, mount_height_m=2.5)]
    )
    cands = generate_candidates(site, hardware)
    cand = next(c for c in cands if c.source_type == "column")
    assert isinstance(cand, Candidate)
    assert cand.position_2d == (3.0, 4.0)
    assert cand.position_3d == (3.0, 4.0, 2.5)
    with pytest.raises(Exception):  # FrozenInstanceError
        cand.x = 99


def test_candidate_counts_overall(hardware):
    """End-to-end count for the smoke site used in the demo."""
    site = _build_site(
        walls=[
            Wall(id="w_s", p1=Point2D(x=0, y=0), p2=Point2D(x=20, y=0)),
            Wall(id="w_e", p1=Point2D(x=20, y=0), p2=Point2D(x=20, y=15)),
        ],
        columns=[Column(id="c", x=10, y=7, mountable=True, mount_height_m=3.0)],
        racks=[
            Rack(
                id="r",
                polygon=[
                    Point2D(x=14, y=4),
                    Point2D(x=18, y=4),
                    Point2D(x=18, y=6),
                    Point2D(x=14, y=6),
                ],
                material_id="metal",
                mountable_endcaps=[Point2D(x=14, y=5), Point2D(x=18, y=5)],
            )
        ],
        ceiling_zones=[
            CeilingZone(
                id="cz",
                polygon=[
                    Point2D(x=2, y=2),
                    Point2D(x=18, y=2),
                    Point2D(x=18, y=13),
                    Point2D(x=2, y=13),
                ],
                grid_spacing_m=6.0,
                mount_height_m=4.5,
            )
        ],
        manual_candidates=[
            ManualCandidate(id="m", x=1, y=14, mount_type="wall", mount_height_m=3.0)
        ],
    )
    counts = Counter(c.source_type for c in generate_candidates(site, hardware))
    assert counts["wall"] >= 4  # at minimum each wall contributes a few
    assert counts["column"] == 1
    assert counts["rack"] == 2
    assert counts["manual"] == 1
    assert counts["ceiling"] >= 1
