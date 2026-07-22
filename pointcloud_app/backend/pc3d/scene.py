"""Serialization helpers — turn the 3D state into payloads the viewer can draw.

The point cloud is sent as raw little-endian float32 XYZ (a binary endpoint) so
we don't pay JSON overhead for tens of thousands of points. Candidates, anchors
and coverage points go as plain JSON.
"""
from __future__ import annotations

import numpy as np

from anchorplan.optimize.candidates import Candidate
from anchorplan.optimize.evaluation import EvaluationResult
from anchorplan.optimize.grid import GridPoint


def decimate(xyz: np.ndarray, max_points: int = 70000) -> np.ndarray:
    """Uniformly subsample the cloud for rendering. Deterministic (seeded)."""
    n = xyz.shape[0]
    if n <= max_points:
        return xyz.astype(np.float32)
    rng = np.random.default_rng(0)
    sel = rng.choice(n, max_points, replace=False)
    return xyz[sel].astype(np.float32)


def cloud_bytes(xyz: np.ndarray) -> bytes:
    """Flat little-endian float32 [x0,y0,z0, x1,y1,z1, …]."""
    arr = np.ascontiguousarray(decimate(xyz), dtype="<f4")
    return arr.tobytes()


def candidate_json(c: Candidate) -> dict:
    return {
        "id": c.id,
        "x": round(c.x, 3),
        "y": round(c.y, 3),
        "z": round(c.z, 3),
        "mount_type": c.mount_type,
    }


def anchors_json(candidates: list[Candidate]) -> list[dict]:
    return [
        {
            "id": c.id,
            "x": round(c.x, 3),
            "y": round(c.y, 3),
            "z": round(c.z, 3),
            "mount_type": c.mount_type,
            "source": c.source_id,
        }
        for c in candidates
    ]


def coverage_json(
    evaluation: EvaluationResult, grid_points: list[GridPoint]
) -> list[dict]:
    """Per-point coverage with the z restored from the grid points."""
    z_by_id = {gp.id: gp.z for gp in grid_points}
    out = []
    for p in evaluation.per_point:
        out.append(
            {
                "x": round(p.x, 3),
                "y": round(p.y, 3),
                "z": round(z_by_id.get(p.point_id, 0.0), 3),
                "pass": bool(p.overall_pass),
                "detectable": int(p.detectable_count),
                "los": int(p.los_count),
                "outage": bool(p.in_outage),
                "gdop": None if p.gdop == float("inf") else round(float(p.gdop), 2),
            }
        )
    return out
