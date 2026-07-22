"""Range-noise model used by the CRLB inner loop.

    σ_range = √(σ_thermal² + σ_calibration² + σ_floor²) + bias_mean

where
    σ_thermal     comes from the ToA Cramér-Rao bound (SNR + bandwidth)
    σ_calibration is the HardwareProfile's per-anchor antenna-delay residual
    σ_floor       is the HardwareProfile's lower bound
    bias_mean     is the sum of MaterialProfile.nlos_bias_mean_m for every
                  material the ray crosses (always positive — first-path
                  detection picks a reflection that arrives late)

The bias is reported as a separate scalar so the CRLB can use σ for the
variance term and add the bias to the worst-case error metric (worst-case
must account for bias; p-th percentile uses σ).

Calibrated to roughly 3 cm σ at SNR=20 dB and BW=500 MHz, matching the
DW3000 datasheet — see simulator/measurement.py:snr_to_sigma_toa.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from anchorplan.physics.link import C_M_S, LinkState
from anchorplan.schema.hardware import HardwareProfile
from anchorplan.schema.material import MaterialLibrary

K_TOA = 0.5  # CRLB ToA constant — matches simulator/measurement.py


@dataclass
class RangeNoise:
    sigma_m: float  # 1-σ range noise (combined thermal + calibration + floor)
    bias_mean_m: float  # positive mean range bias from NLOS multipath
    bias_sigma_m: float  # 1-σ spread of the NLOS bias
    detectable: bool  # convenience: did the link survive detection?


def sigma_toa_from_snr(snr_db: float, bandwidth_hz: float) -> float:
    """ToA Cramér-Rao bound: σ_toa ≈ K / (B · √SNR_lin), seconds.

    Returns +∞ for snr_db = -∞, i.e. an undetectable link.
    """
    snr_lin = 10.0 ** (snr_db / 10.0)
    snr_lin = max(snr_lin, 1e-12)
    return K_TOA / (bandwidth_hz * np.sqrt(snr_lin))


def sigma_range(
    link: LinkState,
    hardware: HardwareProfile,
    materials_lib: MaterialLibrary,
) -> RangeNoise:
    """Per-link σ_range from a LinkState.

    Returns a RangeNoise with `detectable=False` (and a placeholder ∞ sigma)
    if the link is below the detection threshold or hard-blocked.
    """
    if not link.detectable:
        return RangeNoise(
            sigma_m=float("inf"), bias_mean_m=0.0, bias_sigma_m=0.0, detectable=False
        )

    # Thermal CRLB
    sigma_toa = sigma_toa_from_snr(link.snr_db, hardware.bandwidth_hz)
    sigma_thermal = sigma_toa * C_M_S

    # Combine in quadrature with calibration residual and a floor
    sigma = float(
        np.sqrt(
            sigma_thermal**2
            + hardware.calibration_residual_m**2
            + hardware.range_sigma_floor_m**2
        )
    )

    # NLOS multipath bias — first-path detection picks a reflection
    bias_mean = 0.0
    bias_var = 0.0
    for mat_id in link.materials_crossed:
        mat = materials_lib.by_id(mat_id)
        bias_mean += mat.nlos_bias_mean_m
        bias_var += mat.nlos_bias_sigma_m**2
    bias_sigma = float(np.sqrt(bias_var))

    return RangeNoise(
        sigma_m=sigma,
        bias_mean_m=bias_mean,
        bias_sigma_m=bias_sigma,
        detectable=True,
    )
