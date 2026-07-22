"""Tests for the point-cloud denoise app.

Covers the core property that matters — noise reduction removes points but never
moves the survivors — plus the LAS round-trip, PLY decoding (ascii and binary),
the end-to-end run, and that the viewer renders to valid, self-contained HTML.
"""
from __future__ import annotations

import io

import numpy as np
import pytest

from denoise_app.denoise import (
    DenoiseParams,
    ceiling_mask,
    denoise,
    floor_mask,
    run,
    statistical_outlier_mask,
)
from denoise_app.denoise.io import Cloud, read_cloud, write_las
from denoise_app.denoise.preview import write_preview


def _surface_with_flyers(seed: int = 0):
    """A clean-ish planar surface plus sparse flying-pixel noise."""
    rng = np.random.default_rng(seed)
    surface = np.column_stack([
        rng.uniform(0, 5, 4000),
        rng.uniform(0, 5, 4000),
        rng.normal(0, 0.005, 4000),  # ~5 mm surface band
    ])
    flyers = np.column_stack([
        rng.uniform(0, 5, 120),
        rng.uniform(0, 5, 120),
        rng.uniform(0.4, 2.0, 120),  # well off the surface
    ])
    xyz = np.vstack([surface, flyers])
    is_flyer = np.zeros(len(xyz), bool)
    is_flyer[len(surface):] = True
    return xyz, is_flyer


# --------------------------------------------------------------- core algorithm


def test_denoise_removes_flyers_and_moves_nothing():
    xyz, is_flyer = _surface_with_flyers()
    clean, keep = denoise(xyz, k=16, std_ratio=2.0)

    # The headline guarantee: survivors are byte-for-byte the input points.
    assert np.array_equal(clean, xyz[keep])
    assert clean.shape[0] == int(keep.sum())

    # Most flyers gone, almost all real surface kept.
    flyers_removed = np.count_nonzero(is_flyer & ~keep) / np.count_nonzero(is_flyer)
    surface_kept = np.count_nonzero(~is_flyer & keep) / np.count_nonzero(~is_flyer)
    assert flyers_removed > 0.8
    assert surface_kept > 0.97


def test_lower_std_ratio_removes_more():
    xyz, _ = _surface_with_flyers()
    _, keep_gentle = denoise(xyz, k=6, std_ratio=2.0)
    _, keep_aggr = denoise(xyz, k=6, std_ratio=1.0)
    assert int((~keep_aggr).sum()) >= int((~keep_gentle).sum())


def test_denoise_is_a_noop_on_a_tiny_cloud():
    xyz = np.random.default_rng(0).uniform(0, 1, (5, 3))
    clean, keep = denoise(xyz, k=16)
    assert keep.all()
    assert np.array_equal(clean, xyz)


def test_statistical_mask_flags_a_lone_outlier():
    grid = np.array([[x, y, 0.0] for x in range(6) for y in range(6)], float)
    xyz = np.vstack([grid, [[100.0, 100.0, 100.0]]])  # one far-away point
    keep = statistical_outlier_mask(xyz, k=8, std_ratio=1.0)
    assert not keep[-1]  # the outlier is dropped
    assert keep[:-1].all()  # the grid survives


# ------------------------------------------------------------ floor protection


def _dense_wall_sparse_floor(seed: int = 0):
    """A dense vertical wall plus a comparatively *sparse* floor at z≈0.

    The floor is real but low-density, so a global outlier test judges it against
    the denser wall and flags patches of it as noise — exactly the case floor
    protection is meant to rescue. Returns ``(xyz, is_floor)``.
    """
    rng = np.random.default_rng(seed)
    wall = np.column_stack([
        rng.normal(0, 0.003, 5000),          # x ≈ 0 plane
        rng.uniform(0, 4, 5000),             # y
        rng.uniform(0, 3, 5000),             # z 0..3 (vertical)
    ])
    floor = np.column_stack([
        rng.uniform(0, 4, 700),              # x
        rng.uniform(0, 4, 700),              # y
        rng.normal(0, 0.003, 700),           # z ≈ 0, sparse
    ])
    xyz = np.vstack([wall, floor])
    is_floor = np.zeros(len(xyz), bool)
    is_floor[len(wall):] = True
    return xyz, is_floor


def test_floor_mask_finds_the_ground_not_the_walls():
    xyz, is_floor = _dense_wall_sparse_floor()
    mask = floor_mask(xyz, tol=0.08)
    assert mask[is_floor].mean() > 0.9    # nearly all floor points flagged
    assert mask[~is_floor].mean() < 0.1   # almost no wall points flagged


def test_protect_floor_rescues_a_sparse_floor():
    xyz, is_floor = _dense_wall_sparse_floor()

    # Aggressive removal with no protection eats into the sparse floor.
    _, keep_off = denoise(xyz, k=8, std_ratio=1.0)
    floor_lost = np.count_nonzero(is_floor & ~keep_off)
    assert floor_lost > 0  # the problem the feature exists to solve

    # Same settings, but the detected floor is exempted → floor fully kept.
    protect = floor_mask(xyz, tol=0.08)
    _, keep_on = denoise(xyz, k=8, std_ratio=1.0, protect=protect)
    assert keep_on[is_floor].all()
    # Protection only adds points — it never removes any the base pass kept.
    assert (keep_on >= keep_off).all()


def test_floor_mask_is_empty_on_a_single_sheet():
    # A cloud thinner than the floor tolerance has no vertical extent to
    # separate a floor from — nothing should be singled out.
    rng = np.random.default_rng(0)
    sheet = np.column_stack([
        rng.uniform(0, 5, 3000), rng.uniform(0, 5, 3000), rng.normal(0, 0.005, 3000),
    ])
    assert not floor_mask(sheet, tol=0.08).any()


def test_run_protects_floor_by_default_and_can_be_disabled():
    xyz, is_floor = _dense_wall_sparse_floor(seed=5)
    data = _las_bytes(xyz)

    # Ceiling protection off so this test is purely about the floor.
    on = run(data, DenoiseParams(k=8, std_ratio=1.0, protect_ceiling=False))
    assert on.n_floor > 0  # protect_floor defaults True
    assert on.floor_xyz.shape[0] == on.n_floor
    assert on.preview_floor.shape[0] <= on.n_floor

    off = run(data, DenoiseParams(k=8, std_ratio=1.0, protect_floor=False, protect_ceiling=False))
    assert off.n_floor == 0
    # With the floor protected, more of the cloud survives.
    assert on.n_clean > off.n_clean


# ---------------------------------------------------------- ceiling protection


def _dense_wall_sparse_ceiling(seed: int = 0):
    """A dense vertical wall plus a comparatively *sparse* ceiling at z≈3.

    The mirror of :func:`_dense_wall_sparse_floor`: the ceiling is real but
    low-density, so a global outlier test judges it against the denser wall and
    flags patches of it as noise — the case ceiling protection rescues. Returns
    ``(xyz, is_ceiling)``.
    """
    rng = np.random.default_rng(seed)
    wall = np.column_stack([
        rng.normal(0, 0.003, 5000),          # x ≈ 0 plane
        rng.uniform(0, 4, 5000),             # y
        rng.uniform(0, 3, 5000),             # z 0..3 (vertical)
    ])
    ceiling = np.column_stack([
        rng.uniform(0, 4, 700),              # x
        rng.uniform(0, 4, 700),              # y
        3.0 + rng.normal(0, 0.003, 700),     # z ≈ 3, sparse
    ])
    xyz = np.vstack([wall, ceiling])
    is_ceiling = np.zeros(len(xyz), bool)
    is_ceiling[len(wall):] = True
    return xyz, is_ceiling


def test_ceiling_mask_finds_the_ceiling_not_the_walls():
    xyz, is_ceiling = _dense_wall_sparse_ceiling()
    mask = ceiling_mask(xyz, tol=0.08)
    assert mask[is_ceiling].mean() > 0.9    # nearly all ceiling points flagged
    assert mask[~is_ceiling].mean() < 0.1   # almost no wall points flagged


def test_protect_ceiling_rescues_a_sparse_ceiling():
    xyz, is_ceiling = _dense_wall_sparse_ceiling()

    # Aggressive removal with no protection eats into the sparse ceiling.
    _, keep_off = denoise(xyz, k=8, std_ratio=1.0)
    assert np.count_nonzero(is_ceiling & ~keep_off) > 0  # the problem to solve

    # Same settings, but the detected ceiling is exempted → ceiling fully kept.
    protect = ceiling_mask(xyz, tol=0.08)
    _, keep_on = denoise(xyz, k=8, std_ratio=1.0, protect=protect)
    assert keep_on[is_ceiling].all()
    assert (keep_on >= keep_off).all()  # protection only adds points


def test_floor_and_ceiling_are_detected_separately_in_a_room():
    # A room: sparse floor at z≈0 and sparse ceiling at z≈3, plus a wall.
    floor_xyz, _ = _dense_wall_sparse_floor(seed=1)
    ceil_xyz, _ = _dense_wall_sparse_ceiling(seed=2)
    xyz = np.vstack([floor_xyz, ceil_xyz])

    fmask = floor_mask(xyz, tol=0.08)
    cmask = ceiling_mask(xyz, tol=0.08)
    assert fmask.any() and cmask.any()
    # The floor sits low, the ceiling sits high — the two planes don't coincide.
    assert xyz[fmask, 2].mean() < 1.0
    assert xyz[cmask, 2].mean() > 2.0


def test_run_protects_ceiling_by_default_and_can_be_disabled():
    xyz, is_ceiling = _dense_wall_sparse_ceiling(seed=5)
    data = _las_bytes(xyz)

    # Floor protection off so this test is purely about the ceiling.
    on = run(data, DenoiseParams(k=8, std_ratio=1.0, protect_floor=False))
    assert on.n_ceiling > 0  # protect_ceiling defaults True
    assert on.ceiling_xyz.shape[0] == on.n_ceiling
    assert on.preview_ceiling.shape[0] <= on.n_ceiling

    off = run(data, DenoiseParams(k=8, std_ratio=1.0, protect_floor=False, protect_ceiling=False))
    assert off.n_ceiling == 0
    assert on.n_clean > off.n_clean


# ------------------------------------------------------------------ LAS io


def test_write_then_read_round_trips(tmp_path):
    rng = np.random.default_rng(1)
    xyz = rng.uniform(-10, 10, (500, 3))
    intensity = rng.integers(0, 4000, 500).astype(np.uint16)
    path = write_las(tmp_path / "c.las", xyz, intensity)

    cloud = read_cloud(path.read_bytes())
    assert isinstance(cloud, Cloud)
    assert cloud.xyz.shape == xyz.shape
    np.testing.assert_allclose(cloud.xyz, xyz, atol=1e-3)  # 1 mm scale
    assert cloud.intensity is not None
    np.testing.assert_array_equal(cloud.intensity, intensity)


def test_all_zero_intensity_reads_as_absent(tmp_path):
    xyz = np.random.default_rng(2).uniform(0, 5, (200, 3))
    path = write_las(tmp_path / "z.las", xyz, np.zeros(200, np.uint16))
    assert read_cloud(path.read_bytes()).intensity is None


# ---------------------------------------------------------------- PLY decoding


def _ply_bytes(xyz, fmt="binary_little_endian", intensity=None, with_faces=False):
    """Build valid PLY bytes (ascii / binary, little- or big-endian) for tests.

    Coordinates are written as float32 for the binary formats (so binary reads
    round-trip to ~float32 precision) and full-precision text for ascii. An
    optional trailing ``face`` element exercises that non-vertex data is skipped.
    """
    xyz = np.asarray(xyz, dtype=np.float64)
    n = len(xyz)
    props = [("x", "float"), ("y", "float"), ("z", "float")]
    if intensity is not None:
        props.append(("intensity", "float"))

    lines = ["ply", f"format {fmt} 1.0", f"element vertex {n}"]
    lines += [f"property {t} {name}" for name, t in props]
    if with_faces:
        lines += ["element face 1", "property list uchar int vertex_indices"]
    lines.append("end_header")
    header = ("\n".join(lines) + "\n").encode("ascii")

    if fmt == "ascii":
        cols = [xyz[:, 0], xyz[:, 1], xyz[:, 2]]
        if intensity is not None:
            cols.append(np.asarray(intensity, dtype=np.float64))
        rows = np.column_stack(cols) if n else np.empty((0, len(props)))
        body = "".join(" ".join(repr(float(v)) for v in row) + "\n" for row in rows).encode("ascii")
        if with_faces:
            body += b"3 0 1 2\n"
        return header + body

    prefix = "<" if fmt == "binary_little_endian" else ">"
    dt = np.dtype([(name, prefix + "f4") for name, _ in props])
    rec = np.empty(n, dtype=dt)
    rec["x"], rec["y"], rec["z"] = xyz[:, 0], xyz[:, 1], xyz[:, 2]
    if intensity is not None:
        rec["intensity"] = np.asarray(intensity, dtype=np.float64)
    body = rec.tobytes()
    if with_faces:
        body += np.uint8(3).tobytes() + np.array([0, 1, 2], dtype=prefix + "i4").tobytes()
    return header + body


@pytest.mark.parametrize("fmt", ["ascii", "binary_little_endian", "binary_big_endian"])
def test_read_ply_round_trips_xyz(fmt):
    xyz = np.random.default_rng(7).uniform(-10, 10, (300, 3))
    cloud = read_cloud(_ply_bytes(xyz, fmt))
    assert isinstance(cloud, Cloud)
    assert cloud.xyz.shape == xyz.shape
    np.testing.assert_allclose(cloud.xyz, xyz, atol=1e-3)  # float32 payload
    assert cloud.intensity is None


def test_read_ply_carries_intensity_and_skips_faces():
    xyz = np.random.default_rng(8).uniform(0, 5, (200, 3))
    inten = np.linspace(0, 1000, 200)
    cloud = read_cloud(_ply_bytes(xyz, "binary_little_endian", intensity=inten, with_faces=True))
    assert cloud.xyz.shape == (200, 3)  # the trailing face element is ignored
    assert cloud.intensity is not None
    assert len(cloud.intensity) == 200


def test_read_ply_is_selected_by_magic_bytes():
    # read_cloud has no filename to go on — a leading "ply\n" is what routes it.
    xyz = np.random.default_rng(9).uniform(0, 1, (50, 3))
    assert read_cloud(_ply_bytes(xyz, "ascii")).xyz.shape == (50, 3)


def test_run_denoises_a_ply_upload():
    xyz, _ = _surface_with_flyers(seed=11)
    result = run(_ply_bytes(xyz, "binary_little_endian"), DenoiseParams(k=16, std_ratio=2.0))
    assert result.n_clean + result.n_removed == len(xyz)
    assert result.n_removed > 0


def test_empty_ply_is_rejected():
    with pytest.raises(ValueError):
        read_cloud(_ply_bytes(np.empty((0, 3))))


# ------------------------------------------------------------- end-to-end run


def _las_bytes(xyz, intensity=None):
    import laspy

    buf = io.BytesIO()
    header = laspy.LasHeader(point_format=3, version="1.2")
    header.offsets = xyz.min(axis=0) if len(xyz) else [0.0, 0.0, 0.0]
    header.scales = [0.001, 0.001, 0.001]
    las = laspy.LasData(header)
    las.x, las.y, las.z = xyz[:, 0], xyz[:, 1], xyz[:, 2]
    if intensity is not None:
        las.intensity = intensity
    las.write(buf)
    return buf.getvalue()


def test_run_partitions_the_cloud_and_preserves_intensity():
    xyz, is_flyer = _surface_with_flyers(seed=3)
    intensity = np.arange(len(xyz), dtype=np.uint16)
    result = run(_las_bytes(xyz, intensity), DenoiseParams(k=16, std_ratio=2.0))

    # clean + removed exactly reconstruct the input count (a clean partition).
    assert result.n_clean + result.n_removed == len(xyz) == result.n_raw
    assert result.n_removed > 0
    assert result.clean_intensity is not None
    assert len(result.clean_intensity) == result.n_clean
    assert 0.0 < result.removed_pct < 100.0


def test_run_defaults_match_pcdenoise_middle_ground():
    p = DenoiseParams()
    assert p.k == 6
    assert p.std_ratio == 1.5


def test_preview_writes_self_contained_html(tmp_path):
    xyz, _ = _surface_with_flyers(seed=4)
    result = run(_las_bytes(xyz), DenoiseParams(k=16, std_ratio=2.0))
    path = write_preview(result, tmp_path / "preview.html")
    html = path.read_text()

    assert html.startswith("<!doctype html>")
    assert "__DATA__" not in html  # payload was substituted in
    assert "Overlay" in html  # the original-overlay control is present
    assert str(result.n_removed) in html or f"{result.n_removed:,}" in html


def test_empty_cloud_is_rejected():
    with pytest.raises(ValueError):
        read_cloud(_las_bytes(np.empty((0, 3))))
