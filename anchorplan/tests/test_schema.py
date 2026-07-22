"""SiteModel / HardwareProfile / MaterialProfile / CostModel schema tests."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from anchorplan.schema import (
    SCHEMA_VERSION,
    AccuracyTarget,
    Constraints,
    CostModel,
    HardwareProfile,
    MaterialLibrary,
    Point2D,
    Scenario,
    SiteModel,
    Wall,
    load_hardware_profile,
    load_material_library,
)


# ---------- MaterialLibrary ----------


def test_material_library_loads():
    lib = load_material_library()
    assert lib.schema_version == 1
    assert {m.id for m in lib.materials} >= {
        "drywall",
        "wood",
        "glass",
        "concrete",
        "metal",
        "default",
    }
    assert lib.by_id("concrete").blocks_los is True
    assert lib.by_id("drywall").blocks_los is False


def test_material_library_rejects_duplicate_ids():
    with pytest.raises(ValidationError):
        MaterialLibrary.model_validate(
            {
                "schema_version": 1,
                "materials": [
                    {
                        "id": "dup",
                        "display_name": "A",
                        "nlos_excess_loss_db": 5,
                        "reflection_coeff": 0.3,
                        "blocks_los": False,
                        "reflection_risk": "low",
                        "nlos_bias_mean_m": 0.05,
                        "nlos_bias_sigma_m": 0.02,
                    },
                    {
                        "id": "dup",
                        "display_name": "B",
                        "nlos_excess_loss_db": 5,
                        "reflection_coeff": 0.3,
                        "blocks_los": False,
                        "reflection_risk": "low",
                        "nlos_bias_mean_m": 0.05,
                        "nlos_bias_sigma_m": 0.02,
                    },
                ],
            }
        )


# ---------- HardwareProfile ----------


def test_hardware_profile_dwm3000_loads():
    p = load_hardware_profile("dwm3000")
    assert p.id == "dwm3000"
    assert p.center_frequency_hz == 6.5e9
    assert p.bandwidth_hz == 5.0e8
    assert p.tx_power_dbm == pytest.approx(-14.3)
    assert p.default_anchor_height_m > 0
    assert p.default_tag_height_m > 0


def test_hardware_profile_missing_id_raises():
    with pytest.raises(FileNotFoundError):
        load_hardware_profile("nonexistent_profile_xyz")


# ---------- CostModel ----------


def test_cost_model_defaults():
    c = CostModel()
    assert c.currency == "USD"
    assert c.hardware_unit_cost["dwm3000"] >= 0
    assert "wall" in c.mount_labor_cost_by_type
    assert c.manual_preference_bonus >= 0


@pytest.mark.parametrize("bad", ["usd", "US", "USDA", "12A", ""])
def test_cost_model_rejects_bad_currency(bad: str):
    with pytest.raises(ValidationError):
        CostModel(currency=bad)


def test_cost_model_rejects_negative_costs():
    with pytest.raises(ValidationError):
        CostModel(hardware_unit_cost={"dwm3000": -5.0})
    with pytest.raises(ValidationError):
        CostModel(mount_labor_cost_by_type={"wall": -1.0})
    with pytest.raises(ValidationError):
        CostModel(manual_preference_bonus=-1.0)


def test_cost_model_rejects_unknown_mount_type():
    with pytest.raises(ValidationError):
        CostModel(mount_labor_cost_by_type={"not_a_mount_type": 50.0})


# ---------- Constraints ----------


def test_constraints_disjoint():
    Constraints(forced_candidate_ids=["a"], banned_candidate_ids=["b"])  # OK


def test_constraints_forced_banned_overlap_rejected():
    with pytest.raises(ValidationError):
        Constraints(forced_candidate_ids=["a", "b"], banned_candidate_ids=["b", "c"])


# ---------- Settings ----------


def test_accuracy_target_range_validation():
    with pytest.raises(ValidationError):
        AccuracyTarget(percentile=110, threshold_m=0.5, required_area_pct=90)
    with pytest.raises(ValidationError):
        AccuracyTarget(percentile=90, threshold_m=-0.1, required_area_pct=90)
    with pytest.raises(ValidationError):
        AccuracyTarget(percentile=90, threshold_m=0.5, required_area_pct=0)


def test_settings_required_los_le_detectable():
    from anchorplan.schema.site import Settings

    Settings(required_detectable=4, required_los=3)  # OK
    with pytest.raises(ValidationError):
        Settings(required_detectable=3, required_los=4)


def test_settings_requires_at_least_one_accuracy_target():
    from anchorplan.schema.site import Settings

    with pytest.raises(ValidationError):
        Settings(accuracy_targets=[])


# ---------- SiteModel ----------


def test_site_model_unknown_schema_version_rejected(full_site):
    payload = full_site.model_dump()
    payload["schema_version"] = SCHEMA_VERSION + 1
    with pytest.raises(ValidationError):
        SiteModel.model_validate(payload)


def test_site_model_json_round_trip(full_site):
    encoded = full_site.model_dump_json()
    decoded = SiteModel.model_validate_json(encoded)
    assert decoded.model_dump() == full_site.model_dump()


def test_site_model_duplicate_ids_rejected(minimal_site):
    bad = minimal_site.model_copy(
        update={
            "walls": [
                Wall(id="dup", p1=Point2D(x=0, y=0), p2=Point2D(x=1, y=0)),
                Wall(id="dup", p1=Point2D(x=1, y=0), p2=Point2D(x=2, y=0)),
            ]
        }
    )
    with pytest.raises(ValidationError):
        SiteModel.model_validate(bad.model_dump())


def test_site_model_active_scenario_must_resolve(minimal_site):
    bad = minimal_site.model_copy(update={"active_scenario_id": "ghost"})
    with pytest.raises(ValidationError):
        SiteModel.model_validate(bad.model_dump())


def test_site_model_scenario_cap_enforced(minimal_site):
    scenarios = [
        Scenario(id=f"s{i}", label=f"s{i}", created_at_iso="2026-06-10T00:00:00Z")
        for i in range(minimal_site.settings.max_saved_scenarios_per_project + 1)
    ]
    bad = minimal_site.model_copy(update={"scenarios": scenarios})
    with pytest.raises(ValidationError):
        SiteModel.model_validate(bad.model_dump())


def test_site_model_parent_scenario_must_resolve(minimal_site):
    s = Scenario(
        id="child",
        label="child",
        created_at_iso="2026-06-10T00:00:00Z",
        parent_scenario_id="ghost_parent",
    )
    bad = minimal_site.model_copy(update={"scenarios": [s]})
    with pytest.raises(ValidationError):
        SiteModel.model_validate(bad.model_dump())


def test_site_model_polygon_needs_three_distinct_vertices(minimal_site):
    from anchorplan.schema import TrackingZone

    with pytest.raises(ValidationError):
        TrackingZone(
            id="bad",
            polygon=[Point2D(x=0, y=0), Point2D(x=1, y=1)],
            mount_height_default_m=3.0,
        )
    with pytest.raises(ValidationError):
        TrackingZone(
            id="bad",
            polygon=[Point2D(x=0, y=0), Point2D(x=0, y=0), Point2D(x=0, y=0)],
            mount_height_default_m=3.0,
        )
