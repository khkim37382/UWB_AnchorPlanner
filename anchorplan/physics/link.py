"""Per-(anchor, point) link physics.

Implements the link budget the CRLB inner loop needs: 2.5D distance, 2D LOS
test against SiteModel walls and obstacles, antenna gains via the simulator's
pattern registry, NLOS excess loss from MaterialProfile, optional body
shadow. Outputs a LinkState that sigma.py turns into a σ_range.

The link math intentionally mirrors simulator/link.py — the planner is the
'fast path' that skips per-blink measurement generation. Monte Carlo
validation (Phase 8) goes back through the simulator's full pipeline.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

import numpy as np

from anchorplan.physics import _sim_bridge  # noqa: F401 — ensures sim is on path
from anchorplan.physics._sim_bridge import get_antenna_pattern
from anchorplan.schema.hardware import HardwareProfile
from anchorplan.schema.material import MaterialLibrary, MaterialProfile
from anchorplan.schema.site import Obstacle, Point2D, Wall

C_M_S = 299_792_458.0


@dataclass
class LinkState:
    """Everything the optimizer needs about one (anchor, grid-point) pair.

    Computed once during PhysicsTable precompute; consumed by sigma_range()
    and evaluate_layout().
    """

    distance_m: float
    los_clear: bool
    hard_blocked: bool
    detectable: bool
    snr_db: float
    pr_dbm: float
    free_space_loss_db: float
    nlos_excess_db: float
    body_shadow_db: float
    materials_crossed: list[str] = field(default_factory=list)
    blockers_count: int = 0


# ----- free-space path loss ----------------------------------------------


def free_space_path_loss_db(distance_m: float, frequency_hz: float) -> float:
    """Friis: PL_dB = 20·log10(d) + 20·log10(f) − 147.55."""
    if distance_m <= 0.0:
        return 0.0
    return 20.0 * np.log10(distance_m) + 20.0 * np.log10(frequency_hz) - 147.55


# ----- 2D segment intersection (matches simulator/environment.py) --------


def _cross_2d(o: tuple, a: tuple, b: tuple) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _segments_cross(a1, a2, b1, b2) -> bool:
    """Strict crossing of 2D segments a1→a2 and b1→b2."""
    d1 = _cross_2d(b1, b2, a1)
    d2 = _cross_2d(b1, b2, a2)
    d3 = _cross_2d(a1, a2, b1)
    d4 = _cross_2d(a1, a2, b2)
    return ((d1 > 0 > d2) or (d1 < 0 < d2)) and ((d3 > 0 > d4) or (d3 < 0 < d4))


def _point_in_polygon(pt: tuple, polygon: list[tuple]) -> bool:
    """Ray-cast inside test. polygon is a list of (x, y) in order."""
    x, y = pt
    inside = False
    n = len(polygon)
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            x_cross = x1 + (y - y1) * (x2 - x1) / (y2 - y1 + 1e-30)
            if x < x_cross:
                inside = not inside
    return inside


def _polygon_xy(points: list[Point2D]) -> list[tuple]:
    return [(p.x, p.y) for p in points]


def _resolve_material(
    material_id: str | None,
    default_material_id: str,
    materials_lib: MaterialLibrary,
) -> MaterialProfile:
    mat_id = material_id if material_id is not None else default_material_id
    return materials_lib.by_id(mat_id)


# ----- LOS / material traversal ------------------------------------------


def traverse_path(
    anchor_xy: tuple[float, float],
    tag_xy: tuple[float, float],
    walls: Iterable[Wall],
    obstacles: Iterable[Obstacle],
    materials_lib: MaterialLibrary,
    default_material_id: str,
) -> tuple[bool, bool, list[str], float, int]:
    """Trace the 2D LOS from anchor to tag.

    Walls are segments — each crossing contributes one NLOS event using the
    wall's material. Obstacles are polygons — the ray is considered to
    traverse an obstacle if either endpoint lies inside it or it crosses any
    of the obstacle's edges (a full enter+exit counts as one traversal at the
    obstacle's material).

    Returns
    -------
    los_clear: True iff no wall and no obstacle interferes at all
    hard_blocked: True iff any traversed material has blocks_los=True
    materials_crossed: list of material ids the ray hits (one per event)
    nlos_excess_db_total: sum of one-way NLOS excess loss across all events
    blockers_count: number of independent NLOS events (walls + obstacles)
    """
    a = anchor_xy
    t = tag_xy
    nlos_excess_db_total = 0.0
    materials_crossed: list[str] = []
    blockers = 0
    hard_blocked = False

    for w in walls:
        if _segments_cross(a, t, (w.p1.x, w.p1.y), (w.p2.x, w.p2.y)):
            mat = _resolve_material(w.material_id, default_material_id, materials_lib)
            nlos_excess_db_total += mat.nlos_excess_loss_db
            materials_crossed.append(mat.id)
            blockers += 1
            blocks = mat.blocks_los if w.blocks_los is None else w.blocks_los
            if blocks:
                hard_blocked = True

    for obs in obstacles:
        poly = _polygon_xy(obs.polygon)
        traversed = False
        # Either endpoint inside the polygon → ray traverses
        if _point_in_polygon(a, poly) or _point_in_polygon(t, poly):
            traversed = True
        else:
            n = len(poly)
            for i in range(n):
                edge_p1 = poly[i]
                edge_p2 = poly[(i + 1) % n]
                if _segments_cross(a, t, edge_p1, edge_p2):
                    traversed = True
                    break
        if traversed:
            mat = _resolve_material(
                obs.material_id, default_material_id, materials_lib
            )
            nlos_excess_db_total += mat.nlos_excess_loss_db
            materials_crossed.append(mat.id)
            blockers += 1
            blocks = mat.blocks_los if obs.blocks_los is None else obs.blocks_los
            if blocks:
                hard_blocked = True

    los_clear = blockers == 0
    return los_clear, hard_blocked, materials_crossed, nlos_excess_db_total, blockers


# ----- body shadow -------------------------------------------------------


def body_shadow_db(
    tag_pos_3d: np.ndarray,
    tag_orientation_rad: float,
    anchor_pos_3d: np.ndarray,
    max_loss_db: float,
) -> float:
    """Smooth taper of body absorption — 0 dB when anchor is in front of the
    wearer, ramping to `max_loss_db` when directly behind.

    Mirrors simulator/link.py: shadow_factor = max(0, -cos(rel_az)).
    """
    if max_loss_db <= 0.0:
        return 0.0
    dx = anchor_pos_3d[0] - tag_pos_3d[0]
    dy = anchor_pos_3d[1] - tag_pos_3d[1]
    abs_az = float(np.arctan2(dy, dx))
    rel = abs_az - float(tag_orientation_rad)
    shadow_factor = max(0.0, -float(np.cos(rel)))
    return max_loss_db * shadow_factor


def body_shadow_orientation_averaged_db(
    tag_pos_3d: np.ndarray,
    anchor_pos_3d: np.ndarray,
    max_loss_db: float,
    n_samples: int = 36,
) -> float:
    """Mean body-shadow loss over a uniform sample of tag orientations.

    Used in the planner's CRLB inner loop because the worker's heading is
    unknown at design time. With max_loss_db>0 and a 180° front hemisphere
    with zero loss, the mean works out to ≈ max_loss_db / π. Computing
    numerically here keeps the formula honest if the cardioid shape changes.
    """
    if max_loss_db <= 0.0:
        return 0.0
    headings = np.linspace(0.0, 2.0 * np.pi, n_samples, endpoint=False)
    dx = anchor_pos_3d[0] - tag_pos_3d[0]
    dy = anchor_pos_3d[1] - tag_pos_3d[1]
    abs_az = float(np.arctan2(dy, dx))
    rels = abs_az - headings
    shadow_factors = np.maximum(0.0, -np.cos(rels))
    return float(max_loss_db * np.mean(shadow_factors))


# ----- antenna gains -----------------------------------------------------


def _azimuth_to(
    observer_xy: np.ndarray, observer_az_rad: float, target_xy: np.ndarray
) -> float:
    dx = target_xy[0] - observer_xy[0]
    dy = target_xy[1] - observer_xy[1]
    abs_az = float(np.arctan2(dy, dx))
    rel = abs_az - float(observer_az_rad)
    return float(np.arctan2(np.sin(rel), np.cos(rel)))


def _elevation_to(observer_pos_3d: np.ndarray, target_pos_3d: np.ndarray) -> float:
    dx = target_pos_3d[0] - observer_pos_3d[0]
    dy = target_pos_3d[1] - observer_pos_3d[1]
    dz = target_pos_3d[2] - observer_pos_3d[2]
    horiz = float(np.hypot(dx, dy))
    return float(np.arctan2(dz, horiz))


# ----- top-level link state ----------------------------------------------


# Body-loss-max default mirrors simulator default of 15 dB.
DEFAULT_BODY_LOSS_MAX_DB = 15.0


def compute_link_state(
    *,
    anchor_pos_3d: np.ndarray,
    anchor_orientation_rad: float,
    anchor_antenna_id: str,
    tag_pos_3d: np.ndarray,
    tag_orientation_rad: float | None,
    tag_antenna_id: str,
    walls: Iterable[Wall],
    obstacles: Iterable[Obstacle],
    materials_lib: MaterialLibrary,
    default_material_id: str,
    hardware: HardwareProfile,
    body_shadow_enabled: bool = False,
    body_loss_max_db: float = DEFAULT_BODY_LOSS_MAX_DB,
) -> LinkState:
    """Compute the full link state between one anchor and one grid point.

    Heights live in the 3D positions; LOS is tested in 2D because the
    simulator's wall convention is floor-to-ceiling.

    For the CRLB inner loop, set `tag_orientation_rad=None` and
    `body_shadow_enabled=True` to apply orientation-averaged body shadow
    (worker heading is unknown at planning time).
    """
    anchor_pos_3d = np.asarray(anchor_pos_3d, dtype=float)
    tag_pos_3d = np.asarray(tag_pos_3d, dtype=float)

    d = float(np.linalg.norm(anchor_pos_3d - tag_pos_3d))

    # LOS / NLOS test in 2D XY plane
    (
        los_clear,
        hard_blocked,
        materials_crossed,
        nlos_excess_db,
        blockers,
    ) = traverse_path(
        (float(anchor_pos_3d[0]), float(anchor_pos_3d[1])),
        (float(tag_pos_3d[0]), float(tag_pos_3d[1])),
        walls,
        obstacles,
        materials_lib,
        default_material_id,
    )

    # Angles (in each local frame)
    anchor_az_to_tag = _azimuth_to(
        anchor_pos_3d[:2], anchor_orientation_rad, tag_pos_3d[:2]
    )
    anchor_el_to_tag = _elevation_to(anchor_pos_3d, tag_pos_3d)
    # Tag-side angles: only meaningful when we have a tag orientation
    tag_orient = 0.0 if tag_orientation_rad is None else float(tag_orientation_rad)
    tag_az_to_anchor = _azimuth_to(tag_pos_3d[:2], tag_orient, anchor_pos_3d[:2])
    tag_el_to_anchor = _elevation_to(tag_pos_3d, anchor_pos_3d)

    # Antenna gains
    anchor_pat = get_antenna_pattern(anchor_antenna_id)
    tag_pat = get_antenna_pattern(tag_antenna_id)
    gr_db = float(anchor_pat.gain_db(anchor_az_to_tag, anchor_el_to_tag))
    gt_db = float(tag_pat.gain_db(tag_az_to_anchor, tag_el_to_anchor))

    # Path loss
    pl_db = free_space_path_loss_db(d, hardware.center_frequency_hz)

    # Body shadow
    if not body_shadow_enabled:
        body_db = 0.0
    elif tag_orientation_rad is None:
        body_db = body_shadow_orientation_averaged_db(
            tag_pos_3d, anchor_pos_3d, body_loss_max_db
        )
    else:
        body_db = body_shadow_db(
            tag_pos_3d, tag_orientation_rad, anchor_pos_3d, body_loss_max_db
        )

    # Link equation
    pr_dbm = (
        hardware.tx_power_dbm + gt_db + gr_db - pl_db - nlos_excess_db - body_db
    )
    snr_db = pr_dbm - hardware.noise_floor_dbm + hardware.processing_gain_db

    detectable = (
        not hard_blocked
        and d <= hardware.max_range_m
        and snr_db >= hardware.detection_threshold_snr_db
    )

    return LinkState(
        distance_m=d,
        los_clear=los_clear,
        hard_blocked=hard_blocked,
        detectable=detectable,
        snr_db=snr_db,
        pr_dbm=pr_dbm,
        free_space_loss_db=pl_db,
        nlos_excess_db=nlos_excess_db,
        body_shadow_db=body_db,
        materials_crossed=materials_crossed,
        blockers_count=blockers,
    )
