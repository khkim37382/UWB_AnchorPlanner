"""MaterialProfile and MaterialLibrary schemas.

Values are seeded from the simulator's environment.py at
/Users/kyuhyunkim/simulator/environment.py — the simulator is the physics
ground truth for the planner.
"""
from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

ReflectionRisk = Literal["low", "medium", "high"]


class MaterialProfile(BaseModel):
    """One row of the material library.

    nlos_excess_loss_db: extra one-way attenuation when a ray transmits
        through this material (NLOS path). Sourced from the simulator's
        Material.excess_loss_db.
    reflection_coeff: amplitude reflection coefficient |Γ|. Higher → stronger
        specular reflection → more multipath bias.
    blocks_los: if True, the material is treated as a full LOS blocker in
        visibility tests (LOS-mode rejects any path crossing it). Materials
        that merely attenuate (drywall, wood, glass) keep this False.
    nlos_bias_mean_m / nlos_bias_sigma_m: distributional parameters for the
        positive range bias the CRLB inner loop adds whenever a path crosses
        this material. Captures the dominant real-world UWB error mode.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    nlos_excess_loss_db: float = Field(ge=0.0)
    reflection_coeff: float = Field(ge=0.0, le=1.0)
    blocks_los: bool
    reflection_risk: ReflectionRisk
    nlos_bias_mean_m: float = Field(ge=0.0)
    nlos_bias_sigma_m: float = Field(ge=0.0)


class MaterialLibrary(BaseModel):
    """Versioned collection of MaterialProfile rows."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = 1
    materials: list[MaterialProfile]

    @model_validator(mode="after")
    def _unique_ids(self) -> "MaterialLibrary":
        ids = [m.id for m in self.materials]
        dupes = {x for x in ids if ids.count(x) > 1}
        if dupes:
            raise ValueError(f"duplicate material ids: {sorted(dupes)}")
        return self

    def by_id(self, material_id: str) -> MaterialProfile:
        for m in self.materials:
            if m.id == material_id:
                return m
        raise KeyError(f"material_id not in library: {material_id!r}")

    def has(self, material_id: str) -> bool:
        return any(m.id == material_id for m in self.materials)

    def ids(self) -> list[str]:
        return [m.id for m in self.materials]


_DEFAULT_LIBRARY_PATH = (
    Path(__file__).resolve().parent.parent / "libraries" / "materials.yaml"
)


def load_material_library(path: Path | str | None = None) -> MaterialLibrary:
    """Load and validate a MaterialLibrary from a YAML file.

    Defaults to the library shipped with anchorplan.
    """
    yaml_path = Path(path) if path is not None else _DEFAULT_LIBRARY_PATH
    with yaml_path.open("r") as f:
        data = yaml.safe_load(f)
    return MaterialLibrary.model_validate(data)
