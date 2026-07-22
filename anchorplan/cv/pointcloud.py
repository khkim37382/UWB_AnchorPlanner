"""LAS point-cloud → SiteModel importer.

Translates the blueprint annotation pipeline to 3D laser scans. Instead of a
CAD raster + a manual scale-line + Hough wall detection, we read a ``.las``
point cloud (already in real metric coordinates), render a top-down
orthographic raster, and reuse the SAME OpenCV Hough wall detector
(:func:`anchorplan.cv.wall_detect.detect_walls`) on a clean wall-slice image.
The building's outer outline — the outermost walls, taking the entire cloud
into account — becomes the single tracking zone.

The output is an ordinary :class:`SiteModel` in METERS with
``blueprint.scale.real_per_px`` set to the raster's meters-per-pixel — exactly
the structure a scale-calibrated blueprint project ends up in (see
``samples/sample_project.anchorproj``). So the optimizer, the React/Konva
editor, the persistence layer and the PDF report all consume it unchanged; the
user reviews/edits the auto-extracted geometry in Annotate and runs Optimize
just like a blueprint project.

Robust to real-world scans (the importer's design target):

  1. **Level** — estimate the floor plane by RANSAC on the lowest points and
     rotate it flat, then drop the floor to ``z = 0``.
  2. **Square** — find the dominant wall direction and rotate it onto the X/Y
     axes so the building isn't skewed on the sheet.
  3. **Recenter** — translate so the scan's min corner sits at the raster
     origin (the editor places the background image at meter (0, 0)).

On an already-clean export (e.g. ``cad_exports/office.las``) these steps are
near no-ops, which is exactly what "robust" should mean.

This module only ADDS a capability; it does not modify the blueprint path.
``laspy`` is imported lazily so importing this module never hard-fails if the
optional dependency is absent.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
from shapely.geometry import Polygon

from anchorplan.cv.wall_detect import (
    WallDetectParams,
    detect_walls,
    drop_short_walls,
    merge_collinear_runs,
)
from anchorplan.schema import (
    Blueprint,
    Point2D,
    Scale,
    ScaleLine,
    SiteModel,
    Tag,
    TrackingZone,
    Wall,
)
from anchorplan.schema.site import ReferencePoint

# Target long-side resolution for the ortho raster. Keeping it near the
# ~1500–2500 px range that detect_walls' default tolerances are tuned for, and
# bounding meters-per-pixel well under 0.25 so the API's pixel-vs-meter
# normaliser (api.main._normalize) correctly leaves our metric geometry alone.
_TARGET_LONG_PX = 2000
_MPP_MIN = 0.005
_MPP_MAX = 0.10


@dataclass
class RasterFrame:
    """Top-down raster <-> world (meters) mapping.

    A world point (X, Y) maps to pixel (col, row) with the image's row 0 at the
    top (largest Y, i.e. "north up"):

        col = (X - xmin) / mpp
        row = (ymax - Y) / mpp

    Pixel (col, row) maps back to the editor's meter frame as (col*mpp,
    row*mpp), so meter-y increases downward exactly like the background image
    the canvas draws. xmin/ymax are stored only to project world points in.
    """

    mpp: float
    w: int
    h: int
    xmin: float
    ymax: float

    def to_px(self, xy: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        cols = np.clip(((xy[:, 0] - self.xmin) / self.mpp).astype(np.int32), 0, self.w - 1)
        rows = np.clip(((self.ymax - xy[:, 1]) / self.mpp).astype(np.int32), 0, self.h - 1)
        return rows, cols


@dataclass
class PointCloudImport:
    """Result of :func:`import_pointcloud`."""

    site: SiteModel
    blueprint_png: bytes  # the stored, human-readable top-down scan image
    meters_per_pixel: float
    raster_w: int
    raster_h: int
    n_points: int
    floor_z: float
    ceiling_z: float
    n_walls: int
    footprint_area_m2: float
    leveled_deg: float  # floor tilt corrected
    squared_deg: float  # yaw applied to axis-align walls


# ----------------------------------------------------------------- IO


def _read_las(data: bytes) -> np.ndarray:
    """Decode .las/.laz bytes into an (N, 3) float64 XYZ array (meters)."""
    import io

    import laspy  # lazy: optional dependency, see module docstring

    las = laspy.read(io.BytesIO(data))
    xyz = np.column_stack(
        [np.asarray(las.x), np.asarray(las.y), np.asarray(las.z)]
    ).astype(np.float64)
    if xyz.shape[0] == 0:
        raise ValueError("point cloud is empty")
    return xyz


# ----------------------------------------------------------------- leveling


def _skew(v: np.ndarray) -> np.ndarray:
    return np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])


def _fit_plane_ransac(
    pts: np.ndarray, n_iter: int = 300, thresh: float = 0.03, seed: int = 0
) -> np.ndarray:
    """RANSAC a plane through ``pts``; return its unit normal (z-component ≥ 0).

    ``thresh`` is the inlier band in meters (3 cm ≈ typical scan noise + floor
    thickness). Deterministic via a seeded RNG so imports are reproducible.
    """
    n = len(pts)
    if n < 3:
        return np.array([0.0, 0.0, 1.0])
    rng = np.random.default_rng(seed)
    best_inliers = -1
    best_normal = np.array([0.0, 0.0, 1.0])
    for _ in range(n_iter):
        a, b, c = pts[rng.choice(n, 3, replace=False)]
        nrm = np.cross(b - a, c - a)
        mag = np.linalg.norm(nrm)
        if mag < 1e-9:
            continue
        nrm = nrm / mag
        dist = np.abs((pts - a) @ nrm)
        inliers = int(np.count_nonzero(dist < thresh))
        if inliers > best_inliers:
            best_inliers = inliers
            best_normal = nrm
    if best_normal[2] < 0:
        best_normal = -best_normal
    return best_normal


def _level(xyz: np.ndarray) -> tuple[np.ndarray, float]:
    """Rotate the floor plane flat and drop it to z=0. Returns (xyz, tilt_deg)."""
    z = xyz[:, 2]
    floor_pts = xyz[z <= np.percentile(z, 35.0)]
    normal = _fit_plane_ransac(floor_pts)
    zaxis = np.array([0.0, 0.0, 1.0])
    v = np.cross(normal, zaxis)
    s = float(np.linalg.norm(v))
    c = float(np.dot(normal, zaxis))
    if s < 1e-9:  # already level
        rot = np.eye(3)
    else:
        vx = _skew(v)
        rot = np.eye(3) + vx + vx @ vx * ((1.0 - c) / (s * s))
    out = xyz @ rot.T
    # Drop the floor to 0 using the floor points' (post-rotation) median height.
    floor_level = float(np.median((floor_pts @ rot.T)[:, 2]))
    out[:, 2] -= floor_level
    tilt_deg = float(np.degrees(np.arccos(np.clip(c, -1.0, 1.0))))
    return out, tilt_deg


def _floor_ceiling(xyz: np.ndarray) -> tuple[float, float]:
    """Densest low and high horizontal layers → (floor_z, ceiling_z), meters."""
    z = xyz[:, 2]
    zmin, zmax = float(z.min()), float(z.max())
    nbins = max(20, int((zmax - zmin) / 0.1))
    hist, edges = np.histogram(z, bins=nbins)
    centers = (edges[:-1] + edges[1:]) / 2.0
    mid = zmin + (zmax - zmin) * 0.5
    low, high = centers < mid, centers >= mid
    floor_z = float(centers[low][np.argmax(hist[low])]) if low.any() else zmin
    ceiling_z = float(centers[high][np.argmax(hist[high])]) if high.any() else zmax
    if ceiling_z - floor_z < 1.5:  # implausible storey height → fall back to extent
        ceiling_z = floor_z + max(2.5, zmax - floor_z)
    return floor_z, ceiling_z


def _rotate_z(xyz: np.ndarray, deg: float) -> np.ndarray:
    """Rotate about the vertical axis (yaw) by ``deg`` degrees."""
    if abs(deg) < 1e-6:
        return xyz
    t = np.radians(deg)
    cos, sin = np.cos(t), np.sin(t)
    out = xyz.copy()
    out[:, 0] = cos * xyz[:, 0] - sin * xyz[:, 1]
    out[:, 1] = sin * xyz[:, 0] + cos * xyz[:, 1]
    return out


def _dominant_wall_yaw(xy: np.ndarray, cell: float = 0.05) -> float:
    """Yaw (deg) of the dominant wall direction off the X/Y axes, in [-45, 45].

    Coarse-rasterises the wall-band footprint, runs Hough, and takes a
    length-weighted circular mean of the segment angles modulo 90° (walls run
    in two perpendicular families). Rotating the cloud by ``-yaw`` squares the
    building to the sheet.
    """
    mins = xy.min(axis=0)
    span = xy.max(axis=0) - mins
    w = int(span[0] / cell) + 1
    h = int(span[1] / cell) + 1
    if w < 2 or h < 2 or w * h > 8_000_000:
        return 0.0
    img = np.zeros((h, w), np.uint8)
    cols = np.clip(((xy[:, 0] - mins[0]) / cell).astype(np.int32), 0, w - 1)
    rows = np.clip(((xy[:, 1] - mins[1]) / cell).astype(np.int32), 0, h - 1)
    img[rows, cols] = 255
    lines = cv2.HoughLinesP(
        img, 1, np.pi / 180, threshold=50,
        minLineLength=max(10, int(1.0 / cell)), maxLineGap=int(0.3 / cell),
    )
    if lines is None:
        return 0.0
    seg = lines[:, 0, :].astype(np.float64)
    ang = np.arctan2(seg[:, 3] - seg[:, 1], seg[:, 2] - seg[:, 0])  # radians
    length = np.hypot(seg[:, 2] - seg[:, 0], seg[:, 3] - seg[:, 1])
    # Period-90° mean: map angle→4θ onto the full circle, average, divide back.
    mean = np.angle(np.sum(length * np.exp(1j * 4.0 * ang)))
    yaw = np.degrees(mean) / 4.0
    # Fold to the nearest axis in [-45, 45].
    yaw = (yaw + 45.0) % 90.0 - 45.0
    return float(yaw)


# ----------------------------------------------------------------- rasters


def _make_frame(xyz: np.ndarray) -> RasterFrame:
    xmin, xmax = float(xyz[:, 0].min()), float(xyz[:, 0].max())
    ymin, ymax = float(xyz[:, 1].min()), float(xyz[:, 1].max())
    ext = max(xmax - xmin, ymax - ymin, 1.0)
    mpp = float(np.clip(ext / _TARGET_LONG_PX, _MPP_MIN, _MPP_MAX))
    w = int(np.ceil((xmax - xmin) / mpp)) + 1
    h = int(np.ceil((ymax - ymin) / mpp)) + 1
    return RasterFrame(mpp=mpp, w=w, h=h, xmin=xmin, ymax=ymax)


def _skeletonize(mask: np.ndarray) -> np.ndarray:
    """Morphological skeleton (1-px centerlines) of a binary mask."""
    work = (mask > 0).astype(np.uint8) * 255
    skel = np.zeros_like(work)
    elem = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
    while cv2.countNonZero(work) > 0:
        opened = cv2.morphologyEx(work, cv2.MORPH_OPEN, elem)
        skel = cv2.bitwise_or(skel, cv2.subtract(work, opened))
        work = cv2.erode(work, elem)
    return skel


def _wall_mask(xyz: np.ndarray, frame: RasterFrame, floor_z: float, ceiling_z: float) -> np.ndarray:
    """Vertical-persistence wall mask.

    A wall (or column) is present across most height bands; the floor slab
    lives in one low band and furniture in only the low-to-mid bands. Counting,
    per XY cell, how many height bands are occupied and thresholding therefore
    keeps full-height structure and discards floor and clutter — the
    furniture-vs-wall discriminator promised at design time.
    """
    z0, z1 = floor_z + 0.3, ceiling_z - 0.3
    if z1 <= z0:
        z0, z1 = floor_z + 0.1, ceiling_z
    k = 10
    edges = np.linspace(z0, z1, k + 1)
    rows, cols = frame.to_px(xyz)
    z = xyz[:, 2]
    acc = np.zeros((frame.h, frame.w), np.int32)
    for i in range(k):
        m = (z >= edges[i]) & (z < edges[i + 1])
        if not m.any():
            continue
        band = np.zeros((frame.h, frame.w), bool)
        band[rows[m], cols[m]] = True
        acc += band
    return (acc >= max(2, int(0.4 * k))).astype(np.uint8) * 255


def _wall_detection_png(mask: np.ndarray) -> bytes:
    """Clean black-on-white blueprint-style image of the wall centerlines."""
    elem = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    connected = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, elem, iterations=2)
    connected = cv2.dilate(connected, elem, iterations=1)
    skel = _skeletonize(connected)
    skel = cv2.dilate(skel, elem, iterations=1)  # give Canny a 2-edge line
    canvas = np.full_like(skel, 255)
    canvas[skel > 0] = 0
    ok, buf = cv2.imencode(".png", canvas)
    if not ok:
        raise RuntimeError("PNG encoding failed for wall-detection raster")
    return bytes(buf.tobytes())


def _display_png(xyz: np.ndarray, frame: RasterFrame, floor_z: float, ceiling_z: float) -> bytes:
    """Human-readable top-down scan image used as the editor background.

    Log-density of all above-floor points, dark-on-light — the floor footprint
    reads as a light fill and walls/structure as darker lines, like a plan.
    """
    above = xyz[xyz[:, 2] > floor_z + 0.05]
    if len(above) == 0:
        above = xyz
    rows, cols = frame.to_px(above)
    dens = np.zeros((frame.h, frame.w), np.float64)
    np.add.at(dens, (rows, cols), 1.0)
    dens = np.log1p(dens)
    peak = dens.max() or 1.0
    gray = (255 - (dens / peak) * 205.0).astype(np.uint8)  # dense → dark
    ok, buf = cv2.imencode(".png", gray)
    if not ok:
        raise RuntimeError("PNG encoding failed for display raster")
    return bytes(buf.tobytes())


# ----------------------------------------------------------------- geometry


def _extract_walls(det_png: bytes, frame: RasterFrame, wall_height_m: float) -> list[Wall]:
    """Reuse detect_walls (Canny + Hough + merge) on the wall raster, then map
    pixels → meters. Same detector the blueprint path uses, applied to the
    scan-derived image."""
    mpp = frame.mpp
    params = WallDetectParams(
        blur_kernel=1,  # the skeleton is already crisp; no blur
        hough_threshold=40,
        hough_min_line_length=max(20, int(0.8 / mpp)),
        hough_max_line_gap=int(0.4 / mpp),
        min_length_px=max(20, int(0.8 / mpp)),
        merge_distance_px=max(6.0, 0.01 / mpp),
        merge_perpendicular_px=max(8.0, 0.15 / mpp),
        merge_angle_tol_deg=4.0,
    )
    proposed = detect_walls(det_png, params)
    proposed = merge_collinear_runs(proposed, frame.w, frame.h)
    proposed = drop_short_walls(proposed, frame.w, frame.h, min_frac=0.02)
    walls: list[Wall] = []
    for i, p in enumerate(proposed):
        walls.append(
            Wall(
                id=f"w_pc_{i:03d}",
                p1=Point2D(x=p.p1.x * mpp, y=p.p1.y * mpp),
                p2=Point2D(x=p.p2.x * mpp, y=p.p2.y * mpp),
                height_m=round(max(2.2, wall_height_m), 2),
            )
        )
    return walls


def _largest_component(mask: np.ndarray) -> np.ndarray:
    """Keep only the largest 8-connected white blob; drop detached stray clusters."""
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n <= 1:
        return mask
    biggest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    return np.where(labels == biggest, 255, 0).astype(np.uint8)


def _extract_footprint(
    xyz: np.ndarray, frame: RasterFrame, clean_strays: bool = False
) -> tuple[list[Point2D], float]:
    """Outer building outline (meters) for the tracking zone — the outermost walls.

    Takes the ENTIRE point cloud into account: every point is projected
    top-down, the occupied cells are closed into a single solid blob, and the
    largest external contour — the building's outer envelope — becomes the
    tracking zone with NO inset. Returns (polygon, area_m2). Falls back to the
    full extent box if contour recovery fails so a zone is always produced.

    ``clean_strays`` (opt-in) first connects the sparse floor and keeps only the
    largest connected component, so isolated stray clusters — dust, flying
    pixels, reflections floating off the building — are dropped *before* the
    close can bridge them into the outline and spike it.
    """
    mpp = frame.mpp
    rows, cols = frame.to_px(xyz)
    img = np.zeros((frame.h, frame.w), np.uint8)
    img[rows, cols] = 255
    if clean_strays:
        img = cv2.dilate(img, cv2.getStructuringElement(cv2.MORPH_RECT, (7, 7)))
        img = _largest_component(img)  # detached strays vanish here
    # Close gaps so the whole interior reads as one solid blob, then despeckle.
    close_k = cv2.getStructuringElement(cv2.MORPH_RECT, (15, 15))
    open_k = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    img = cv2.morphologyEx(img, cv2.MORPH_CLOSE, close_k)
    img = cv2.morphologyEx(img, cv2.MORPH_OPEN, open_k)

    poly_m: list[tuple[float, float]] = []
    cnts, _ = cv2.findContours(img, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if cnts:
        c = max(cnts, key=cv2.contourArea)
        eps = 0.01 * cv2.arcLength(c, True)
        approx = cv2.approxPolyDP(c, eps, True).reshape(-1, 2)
        poly_m = [(float(col) * mpp, float(row) * mpp) for col, row in approx]

    poly = _finalize_polygon(poly_m)
    if poly is None:  # fall back to full extent in meters
        ys, xs = np.where(img > 0)
        if len(xs) == 0:  # nothing at all → whole-frame box
            xs = np.array([0, frame.w - 1])
            ys = np.array([0, frame.h - 1])
        x0, x1 = float(xs.min()) * mpp, float(xs.max()) * mpp
        y0, y1 = float(ys.min()) * mpp, float(ys.max()) * mpp
        poly = [
            Point2D(x=x0, y=y0),
            Point2D(x=x1, y=y0),
            Point2D(x=x1, y=y1),
            Point2D(x=x0, y=y1),
        ]
    area = abs(Polygon([(p.x, p.y) for p in poly]).area)
    return poly, float(area)


def _finalize_polygon(poly_m: list[tuple[float, float]]) -> list[Point2D] | None:
    """Simplify and validate a meter-space ring (no inset — the outline is the zone)."""
    if len(poly_m) < 3:
        return None
    sp = Polygon(poly_m)
    if not sp.is_valid:
        sp = sp.buffer(0)  # repair self-intersections
    if sp.is_empty or sp.area < 1.0:
        return None
    if sp.geom_type == "MultiPolygon":
        sp = max(sp.geoms, key=lambda g: g.area)
    sp = sp.simplify(0.1)
    coords = list(sp.exterior.coords)[:-1]  # drop closing dup
    if len(coords) < 3:
        return None
    return [Point2D(x=float(x), y=float(y)) for x, y in coords]


# ----------------------------------------------------------------- assembly


def _build_site(
    name: str,
    frame: RasterFrame,
    walls: list[Wall],
    zone_polygon: list[Point2D],
    floor_z: float,
    ceiling_z: float,
) -> SiteModel:
    """Assemble the SiteModel: meters geometry + real_per_px = meters/pixel.

    Identical in shape to a scale-calibrated blueprint project, so every
    downstream consumer (normaliser, editor overlay, optimizer, PDF) works
    without changes.
    """
    storey = max(2.2, ceiling_z - floor_z)
    mount_height = round(min(storey - 0.1, max(2.5, storey - 0.3)), 2)
    zone = TrackingZone(
        id="tz_main",
        polygon=zone_polygon,
        mount_height_default_m=mount_height,
    )
    site = SiteModel(
        project_name=name,
        units="m",
        blueprint=Blueprint(
            image_filename="blueprint.png",
            scale=Scale(
                real_per_px=frame.mpp,
                scale_line=ScaleLine(
                    x1=0.0, y1=0.0, x2=float(frame.w), y2=0.0,
                    real_distance=float(frame.w) * frame.mpp,
                ),
            ),
        ),
        tag=Tag(type="worker-worn", height_m=1.2),
        walls=walls,
        tracking_zones=[zone],
        reference_point=ReferencePoint(x=0.0, y=0.0, label="scan origin"),
    )
    # Mount ceiling anchors just under the real scanned ceiling.
    site.settings.ceiling_mount_height_m = round(max(2.5, ceiling_z - floor_z - 0.1), 2)
    return site


def import_pointcloud(data: bytes, name: str = "Point cloud scan") -> PointCloudImport:
    """Turn raw .las/.laz bytes into a review-ready SiteModel + ortho raster.

    Pipeline: read → level (RANSAC floor) → square (yaw to axes) → detect
    floor/ceiling → wall-slice raster → detect_walls → outer-outline zone (the
    outermost walls, from the whole cloud) → assemble SiteModel. Never raises on
    a sparse/odd scan beyond an unreadable file: walls may come back empty (the
    user draws them), but a valid metric site with a tracking zone is always
    produced.
    """
    xyz = _read_las(data)
    n_points = int(xyz.shape[0])

    xyz, tilt_deg = _level(xyz)
    floor_z, ceiling_z = _floor_ceiling(xyz)

    band = xyz[(xyz[:, 2] > floor_z + 0.3) & (xyz[:, 2] < ceiling_z - 0.3)]
    yaw = _dominant_wall_yaw(band[:, :2]) if len(band) > 100 else 0.0
    if abs(yaw) > 0.5:
        xyz = _rotate_z(xyz, -yaw)
        floor_z, ceiling_z = _floor_ceiling(xyz)

    frame = _make_frame(xyz)
    mask = _wall_mask(xyz, frame, floor_z, ceiling_z)
    det_png = _wall_detection_png(mask)
    walls = _extract_walls(det_png, frame, wall_height_m=ceiling_z - floor_z)
    zone_polygon, area = _extract_footprint(xyz, frame)
    blueprint_png = _display_png(xyz, frame, floor_z, ceiling_z)

    site = _build_site(name, frame, walls, zone_polygon, floor_z, ceiling_z)

    return PointCloudImport(
        site=site,
        blueprint_png=blueprint_png,
        meters_per_pixel=frame.mpp,
        raster_w=frame.w,
        raster_h=frame.h,
        n_points=n_points,
        floor_z=round(floor_z, 3),
        ceiling_z=round(ceiling_z, 3),
        n_walls=len(walls),
        footprint_area_m2=round(area, 1),
        leveled_deg=round(tilt_deg, 2),
        squared_deg=round(yaw, 2),
    )
