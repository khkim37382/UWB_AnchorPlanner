"""CostModel — first-class, versioned cost configuration.

v1 has three components only:

    cost(selected) = sum_over_a (
        hardware_unit_cost[a.hardware_profile_id]
      + mount_labor_cost_by_type[a.mount_type]
      - (manual_preference_bonus if a is a user-preferred candidate else 0)
    )

CostModel is versioned independently of SiteModel so future factors
(cable/PoE, per-zone overrides, currency conversion) can ship without a
SiteModel migration. v1 stores raw numeric values with an explicit
`currency` field — no live conversion.
"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

MountType = Literal["wall", "ceiling", "column", "rack", "manual"]

_ISO_4217_RE = re.compile(r"^[A-Z]{3}$")


class CostModel(BaseModel):
    """Per-project install-cost configuration.

    `currency` is a 3-letter ISO 4217 code (USD, EUR, GBP, …). v1 does not
    convert — reports just show the code alongside the totals.

    `hardware_unit_cost` is keyed by HardwareProfile.id. v1 ships with only
    `dwm3000`, but the map shape allows mixed-hardware projects later.

    `mount_labor_cost_by_type` is keyed by MountType. Missing keys default to
    0 at evaluate time (handled by the optimizer, not the schema).

    `manual_preference_bonus` is a non-negative amount subtracted from the
    cost of any candidate the user marked as `preferred`. Use 0 to disable.
    """

    model_config = ConfigDict(extra="forbid")

    schema_version: int = 1
    currency: str = Field(default="USD", description="ISO 4217 currency code")

    hardware_unit_cost: dict[str, float] = Field(
        default_factory=lambda: {"dwm3000": 45.00}
    )
    mount_labor_cost_by_type: dict[MountType, float] = Field(
        default_factory=lambda: {
            "wall": 80.00,
            "ceiling": 120.00,
            "column": 100.00,
            "rack": 100.00,
            "manual": 0.00,
        }
    )
    manual_preference_bonus: float = Field(default=25.00, ge=0.0)

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, v: str) -> str:
        if not _ISO_4217_RE.match(v):
            raise ValueError(
                f"currency must be a 3-letter uppercase ISO 4217 code, got {v!r}"
            )
        return v

    @field_validator("hardware_unit_cost", "mount_labor_cost_by_type")
    @classmethod
    def _nonneg_values(cls, v: dict[str, float]) -> dict[str, float]:
        for key, amount in v.items():
            if amount < 0:
                raise ValueError(f"cost value for {key!r} must be >= 0, got {amount}")
        return v

    def cost_of(
        self,
        mount_type: MountType,
        hardware_profile_id: str,
        preferred: bool = False,
    ) -> float:
        """Total install cost of one anchor at this mount_type / hardware.

        Missing keys default to 0 (a candidate referencing an unconfigured
        hardware profile contributes only the labor cost, etc.). Preferred
        manual candidates have `manual_preference_bonus` subtracted (i.e. the
        optimizer prefers them).
        """
        hw = self.hardware_unit_cost.get(hardware_profile_id, 0.0)
        labor = self.mount_labor_cost_by_type.get(mount_type, 0.0)
        bonus = self.manual_preference_bonus if preferred else 0.0
        return hw + labor - bonus
