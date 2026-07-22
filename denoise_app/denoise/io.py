"""Read and write point clouds (.las / .laz / .ply).

Kept intentionally thin: decode bytes to XYZ (plus intensity when the scan
carries it), and write an XYZ(+intensity) cloud back to LAS. No leveling,
squaring, or recentring happens here — the whole point of this app is to return
the *same* points minus the noise, in the coordinate frame they were scanned in.

LAS/LAZ go through ``laspy``; PLY (ascii or binary) is decoded here with a small
numpy reader, so no extra dependency is needed for the common scan formats.
"""
from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass
class Cloud:
    """A decoded point cloud in its original coordinate frame (metres)."""

    xyz: np.ndarray  # (N, 3) float64
    intensity: np.ndarray | None = None  # (N,) if the scan recorded it, else None


def read_cloud(data: bytes) -> Cloud:
    """Decode point-cloud bytes into a :class:`Cloud`.

    The format is sniffed from the file's magic bytes, not its name: a leading
    ``ply`` line is read as PLY, otherwise the bytes go to laspy (LAS/LAZ).
    Coordinates are left in the frame they were scanned in — no leveling,
    squaring, or recentring. Intensity is returned only when the scan actually
    varies it — an all-zero channel (common in registration exports) is treated
    as absent so the viewer falls back to a height ramp.
    """
    if data[:3] == b"ply" and data[3:4] in (b"\n", b"\r"):
        return _read_ply(data)
    return _read_las(data)


def _intensity_if_varies(inten: np.ndarray | None) -> np.ndarray | None:
    """Return ``inten`` only if it carries real variation, else None."""
    if inten is None:
        return None
    inten = np.asarray(inten)
    if inten.size and inten.max() > inten.min():
        return inten
    return None


def _read_las(data: bytes) -> Cloud:
    """Decode .las/.laz bytes into a :class:`Cloud` (via laspy)."""
    import laspy  # lazy: optional dependency

    las = laspy.read(io.BytesIO(data))
    xyz = np.column_stack(
        [np.asarray(las.x), np.asarray(las.y), np.asarray(las.z)]
    ).astype(np.float64)
    if xyz.shape[0] == 0:
        raise ValueError("point cloud is empty")

    intensity = None
    if "intensity" in las.point_format.dimension_names:
        intensity = _intensity_if_varies(np.asarray(las.intensity))
    return Cloud(xyz=xyz, intensity=intensity)


# PLY scalar-type name → numpy base type code (endianness is prefixed per file).
_PLY_TYPES = {
    "char": "i1", "int8": "i1",
    "uchar": "u1", "uint8": "u1",
    "short": "i2", "int16": "i2",
    "ushort": "u2", "uint16": "u2",
    "int": "i4", "int32": "i4",
    "uint": "u4", "uint32": "u4",
    "float": "f4", "float32": "f4",
    "double": "f8", "float64": "f8",
}


def _np_type(ply_type: str) -> str:
    try:
        return _PLY_TYPES[ply_type]
    except KeyError:
        raise ValueError(f"unsupported PLY property type: {ply_type!r}") from None


def _read_ply(data: bytes) -> Cloud:
    """Decode ascii or binary PLY bytes into a :class:`Cloud` (numpy only).

    Only the ``vertex`` element is read — its ``x``/``y``/``z`` become the point
    positions and an ``intensity`` property (if present and varying) rides along
    for the LAS export. Faces and any other elements are ignored; this app
    denoises a point set, so a mesh's connectivity is irrelevant. Handles
    ``ascii``, ``binary_little_endian`` and ``binary_big_endian`` PLY 1.0.
    """
    header_text, body = _split_ply_header(data)
    fmt, elements = _parse_ply_header(header_text)

    vertex = next((e for e in elements if e["name"] == "vertex"), None)
    if vertex is None:
        raise ValueError("PLY file has no 'vertex' element")
    if any(p["kind"] == "list" for p in vertex["props"]):
        raise ValueError("PLY 'vertex' element has list properties, which are unsupported")

    cols = _read_ply_vertex(body, fmt, elements, vertex)  # lower(name) -> (N,) array
    missing = [ax for ax in ("x", "y", "z") if ax not in cols]
    if missing:
        raise ValueError(f"PLY 'vertex' element is missing coordinate(s): {', '.join(missing)}")

    xyz = np.column_stack([cols["x"], cols["y"], cols["z"]]).astype(np.float64)
    if xyz.shape[0] == 0:
        raise ValueError("point cloud is empty")

    intensity = _intensity_if_varies(cols.get("intensity", cols.get("scalar_intensity")))
    return Cloud(xyz=xyz, intensity=intensity)


def _split_ply_header(data: bytes) -> tuple[str, bytes]:
    """Split PLY bytes into (header text, body bytes) at the ``end_header`` line."""
    marker = data.find(b"end_header")
    if marker < 0:
        raise ValueError("not a valid PLY file: 'end_header' not found")
    nl = data.find(b"\n", marker)
    if nl < 0:
        raise ValueError("malformed PLY header: no newline after 'end_header'")
    return data[:marker].decode("ascii", "replace"), data[nl + 1:]


def _parse_ply_header(header_text: str) -> tuple[str, list[dict]]:
    """Parse the PLY header into (format, elements). Each element is
    ``{"name", "count", "props"}``; each prop is a scalar ``{kind,type,name}``
    or a list ``{kind,count_type,type,name}``."""
    fmt: str | None = None
    elements: list[dict] = []
    cur: dict | None = None
    for raw in header_text.splitlines():
        parts = raw.strip().split()
        if not parts or parts[0] in ("ply", "comment", "obj_info"):
            continue
        kw = parts[0]
        if kw == "format":
            fmt = parts[1]
        elif kw == "element":
            cur = {"name": parts[1], "count": int(parts[2]), "props": []}
            elements.append(cur)
        elif kw == "property" and cur is not None:
            if parts[1] == "list":  # property list <count_type> <item_type> <name>
                cur["props"].append({"kind": "list", "count_type": parts[2],
                                     "type": parts[3], "name": parts[4]})
            else:  # property <type> <name>
                cur["props"].append({"kind": "scalar", "type": parts[1], "name": parts[2]})
    if fmt is None:
        raise ValueError("PLY header has no 'format' line")
    if fmt not in ("ascii", "binary_little_endian", "binary_big_endian"):
        raise ValueError(f"unsupported PLY format: {fmt}")
    return fmt, elements


def _read_ply_vertex(body: bytes, fmt: str, elements: list[dict], vertex: dict) -> dict:
    """Read the ``vertex`` element's columns → ``{lower(prop name): (N,) array}``.

    Elements before ``vertex`` are skipped; they must be scalar-only so their
    on-disk size is known without parsing (faces come *after* vertices in every
    real exporter, so this holds in practice)."""
    if fmt == "ascii":
        tokens = body.decode("ascii", "replace").split()
        pos = 0
        for e in elements:
            width = len(e["props"])
            if e is vertex:
                need = e["count"] * width
                vals = np.array(tokens[pos:pos + need], dtype=np.float64)
                if vals.size != need:
                    raise ValueError("PLY body is truncated (not enough vertex values)")
                vals = vals.reshape(e["count"], width)
                return {p["name"].lower(): vals[:, j] for j, p in enumerate(e["props"])}
            if any(p["kind"] == "list" for p in e["props"]):
                raise ValueError("PLY has a list-property element before 'vertex', which is unsupported")
            pos += e["count"] * width
        raise ValueError("PLY 'vertex' element not found in body")  # unreachable: vertex is in elements

    prefix = ">" if fmt == "binary_big_endian" else "<"
    offset = 0
    for e in elements:
        dtype = np.dtype([(p["name"], prefix + _np_type(p["type"])) for p in e["props"]])
        if e is vertex:
            try:
                arr = np.frombuffer(body, dtype=dtype, count=e["count"], offset=offset)
            except ValueError as exc:
                raise ValueError(f"PLY body is truncated or malformed: {exc}") from exc
            return {p["name"].lower(): arr[p["name"]] for p in e["props"]}
        if any(p["kind"] == "list" for p in e["props"]):
            raise ValueError("PLY has a list-property element before 'vertex', which is unsupported")
        offset += e["count"] * dtype.itemsize
    raise ValueError("PLY 'vertex' element not found in body")  # unreachable


def _build_las(xyz: np.ndarray, intensity: np.ndarray | None = None):
    """Assemble a laspy ``LasData`` (point format 3) for an XYZ(+intensity) cloud.

    Offsets are set to the cloud's min corner and the scale to 1 mm, so the
    stored integers stay small while decoded coordinates round-trip to
    millimetre precision.
    """
    import laspy

    header = laspy.LasHeader(point_format=3, version="1.2")
    header.offsets = xyz.min(axis=0) if len(xyz) else [0.0, 0.0, 0.0]
    header.scales = [0.001, 0.001, 0.001]
    las = laspy.LasData(header)
    if len(xyz):
        las.x, las.y, las.z = xyz[:, 0], xyz[:, 1], xyz[:, 2]
        if intensity is not None and len(intensity) == len(xyz):
            las.intensity = intensity.astype(np.uint16)
    return las


def write_las(
    path: str | Path, xyz: np.ndarray, intensity: np.ndarray | None = None
) -> Path:
    """Write an XYZ(+intensity) cloud to a LAS 1.2 file (point format 3)."""
    path = Path(path)
    _build_las(xyz, intensity).write(str(path))
    return path


def las_bytes(xyz: np.ndarray, intensity: np.ndarray | None = None) -> bytes:
    """Serialise an XYZ(+intensity) cloud to in-memory LAS bytes (for HTTP)."""
    buf = io.BytesIO()
    _build_las(xyz, intensity).write(buf)
    return buf.getvalue()
