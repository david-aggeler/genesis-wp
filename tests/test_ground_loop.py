"""Ground loop values (requirement-61): brine temperature difference and ground heat."""

from __future__ import annotations

import math

import pytest

from genesis_wp import const as c
from genesis_wp.const import MODEL_NAMES
from genesis_wp.ground_loop import GroundLoopValue, brine_temperature_difference, ground_heat
from genesis_wp.provenance import COMPUTED, ESTIMATED, REASONS, value_origin

from .harness import PROFILES
from .test_provenance import updated

PUMP = c.ATTR_DINPUT_BRINE_PUMP_ON_OFF_CONTROL
BRINE_IN = c.ATTR_INPUT_BRINE_IN_TEMPERATURE
BRINE_OUT = c.ATTR_INPUT_BRINE_OUT_TEMPERATURE
COMPRESSOR = c.ATTR_DINPUT_COMPRESSOR_CONTROL_SIGNAL
OUTPUT = c.ATTR_INPUT_CURRENT_POWER_OUTPUT
CONSUMED = c.ATTR_INPUT_CURRENT_CONSUMED_POWER

BRINE = {PUMP: True, BRINE_IN: 3.47, BRINE_OUT: 0.12}
HEAT = {COMPRESSOR: True, OUTPUT: 5.62, CONSUMED: 1.40}
UNAVAILABLE = GroundLoopValue(None, "input_unavailable")
NOT_MET = GroundLoopValue(None, "conditions_not_met")
BAD_VALUES = (None, "3.4", True, math.nan, math.inf, 10 ** 400)


# DHF-REQ: genesis-wp/requirement-61  DHF-TEST: genesis-wp/ac-273
@pytest.mark.unit
def test_brine_difference_while_the_pump_runs():
    assert brine_temperature_difference(BRINE) == GroundLoopValue(3.35)
    assert brine_temperature_difference({**BRINE, BRINE_IN: -1.5, BRINE_OUT: -1.0}) == GroundLoopValue(-0.5)


# DHF-REQ: genesis-wp/requirement-61  DHF-TEST: genesis-wp/ac-274
@pytest.mark.unit
def test_brine_difference_pump_off_is_conditions_not_met():
    assert brine_temperature_difference({**BRINE, PUMP: False}) == NOT_MET


# DHF-REQ: genesis-wp/requirement-61  DHF-TEST: genesis-wp/ac-274
@pytest.mark.unit
@pytest.mark.parametrize("key", [PUMP, BRINE_IN, BRINE_OUT])
def test_brine_difference_missing_input_is_input_unavailable(key):
    missing = {k: v for k, v in BRINE.items() if k != key}
    assert brine_temperature_difference(missing) == UNAVAILABLE
    assert brine_temperature_difference(BRINE, unread={key}) == UNAVAILABLE
    for bad in BAD_VALUES if key != PUMP else (None, 1, "on"):
        assert brine_temperature_difference({**BRINE, key: bad}) == UNAVAILABLE


# DHF-REQ: genesis-wp/requirement-61  DHF-TEST: genesis-wp/ac-275
@pytest.mark.unit
def test_ground_heat():
    assert ground_heat(HEAT) == GroundLoopValue(4.22)
    assert ground_heat({**HEAT, COMPRESSOR: False}) == NOT_MET
    assert ground_heat({**HEAT, OUTPUT: 1.40}) == NOT_MET
    assert ground_heat({**HEAT, OUTPUT: 0.0}) == NOT_MET
    for key in (COMPRESSOR, OUTPUT, CONSUMED):
        assert ground_heat({k: v for k, v in HEAT.items() if k != key}) == UNAVAILABLE
        assert ground_heat(HEAT, unread={key}) == UNAVAILABLE
    for bad in BAD_VALUES:
        assert ground_heat({**HEAT, OUTPUT: bad}) == UNAVAILABLE
        assert ground_heat({**HEAT, CONSUMED: bad}) == UNAVAILABLE
    assert ground_heat({**HEAT, COMPRESSOR: 1}) == UNAVAILABLE


# DHF-REQ: genesis-wp/requirement-61  DHF-TEST: genesis-wp/ac-276
@pytest.mark.unit
def test_ground_loop_origins():
    for model in MODEL_NAMES:
        assert value_origin(model, "brine_temperature_difference") == COMPUTED
        assert value_origin(model, "ground_heat") == ESTIMATED


def _expected_brine(data):
    if data[PUMP] is False:
        return NOT_MET
    return GroundLoopValue(round(data[BRINE_IN] - data[BRINE_OUT], 2))


def _expected_heat(data):
    heat = round(data[OUTPUT] - data[CONSUMED], 2)
    return GroundLoopValue(heat) if data[COMPRESSOR] is True and heat > 0 else NOT_MET


# DHF-REQ: genesis-wp/requirement-61  DHF-TEST: genesis-wp/ac-276
@pytest.mark.fixture
@pytest.mark.parametrize("profile", PROFILES)
async def test_ground_loop_on_the_emulator(start_emulator, profile):
    client = await updated(await start_emulator(profile))
    data = client.data
    for key in (PUMP, BRINE_IN, BRINE_OUT, COMPRESSOR, OUTPUT, CONSUMED):
        assert key in data and key not in client.unread
    brine = brine_temperature_difference(data, client.unread)
    heat = ground_heat(data, client.unread)
    assert brine == _expected_brine(data)
    assert heat == _expected_heat(data)
    for result in (brine, heat):
        assert (result.value is not None and math.isfinite(result.value)) or result.reason_code in REASONS


# DHF-REQ: genesis-wp/requirement-61  DHF-TEST: genesis-wp/ac-274
@pytest.mark.fixture
async def test_brine_difference_pump_off_on_the_emulator(start_emulator):
    emu = await start_emulator(PROFILES[-1], overrides={("discrete_inputs", 218): 0})
    client = await updated(emu)
    assert brine_temperature_difference(client.data, client.unread) == NOT_MET
