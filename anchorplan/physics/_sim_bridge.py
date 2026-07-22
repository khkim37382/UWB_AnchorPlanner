"""Bridge to the UWB simulator at /Users/kyuhyunkim/simulator.

The planner reuses the simulator's antenna patterns (digitized DWM3000 data
plus the synthetic and isotropic patterns) and a few constants. Everything
else is reimplemented in the planner so it consumes SiteModel/HardwareProfile
types directly.

If the simulator path changes, override with the ANCHORPLAN_SIMULATOR_PATH
environment variable.

This module must be imported before any code that calls into the simulator.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

_DEFAULT_SIM_PATH = Path("/Users/kyuhyunkim/simulator")
_ENV_VAR = "ANCHORPLAN_SIMULATOR_PATH"


def _resolve_simulator_path() -> Path:
    override = os.environ.get(_ENV_VAR)
    if override:
        return Path(override)
    return _DEFAULT_SIM_PATH


_SIM_PATH = _resolve_simulator_path()
if not _SIM_PATH.exists():
    raise ImportError(
        f"simulator not found at {_SIM_PATH}. "
        f"Set ${_ENV_VAR} to the simulator directory."
    )

_sim_path_str = str(_SIM_PATH)
if _sim_path_str not in sys.path:
    sys.path.insert(0, _sim_path_str)


# Re-export the antenna registry so callers don't import 'antenna' globally.
import antenna as _sim_antenna  # noqa: E402

AntennaPattern = _sim_antenna.AntennaPattern

# Planner-side aliases for antenna ids — keeps the SiteModel free of simulator
# implementation names.
_ANTENNA_ALIASES = {
    "omnidirectional": "isotropic",
    "omni": "isotropic",
}


def get_antenna_pattern(name: str) -> "AntennaPattern":
    return _sim_antenna.get(_ANTENNA_ALIASES.get(name, name))


def simulator_path() -> Path:
    return _SIM_PATH
