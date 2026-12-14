"""One enum contract: raw code in data, snake_case key in labels (requirement-17, requirement-56)."""

from __future__ import annotations

import logging

import pytest

from genesis_wp import EnumValue, ThermiaGenesis
from genesis_wp.const import (KEY_ADDRESS, KEY_ENUM, KEY_REG_TYPE, MODEL_CALIBRA_RXT, MODEL_MEGA,
                              MODEL_STIEBEL_WPE_I_071, REG_HOLDING, REG_INPUT, REGISTERS)

from .harness import PROFILE_615, emulator_client

pytestmark = pytest.mark.fixture

DEMAND = "input_first_prioritised_demand"
DEMAND_REGISTERS = (
    "input_first_prioritised_demand", "input_second_prioritised_demand", "input_third_prioritised_demand",
    "input_queued_demand_first_priority", "input_queued_demand_second_priority",
    "input_queued_demand_third_priority", "input_queued_demand_fourth_priority",
    "input_queued_demand_fifth_priority",
)
DEMAND_KEYS = {
    1: "manual_operation", 2: "defrost", 3: "hot_water", 4: "heat", 5: "cool", 6: "pool",
    7: "anti_legionella", 8: "passive_cooling", 98: "standby", 99: "no_demand", 100: "off",
}
_BLOCKS = {REG_INPUT: "input", REG_HOLDING: "holding"}


def enum_registers(model):
    return sorted(name for name, meta in REGISTERS.items() if meta[model] and meta.get(KEY_ENUM, {}).get(model))


def enum_cases():
    for model in (MODEL_STIEBEL_WPE_I_071, MODEL_CALIBRA_RXT):
        for name in enum_registers(model):
            for code, key in REGISTERS[name][KEY_ENUM][model].items():
                yield pytest.param(model, name, code, key, id=f"{model}-{name}-{code}")


async def update(emu) -> ThermiaGenesis:
    client = emulator_client(emu.host, port=emu.port, kind=emu.profile.model, delay=0)
    try:
        await client.async_update(only_registers=[DEMAND, "input_second_prioritised_demand"])
    finally:
        await client.close()
    return client


# DHF-REQ: genesis-wp/requirement-56  DHF-TEST: genesis-wp/ac-222
def test_the_wpe_i_has_fifteen_enum_registers_and_the_calibra_the_demand_ones():
    assert len(enum_registers(MODEL_STIEBEL_WPE_I_071)) == 15
    assert set(enum_registers(MODEL_CALIBRA_RXT)) == set(DEMAND_REGISTERS)


# DHF-REQ: genesis-wp/requirement-56  DHF-TEST: genesis-wp/ac-222
@pytest.mark.parametrize("model, name, code, key", enum_cases())
async def test_every_documented_code_reads_raw_in_data_and_key_in_labels(mock_modbus_unit, model, name, code, key):
    meta = REGISTERS[name]
    mock_modbus_unit.load_raw({_BLOCKS[meta[KEY_REG_TYPE]]: {meta[KEY_ADDRESS]: code & 0xFFFF}})
    client = ThermiaGenesis(unit=mock_modbus_unit, kind=model, delay=0)
    await client.async_update(only_registers=[name])
    assert client.data[name] == code and type(client.data[name]) is int
    assert client.labels[name] == EnumValue(code, key)


# DHF-REQ: genesis-wp/requirement-56  DHF-TEST: genesis-wp/ac-223
@pytest.mark.parametrize("model", [MODEL_STIEBEL_WPE_I_071, MODEL_CALIBRA_RXT])
def test_demand_keys_are_the_snake_case_set(model):
    for name in DEMAND_REGISTERS:
        assert REGISTERS[name][KEY_ENUM][model] == DEMAND_KEYS


# DHF-REQ: genesis-wp/requirement-17  DHF-TEST: genesis-wp/ac-57
@pytest.mark.parametrize("raw, key", [(8, "passive_cooling"), (100, "off")])
async def test_passive_cooling_and_off_decode(start_emulator, raw, key):
    emu = await start_emulator(PROFILE_615, overrides={("input_registers", 1): raw})
    client = await update(emu)
    assert client.data[DEMAND] == raw
    assert client.labels[DEMAND] == EnumValue(raw, key)


# DHF-REQ: genesis-wp/requirement-56  DHF-TEST: genesis-wp/ac-224 genesis-wp/ac-58
async def test_undocumented_value_stays_raw_with_one_warning(start_emulator, caplog):
    emu = await start_emulator(PROFILE_615, overrides={("input_registers", 1): 42})
    with caplog.at_level(logging.WARNING, logger="genesis_wp"):
        client = await update(emu)
    assert client.data[DEMAND] == 42
    assert client.labels[DEMAND] == EnumValue(42, None)
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and DEMAND in r.getMessage()]
    assert len(warnings) == 1 and "no documented label" in warnings[0].getMessage()


async def test_captured_values_read_as_codes(start_emulator):
    client = await update(await start_emulator(PROFILE_615))
    assert client.data[DEMAND] == 4
    assert client.labels[DEMAND] == EnumValue(4, "heat")
    assert client.labels["input_second_prioritised_demand"] == EnumValue(99, "no_demand")


async def test_legacy_models_keep_the_upstream_table(mock_modbus_unit):
    """No document for mega / inverter: their upstream decoding is unchanged."""
    mock_modbus_unit.load_raw({"input": {1: 42}})
    client = ThermiaGenesis(unit=mock_modbus_unit, kind=MODEL_MEGA, delay=0)
    data = await client.async_update(only_registers=[DEMAND])
    assert data[DEMAND] == "OFF"
    assert DEMAND not in client.labels


@pytest.mark.parametrize("raw, label", [
    (0, "OFF"), (1, "Manual Operation"), (2, "Defrost"), (3, "Hot water"), (4, "Heat"), (5, "Cool"),
    (6, "Pool"), (7, "Anti legionella"), (8, "OFF"), (98, "Standby"), (99, "No demand"), (100, "OFF"),
])
async def test_legacy_status_table(mock_modbus_unit, raw, label):
    mock_modbus_unit.load_raw({"input": {1: raw}})
    client = ThermiaGenesis(unit=mock_modbus_unit, kind=MODEL_MEGA, delay=0)
    assert (await client.async_update(only_registers=[DEMAND]))[DEMAND] == label
