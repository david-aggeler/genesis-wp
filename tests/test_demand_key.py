"""Model-aware demand key of input 1 and its use by the trackers (issue-41)."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from genesis_wp import const as c
from genesis_wp.buffer_use import BufferUseEvaluator
from genesis_wp.cycles import RunTracker
from genesis_wp.derived import HC2_PUMP, demand_key

pytestmark = pytest.mark.unit

NOON = datetime(2026, 1, 15, 12, tzinfo=ZoneInfo("Europe/Zurich"))
# Input 1 as the library decodes it per model: enum code, or upstream text without an enum table.
DECODED = {
    c.MODEL_MEGA: ("Hot water", "Heat"),
    c.MODEL_INVERTER: ("Hot water", "Heat"),
    c.MODEL_CALIBRA_RXT: (3, 4),
    c.MODEL_STIEBEL_WPE_I_071: (3, 4),
}


@pytest.mark.parametrize("model", DECODED)
def test_demand_key_maps_each_models_decoded_form(model):
    hot_water, heat = DECODED[model]
    assert (demand_key(model, hot_water), demand_key(model, heat)) == ("hot_water", "heat")
    assert demand_key(model, None) is None


def test_demand_key_rejects_the_wrong_form_and_unknown_models():
    assert demand_key(c.MODEL_STIEBEL_WPE_I_071, "Hot water") is None
    assert demand_key(c.MODEL_STIEBEL_WPE_I_071, 1000) is None
    assert demand_key(c.MODEL_STIEBEL_WPE_I_071, True) is None
    assert demand_key(c.MODEL_MEGA, 3) is None
    assert demand_key(c.MODEL_MEGA, "No demand") == "no_demand"
    with pytest.raises(ValueError):
        demand_key("unknown", 3)


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-254
@pytest.mark.parametrize("model", DECODED)
def test_hot_water_start_counts_on_every_model(model):
    hot_water, heat = DECODED[model]
    tracker = RunTracker(model)
    for minute, (signal, demand) in enumerate(
        [(False, heat), (True, hot_water), (False, heat), (True, heat), (False, heat)]
    ):
        tracker.add(NOON + timedelta(minutes=minute), signal, demand, elapsed=minute * 60.0)
    daily = tracker.daily
    assert (daily.starts, daily.hot_water_starts) == (2, 1)
    assert [kind for kind, _ in daily.runs] == ["hot_water", "heating"]


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-254
def test_run_tracker_rejects_an_unknown_model():
    with pytest.raises(ValueError):
        RunTracker("unknown")


def _pause(model, demand):
    evaluator = BufferUseEvaluator(400, 2.0, model=model)
    for minute, signal in enumerate((True, False, False, True)):
        evaluator.add(NOON + timedelta(minutes=minute), {
            c.ATTR_DINPUT_COMPRESSOR_CONTROL_SIGNAL: signal,
            c.ATTR_INPUT_FIRST_PRIORITISED_DEMAND: demand,
            HC2_PUMP: True,
            c.ATTR_DINPUT_INDICATION_WHEN_MIXING_VALVE_1_IS_PRODUCING_PASSIVE_COOLING: False,
            c.ATTR_INPUT_DESIRED_TEMPERATURE_DISTRIBUTION_CIRCUIT_MIX_VALVE_1: 35.0,
            c.ATTR_INPUT_BUFFER_TANK_TEMPERATURE: 40.0 - minute,
            c.ATTR_INPUT_SYSTEM_SUPPLY_LINE_TEMPERATURE: 40.0 - minute,
        })
    return evaluator.phases


# DHF-REQ: genesis-wp/requirement-59  DHF-TEST: genesis-wp/ac-255
@pytest.mark.parametrize("model", DECODED)
def test_hot_water_abandons_the_buffer_phase_on_every_model(model):
    hot_water, heat = DECODED[model]
    assert _pause(model, hot_water) == []
    assert len(_pause(model, heat)) == 1


# DHF-REQ: genesis-wp/requirement-59  DHF-TEST: genesis-wp/ac-255
def test_buffer_use_evaluator_rejects_an_unknown_model():
    with pytest.raises(ValueError):
        BufferUseEvaluator(400, 2.0, model="unknown")
