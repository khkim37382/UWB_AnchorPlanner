"""Auto-scale from dimension annotations the vision model read off the
drawing.

Every dimension annotation gives an independent estimate of meters-per-
pixel: parse the printed text to meters, divide by the pixel length the
annotation spans. Real drawings carry many dimensions, so we take the
median and reject outliers (a misread digit or a mislocated endpoint
shows up as a wild ratio). The result replaces the manual scale-line
click — the single most error-prone setup step.

Text parsing handles the formats that actually appear on plans:
  - feet-inches:  48'-0"   12'6"   48'   30 ft
  - meters:       36.5 m   36,5m   12 m
  - centimeters:  450 cm
  - millimeters:  12500 mm, and bare integers >= 1000 (metric drawings
    dimension in mm with no unit suffix; "12 500" style spaces allowed)
  - bare decimals < 100 are treated as meters (e.g. "36.5")
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from anchorplan.cv.vision_detect import VisionDimension

_FT_PER_M = 3.280839895
_IN_PER_M = 39.37007874


def parse_dimension_text(text: str) -> float | None:
    """Parse a printed dimension string into meters. None if unparseable
    or ambiguous. Never guesses on ambiguous input — a wrong scale
    silently corrupts every downstream meter."""
    t = text.strip().lower()
    if not t:
        return None
    # Normalize unicode primes/quotes and strip surrounding noise.
    t = (
        t.replace("′", "'")
        .replace("″", '"')
        .replace("”", '"')
        .replace("’", "'")
    )
    t = re.sub(r"[~≈±]", "", t).strip()

    # feet-inches: 48'-0", 12'6", 48', 6'-3 1/2"
    m = re.match(
        r"^(\d+)\s*'\s*[-–]?\s*(?:(\d+)(?:\s+(\d+)/(\d+))?\s*\"?)?$", t
    )
    if m:
        feet = int(m.group(1))
        inches = int(m.group(2)) if m.group(2) else 0
        if m.group(3) and m.group(4) and int(m.group(4)) != 0:
            inches += int(m.group(3)) / int(m.group(4))
        return feet / _FT_PER_M + inches / _IN_PER_M

    # inches only: 36"
    m = re.match(r"^(\d+(?:\.\d+)?)\s*\"$", t)
    if m:
        return float(m.group(1)) / _IN_PER_M

    # explicit unit suffix: 36.5 m / 450 cm / 12500 mm / 30 ft / 30 feet
    m = re.match(
        r"^(\d{1,3}(?:[ ,]\d{3})*|\d+)(?:[.,](\d+))?\s*(mm|cm|m|ft|feet|')$", t
    )
    if m:
        whole = re.sub(r"[ ,]", "", m.group(1))
        frac = m.group(2) or ""
        value = float(f"{whole}.{frac}" if frac else whole)
        unit = m.group(3)
        if unit == "mm":
            return value / 1000.0
        if unit == "cm":
            return value / 100.0
        if unit == "m":
            return value
        return value / _FT_PER_M  # ft / feet / '

    # bare number: metric drawings dimension in mm without a suffix.
    m = re.match(r"^(\d{1,3}(?:[ ,]\d{3})*|\d+)(?:[.,](\d+))?$", t)
    if m:
        whole = re.sub(r"[ ,]", "", m.group(1))
        frac = m.group(2) or ""
        value = float(f"{whole}.{frac}" if frac else whole)
        if frac and value < 100:
            return value  # "36.5" → meters
        if not frac and value >= 1000:
            return value / 1000.0  # "12500" → mm
        return None  # "48" alone: feet? meters? — refuse to guess

    return None


@dataclass
class ScaleCandidate:
    text: str
    meters: float
    px: float
    real_per_px: float
    p1: "object" = None  # Point2D endpoints of the dimension span —
    p2: "object" = None  # kept so the app can build a ScaleLine from one
    used: bool = True  # False once rejected as an outlier


@dataclass
class ScaleEstimate:
    real_per_px: float  # meters per source-image pixel (median of inliers)
    n_used: int
    n_rejected: int
    spread_pct: float  # max |inlier - median| / median, in percent
    candidates: list[ScaleCandidate] = field(default_factory=list)

    @property
    def is_confident(self) -> bool:
        """Two+ agreeing dimensions within 10% is solid evidence; a single
        dimension is usable but worth a visual check."""
        return self.n_used >= 2 and self.spread_pct <= 10.0


def estimate_scale(
    dimensions: list[VisionDimension],
    *,
    min_px: float = 30.0,
    outlier_pct: float = 25.0,
) -> ScaleEstimate | None:
    """Estimate meters-per-source-pixel from dimension annotations.

    Candidates whose ratio differs from the median by more than
    `outlier_pct` percent are rejected (misread text or mislocated
    endpoints). Returns None when nothing parseable survives.
    """
    candidates: list[ScaleCandidate] = []
    for d in dimensions:
        meters = parse_dimension_text(d.text)
        if meters is None or meters <= 0:
            continue
        px = math.hypot(d.p2.x - d.p1.x, d.p2.y - d.p1.y)
        if px < min_px:
            continue
        candidates.append(
            ScaleCandidate(
                text=d.text, meters=meters, px=px, real_per_px=meters / px,
                p1=d.p1, p2=d.p2,
            )
        )
    if not candidates:
        return None

    ratios = sorted(c.real_per_px for c in candidates)
    median = ratios[len(ratios) // 2]
    if len(ratios) % 2 == 0:
        median = (ratios[len(ratios) // 2 - 1] + ratios[len(ratios) // 2]) / 2.0

    for c in candidates:
        c.used = abs(c.real_per_px - median) / median * 100.0 <= outlier_pct
    inliers = [c for c in candidates if c.used]
    if not inliers:  # pathological spread — trust the single median point
        nearest = min(candidates, key=lambda c: abs(c.real_per_px - median))
        nearest.used = True
        inliers = [nearest]

    in_ratios = sorted(c.real_per_px for c in inliers)
    final = in_ratios[len(in_ratios) // 2]
    if len(in_ratios) % 2 == 0:
        final = (in_ratios[len(in_ratios) // 2 - 1] + in_ratios[len(in_ratios) // 2]) / 2.0

    spread = max(
        (abs(c.real_per_px - final) / final * 100.0 for c in inliers), default=0.0
    )
    return ScaleEstimate(
        real_per_px=final,
        n_used=len(inliers),
        n_rejected=len(candidates) - len(inliers),
        spread_pct=spread,
        candidates=candidates,
    )
