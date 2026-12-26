"""Every enabled register has one group and one category (requirement-12, design_decision-1)."""

from __future__ import annotations

import hashlib
import json

import pytest

from genesis_wp import register_category, register_concerns, register_group, register_role
from genesis_wp.const import MODEL_NAMES, MODEL_STIEBEL_WPE_I_071, REGISTERS
from genesis_wp.groups import (
    CATEGORIES, GROUP_CATEGORY, GROUPS, REGISTER_CATEGORIES, REGISTER_GROUPS, ROLE_ALARM, ROLE_MEASUREMENT, ROLE_SETTING, ROLES,
)

pytestmark = pytest.mark.unit


# DHF-REQ: genesis-wp/requirement-12  DHF-TEST: genesis-wp/ac-35
@pytest.mark.parametrize("kind", list(MODEL_NAMES))
def test_every_enabled_register_has_one_group_and_category(kind):
    enabled = [name for name, meta in REGISTERS.items() if meta[kind]]
    for name in enabled:
        assert register_group(name) in GROUPS, name
        assert register_category(name) in CATEGORIES, name
    if kind == MODEL_STIEBEL_WPE_I_071:
        assert len(enabled) == 268


def test_group_table_names_only_known_registers_and_groups():
    assert set(REGISTER_GROUPS) <= set(REGISTERS)
    assert set(REGISTER_GROUPS.values()) <= set(GROUP_CATEGORY)


# DHF-REQ: genesis-wp/requirement-12  DHF-TEST: genesis-wp/ac-36
def test_sg_ready_registers_share_the_power_consumption_control_group():
    for name in ("dinput_smart_grid_1", "dinput_smart_grid_2", "holding_power_consumption_control",
                 "holding_input_power_limit", "input_smart_grid_state"):
        assert REGISTERS[name][MODEL_STIEBEL_WPE_I_071], name
        assert register_group(name) == "power_consumption_control", name
    for name in ("input_current_power_output", "input_current_consumed_power", "holding_maximum_phase_current"):
        assert register_group(name) == "energy", name


# DHF-REQ: genesis-wp/requirement-12  DHF-TEST: genesis-wp/ac-37
def test_sensor_alarm_names_the_group_it_concerns():
    name = "dinput_mix_valve_1_supply_line_sensor_alarm"
    assert register_group(name) == "alarms"
    assert register_concerns(name) == "heating_circuit_2"


# DHF-REQ: genesis-wp/requirement-12  DHF-TEST: genesis-wp/ac-56
@pytest.mark.parametrize("name, category", [
    ("coil_enable_outdoor_temp_dependent_for_cooling_with_mixing_valve_1", "cooling"),  # Stiebel coil 37, code 5
    ("coil_enable_internal_brine_pump_to_start_when_cooling_is_active_for_mixing_valve_1", "cooling"),  # Thermia coil 38, code 5
    ("holding_set_point_for_supply_line_temp_passive_cooling_with_mixing_valve_1", "cooling"),  # Stiebel holding 302
    ("holding_set_point_minimum_outdoor_temp_when_cooling_is_permitted", "cooling"),  # Stiebel holding 303
    ("input_cooling_season_integral_value", "cooling"),  # Stiebel input 36
    ("dinput_mix_valve_1_supply_line_sensor_alarm", "additional_heating_circuits"),  # Stiebel DI 36, code 7
    ("holding_power_consumption_control", "controller"),  # Stiebel holding 124, no code
])
def test_category_is_the_row_reference_code(name, category):
    assert register_category(name) == category
    assert GROUP_CATEGORY[register_group(name)] != category  # the group alone would give another answer


def test_registers_without_a_genesis_17_row_fall_back_to_the_group():
    name = "coil_enable_mix_valve_2"  # legacy models only
    assert name not in REGISTER_CATEGORIES
    assert register_category(name) == GROUP_CATEGORY[register_group(name)]


def test_concerns_is_none_outside_alarms_and_for_controller_wide_alarms():
    assert register_concerns("input_buffer_tank_temperature") is None
    assert register_concerns("dinput_alarm_active_class_a") is None
    for name, group in REGISTER_GROUPS.items():
        concerned = register_concerns(name)
        assert concerned is None or concerned in GROUP_CATEGORY, name


# DHF-REQ: genesis-wp/requirement-18  DHF-TEST: genesis-wp/ac-61
@pytest.mark.parametrize("kind", list(MODEL_NAMES))
def test_every_enabled_register_has_a_role(kind):
    for name, meta in REGISTERS.items():
        if meta[kind]:
            assert register_role(name) in ROLES, name


@pytest.mark.parametrize("name, role", [
    ("dinput_mix_valve_1_supply_line_sensor_alarm", ROLE_ALARM),
    ("holding_comfort_wheel_setting", ROLE_SETTING),
    ("coil_enable_passive_cooling", ROLE_SETTING),
    ("input_system_supply_line_temperature", ROLE_MEASUREMENT),
    ("dinput_smart_grid_2", ROLE_MEASUREMENT),
])
def test_register_roles(name, role):
    assert register_role(name) == role


# Registers that serve the whole heating system, split from Stiebel §2.2 "Heizen / Heizkreis1" (requirement-55).
HEATING_SYSTEM = {
    "coil_enable_system_circulation_pump", "dinput_system_circulation_pump_control_signal",
    "dinput_heating_season_active", "holding_heating_season_stop_temperature",
    "input_selected_heat_curve", *(f"input_heat_curve_x_coordinate_{i}" for i in range(1, 8)),
    "input_calculated_heating_demand", "input_desired_gear_for_heating",
}
# sha256 of the sorted JSON {name: category} over every register, and {name: group} over every register
# outside HEATING_SYSTEM, taken on main at 0.4.2 before the split.
CATEGORIES_BEFORE = "817525672e0c2b02c36c7d8a42a0d68934f4a90597e0a6e109fce4dfd9157e0b"
OTHER_GROUPS_BEFORE = "0c542329c512ec3461b83d590a5464a1d68abf9a52d96ebf0b91288be4ee2c02"
# Registers renamed after the split (current name -> name at 0.4.2); the digests are taken under the old names.
RENAMED_SINCE = {"input_smart_grid_state": "input_comfort_mode"}  # change_request-83


def _digest(mapping: dict) -> str:
    mapping = {RENAMED_SINCE.get(name, name): value for name, value in mapping.items()}
    return hashlib.sha256(json.dumps(mapping, sort_keys=True).encode()).hexdigest()


# DHF-REQ: genesis-wp/requirement-55  DHF-TEST: genesis-wp/ac-221
def test_heating_system_group_holds_exactly_the_plant_wide_heating_rows():
    assert len(HEATING_SYSTEM) == 14
    assert {name for name in REGISTERS if register_group(name) == "heating_system"} == HEATING_SYSTEM
    assert GROUP_CATEGORY["heating_system"] == "heating_system"


# DHF-REQ: genesis-wp/requirement-55  DHF-TEST: genesis-wp/ac-221
def test_the_split_changes_no_category_and_no_other_group():
    assert _digest({name: register_category(name) for name in sorted(REGISTERS)}) == CATEGORIES_BEFORE
    others = {name: register_group(name) for name in sorted(REGISTERS) if name not in HEATING_SYSTEM}
    assert _digest(others) == OTHER_GROUPS_BEFORE
