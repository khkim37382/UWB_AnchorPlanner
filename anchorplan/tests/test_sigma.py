"""σ_range model tests."""
from __future__ import annotations

import math

import pytest

from anchorplan.physics import (
    LinkState,
    RangeNoise,
    sigma_range,
    sigma_toa_from_snr,
)
from anchorplan.physics.link import C_M_S
from anchorplan.schema import load_hardware_profile, load_material_library


@pytest.fixture
def hardware():
    return load_hardware_profile()


@pytest.fixture
def materials():
    return load_material_library()


def _detect_link(snr_db: float, materials_crossed: list[str] | None = None) -> LinkState:
    """Build a synthetic detectable LinkState for sigma_range tests."""
    return LinkState(
        distance_m=10.0,
        los_clear=not materials_crossed,
        hard_blocked=False,
        detectable=True,
        snr_db=snr_db,
        pr_dbm=-80.0,
        free_space_loss_db=60.0,
        nlos_excess_db=0.0,
        body_shadow_db=0.0,
        materials_crossed=materials_crossed or [],
        blockers_count=len(materials_crossed or []),
    )


def test_sigma_toa_matches_simulator_calibration(hardware):
    """σ_toa formula calibrated to ~3 cm range sigma at SNR=20 dB, BW=500 MHz."""
    s_toa = sigma_toa_from_snr(20.0, hardware.bandwidth_hz)
    s_range = s_toa * C_M_S
    assert s_range == pytest.approx(0.03162, abs=2e-3)


def test_sigma_range_monotonic_in_snr(hardware, materials):
    """Higher SNR ⇒ smaller σ_range (until calibration floor dominates)."""
    sigmas = []
    for snr in [-3, 0, 5, 10, 15, 20, 25, 30]:
        rn = sigma_range(_detect_link(snr), hardware, materials)
        sigmas.append(rn.sigma_m)
    for prev, cur in zip(sigmas[:-1], sigmas[1:]):
        assert cur <= prev + 1e-12, f"non-monotone in SNR: {sigmas}"


def test_sigma_range_calibration_floor(hardware, materials):
    """At very high SNR, σ_range floors at √(cal_residual² + sigma_floor²)."""
    rn = sigma_range(_detect_link(80.0), hardware, materials)
    floor = math.sqrt(
        hardware.calibration_residual_m**2 + hardware.range_sigma_floor_m**2
    )
    assert rn.sigma_m == pytest.approx(floor, abs=1e-3)


def test_sigma_range_nlos_bias_aggregates(hardware, materials):
    """Crossing two materials aggregates their bias means and variances."""
    rn = sigma_range(
        _detect_link(15.0, materials_crossed=["drywall", "concrete"]),
        hardware,
        materials,
    )
    drywall = materials.by_id("drywall")
    concrete = materials.by_id("concrete")
    assert rn.bias_mean_m == pytest.approx(
        drywall.nlos_bias_mean_m + concrete.nlos_bias_mean_m
    )
    assert rn.bias_sigma_m == pytest.approx(
        math.sqrt(drywall.nlos_bias_sigma_m**2 + concrete.nlos_bias_sigma_m**2)
    )


def test_sigma_range_undetectable_link(hardware, materials):
    rn = sigma_range(
        LinkState(
            distance_m=10.0,
            los_clear=True,
            hard_blocked=False,
            detectable=False,
            snr_db=-30.0,
            pr_dbm=-100.0,
            free_space_loss_db=60.0,
            nlos_excess_db=0.0,
            body_shadow_db=0.0,
        ),
        hardware,
        materials,
    )
    assert not rn.detectable
    assert math.isinf(rn.sigma_m)


def test_returns_range_noise_dataclass(hardware, materials):
    rn = sigma_range(_detect_link(15.0), hardware, materials)
    assert isinstance(rn, RangeNoise)
