"""Physics layer wrapping the simulator for the CRLB inner loop.

Importing this package adds /Users/kyuhyunkim/simulator to sys.path so the
simulator's antenna registry is reachable. See _sim_bridge.py.
"""

from anchorplan.physics.crlb import (
    PositionBound,
    error_at_percentile,
    position_crlb_2d,
)
from anchorplan.physics.link import (
    C_M_S,
    DEFAULT_BODY_LOSS_MAX_DB,
    LinkState,
    body_shadow_db,
    body_shadow_orientation_averaged_db,
    compute_link_state,
    free_space_path_loss_db,
    traverse_path,
)
from anchorplan.physics.sigma import RangeNoise, sigma_range, sigma_toa_from_snr

__all__ = [
    "C_M_S",
    "DEFAULT_BODY_LOSS_MAX_DB",
    "LinkState",
    "PositionBound",
    "RangeNoise",
    "body_shadow_db",
    "body_shadow_orientation_averaged_db",
    "compute_link_state",
    "error_at_percentile",
    "free_space_path_loss_db",
    "position_crlb_2d",
    "sigma_range",
    "sigma_toa_from_snr",
    "traverse_path",
]
