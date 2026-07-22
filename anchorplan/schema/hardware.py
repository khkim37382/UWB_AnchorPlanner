"""HardwareProfile schema.

A HardwareProfile bundles all UWB-radio constants the physics layer needs.
v1 ships the DWM3000 profile (libraries/hardware/dwm3000.yaml); the structure
exists so v2 can swap profiles per project (or per candidate) without
refactoring the optimizer or simulator wrappers.

Values seeded from simulator/link.py — keep that file as the source of truth
when revising radio constants.
"""
from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

AntennaOrientation = Literal[
    "wall_horizontal", "ceiling_downward", "pole_omni", "manual"
]


class HardwareProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    display_name: str = Field(min_length=1)

    # Radio chain
    center_frequency_hz: float = Field(gt=0)
    bandwidth_hz: float = Field(gt=0)
    tx_power_dbm: float
    noise_floor_dbm: float
    processing_gain_db: float = Field(ge=0)
    detection_threshold_snr_db: float

    # Geometry defaults (2.5D model)
    default_anchor_height_m: float = Field(gt=0)
    default_tag_height_m: float = Field(gt=0)
    max_range_m: float = Field(gt=0)

    # Antenna
    antenna_pattern_id: str = Field(min_length=1)
    antenna_orientation_default: AntennaOrientation

    # Error floors
    calibration_residual_m: float = Field(ge=0)
    range_sigma_floor_m: float = Field(ge=0)


_HARDWARE_DIR = Path(__file__).resolve().parent.parent / "libraries" / "hardware"


def load_hardware_profile(
    profile_id: str = "dwm3000", path: Path | str | None = None
) -> HardwareProfile:
    """Load a HardwareProfile YAML by id (or explicit path)."""
    if path is not None:
        yaml_path = Path(path)
    else:
        yaml_path = _HARDWARE_DIR / f"{profile_id}.yaml"
    if not yaml_path.exists():
        raise FileNotFoundError(f"hardware profile not found: {yaml_path}")
    with yaml_path.open("r") as f:
        data = yaml.safe_load(f)
    return HardwareProfile.model_validate(data)
