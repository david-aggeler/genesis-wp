"""Provenance contract (requirement-60): value origins and reason codes for None values."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from genesis_wp import ThermiaGenesis
from genesis_wp import const as c
from genesis_wp.buffer_use import BufferUseEvaluator, CurveGap, curve_gap
from genesis_wp.const import MODEL_NAMES, MODEL_STIEBEL_WPE_I_071, REGISTERS
from genesis_wp.cycles import RunTracker
from genesis_wp.derived import (
    CONDENSER, FlowEstimator, HC2_CURVE, HC2_PUMP, HeatingCircuit2ReturnEstimator, RETURN_KEYS,
    derive_hc2_room_set_point, hc2_room_set_point_reference,
)
from genesis_wp.provenance import (
    COMPUTED, CONFIGURED, CONTROLLER_CALCULATED, DERIVED_ORIGINS, ESTIMATED, MEASURED, ORIGINS, REASONS,
    integral_origin, value_origin,
)

from .harness import PROFILE_615, emulator_client

WPE = MODEL_STIEBEL_WPE_I_071
ZURICH = ZoneInfo("Europe/Zurich")
CALCULATED_INPUTS = (17, 18, 30, 36, 68, 122, 124, 125, 126, 131, 139, 140, 141, 142, 146, 147)


def register(block: str, address: int) -> str:
    return next(n for n, m in REGISTERS.items() if m[c.KEY_REG_TYPE] == block and m[c.KEY_ADDRESS] == address)


# DHF-REQ: genesis-wp/requirement-60  DHF-TEST: genesis-wp/ac-265
@pytest.mark.unit
def test_every_enabled_register_has_an_origin():
    for model in MODEL_NAMES:
        for name, meta in REGISTERS.items():
            if meta[model]:
                assert value_origin(model, name) in ORIGINS, (model, name)
    for address in CALCULATED_INPUTS:
        assert value_origin(WPE, register(c.REG_INPUT, address)) == CONTROLLER_CALCULATED, address
    assert value_origin(WPE, register(c.REG_INPUT, 12)) == MEASURED
    assert value_origin(WPE, register(c.REG_INPUT, 157)) == MEASURED  # no source says calculated
    assert value_origin(WPE, register(c.REG_HOLDING, 5)) == CONFIGURED
    assert value_origin(WPE, register(c.REG_COIL, 41)) == CONFIGURED
    calculated = {n for n, m in REGISTERS.items() if m.get(c.KEY_ORIGIN, {}).get(WPE) == CONTROLLER_CALCULATED}
    assert {REGISTERS[n][c.KEY_ADDRESS] for n in calculated} == set(CALCULATED_INPUTS)


# DHF-REQ: genesis-wp/requirement-60  DHF-TEST: genesis-wp/ac-265
@pytest.mark.unit
@pytest.mark.parametrize(("model", "key"), [
    ("no_such_model", "input_outdoor_temperature"),
    (WPE, "no_such_key"),
    (c.MODEL_MEGA, "holding_outdoor_temperature_source"),  # not enabled for mega
])
def test_value_origin_rejects_unknown_input(model, key):
    with pytest.raises(ValueError):
        value_origin(model, key)


# DHF-REQ: genesis-wp/requirement-60  DHF-TEST: genesis-wp/ac-266
@pytest.mark.unit
def test_every_derived_key_has_its_origin():
    estimated = {"condenser_flow", "brine_flow", *RETURN_KEYS.values(), "hc2_room_set_point", "last_discharge_energy",
                 "ground_heat", "hc2_circuit_flow"}
    tracker = RunTracker(WPE)
    tracker.add(datetime(2026, 1, 15, 12, tzinfo=ZURICH), False, 4, elapsed=0)
    computed = {*tracker.values, "last_restart_margin", "last_cold_tail_share", "median_restart_margin_today",
                "median_cold_tail_share_today", "buffer_judgement", "curve_gap", "brine_temperature_difference",
                "metered_power"}
    assert set(DERIVED_ORIGINS) == estimated | computed
    for model in MODEL_NAMES:
        for key in estimated:
            assert value_origin(model, key) == ESTIMATED
        for key in computed:
            assert value_origin(model, key) == COMPUTED
    assert integral_origin(ESTIMATED) == ESTIMATED
    assert integral_origin(MEASURED) == COMPUTED
    assert integral_origin(CONTROLLER_CALCULATED) == COMPUTED
    with pytest.raises(ValueError):
        integral_origin("guessed")


async def updated(emu, **options) -> ThermiaGenesis:
    client = emulator_client(emu.host, port=emu.port, kind=emu.profile.model, delay=0, **options)
    try:
        await client.async_update()
    finally:
        await client.close()
    return client


# DHF-REQ: genesis-wp/requirement-60  DHF-TEST: genesis-wp/ac-267
@pytest.mark.fixture
async def test_value_reason_on_the_captured_plant(start_emulator):
    emu = await start_emulator(PROFILE_615, overrides={("input_registers", 68): 0, ("coils", 41): 0})
    client = await updated(emu)
    assert client.data[c.ATTR_HOLDING_OUTDOOR_TEMPERATURE_SOURCE] == 0
    assert client.value_reason(c.ATTR_HOLDING_OUTDOOR_TEMPERATURE_SENSOR) == "disabled_by_setting"
    assert client.value_reason(c.ATTR_HOLDING_FIXED_SYSTEM_SUPPLY_SET_POINT) == "disabled_by_setting"
    assert client.value_reason(c.ATTR_INPUT_BUFFER_TANK_CHARGE_SET_POINT) == "not_used"
    assert client.value_reason(c.ATTR_INPUT_TAP_WATER_TOP_TEMPERATURE) == "not_installed"  # hot water absent
    assert client.value_reason(c.ATTR_INPUT_OUTDOOR_TEMPERATURE) is None
    assert set(map(client.value_reason, client.data)) <= {None, *REASONS}
    for name, value in client.data.items():
        assert (client.value_reason(name) is None) == (value is not None), name


# DHF-REQ: genesis-wp/requirement-60  DHF-TEST: genesis-wp/ac-267
@pytest.mark.fixture
async def test_value_reason_not_fitted_and_not_read(start_emulator):
    emu = await start_emulator(PROFILE_615)
    client = await updated(emu, capability_overrides={"hot_water": "present"})
    assert client.value_reason(c.ATTR_INPUT_TAP_WATER_TOP_TEMPERATURE) == "not_fitted"
    partial = emulator_client(emu.host, port=emu.port, kind=emu.profile.model, delay=0)
    try:
        await partial.async_update(only_registers=[c.ATTR_INPUT_OUTDOOR_TEMPERATURE])
    finally:
        await partial.close()
    assert partial.value_reason(c.ATTR_INPUT_BRINE_IN_TEMPERATURE) == "not_read"
    with pytest.raises(ValueError):
        partial.value_reason("no_such_register")


# DHF-REQ: genesis-wp/requirement-60  DHF-TEST: genesis-wp/ac-304
@pytest.mark.fixture
async def test_value_reason_invalid_reading(start_emulator):
    assert "no_valid_reading" in REASONS
    emu = await start_emulator(PROFILE_615, overrides={("input_registers", 319): 200})
    client = await updated(emu)
    assert client.data[c.ATTR_INPUT_INVERTER_TEMPERATURE] is None
    assert client.value_reason(c.ATTR_INPUT_INVERTER_TEMPERATURE) == "no_valid_reading"
    assert client.value_reason(c.ATTR_INPUT_TAP_WATER_TOP_TEMPERATURE) == "not_installed"


# DHF-REQ: genesis-wp/requirement-60  DHF-TEST: genesis-wp/ac-267
@pytest.mark.unit
def test_value_reason_before_any_update_is_not_read():
    client = ThermiaGenesis("127.0.0.1", kind=WPE)
    assert client.value_reason(c.ATTR_INPUT_OUTDOOR_TEMPERATURE) == "not_read"


NOON = datetime(2026, 1, 15, 12, tzinfo=ZURICH)
T31, T33 = c.ATTR_INPUT_BUFFER_TANK_TEMPERATURE, c.ATTR_INPUT_SYSTEM_SUPPLY_LINE_TEMPERATURE


def phase(signal, t31=40.0, t33=40.0):
    return {c.ATTR_DINPUT_COMPRESSOR_CONTROL_SIGNAL: signal, c.ATTR_INPUT_FIRST_PRIORITISED_DEMAND: 4, HC2_PUMP: True,
            c.ATTR_DINPUT_INDICATION_WHEN_MIXING_VALVE_1_IS_PRODUCING_PASSIVE_COOLING: False,
            c.ATTR_INPUT_DESIRED_TEMPERATURE_DISTRIBUTION_CIRCUIT_MIX_VALVE_1: 35.0, T31: t31, T33: t33}


# DHF-REQ: genesis-wp/requirement-60  DHF-TEST: genesis-wp/ac-268
@pytest.mark.unit
def test_run_tracker_and_buffer_use_reason_codes():
    tracker = RunTracker(WPE)
    tracker.add(NOON, False, 4, elapsed=0)
    none_keys = {key for key, value in tracker.values.items() if value is None}
    assert none_keys and tracker.reason_codes == dict.fromkeys(none_keys, "no_completed_run")
    tracker.add(NOON + timedelta(minutes=1), True, 4, elapsed=60)
    tracker.add(NOON + timedelta(minutes=31), False, 4, elapsed=1860)
    assert tracker.reason_codes == {}
    evaluator = BufferUseEvaluator(None, None, model=WPE)
    keys = ("last_restart_margin", "last_cold_tail_share", "last_discharge_energy", "median_restart_margin_today",
            "median_cold_tail_share_today", "buffer_judgement")
    assert evaluator.reason_codes == dict.fromkeys(keys, "no_completed_discharge")
    for minute, data in enumerate((phase(True), phase(False), phase(True, 33, 35))):
        evaluator.add(NOON + timedelta(minutes=minute), data)
    assert evaluator.last is not None
    assert evaluator.reason_codes == {"last_discharge_energy": "not_configured", "buffer_judgement": "not_configured"}
    configured = BufferUseEvaluator(400, 2.0, model=WPE)
    for minute, data in enumerate((phase(True), phase(False), phase(True, 33, 35))):
        configured.add(NOON + timedelta(minutes=minute), data)
    assert configured.reason_codes == {}


# DHF-REQ: genesis-wp/requirement-60  DHF-TEST: genesis-wp/ac-269
@pytest.mark.unit
def test_flow_estimate_reason_codes():
    estimator = FlowEstimator(CONDENSER)
    assert estimator.add(0.0, {}).reason_code == "warming_up"
    seeded = FlowEstimator(CONDENSER, calibration=0.2)
    assert seeded.add(0.0, {}).reason_code == "input_unavailable"  # no pump speed
    estimate = seeded.add(1.0, {c.ATTR_INPUT_CONDENSER_CIRCULATION_PUMP_SPEED: 50})
    assert estimate.value == pytest.approx(10.0) and estimate.reason_code is None


BASE = {
    HC2_PUMP: True, c.ATTR_COIL_ENABLE_PASSIVE_COOLING: False,
    c.ATTR_DINPUT_INDICATION_WHEN_MIXING_VALVE_1_IS_PRODUCING_PASSIVE_COOLING: False,
    c.ATTR_DINPUT_COMPRESSOR_CONTROL_SIGNAL: False, T31: 40.0, T33: 40.0,
    c.ATTR_INPUT_MIX_VALVE_1_SUPPLY_LINE_TEMPERATURE: 35.0,
}


# DHF-REQ: genesis-wp/requirement-60  DHF-TEST: genesis-wp/ac-269
@pytest.mark.unit
def test_return_estimate_reason_codes():
    estimator = HeatingCircuit2ReturnEstimator(200.0, 15.0)
    keys = set(RETURN_KEYS.values())
    assert estimator.add(0.0, BASE, None).reason_codes == dict.fromkeys(keys, "warming_up")
    assert estimator.add(60.0, {**BASE, HC2_PUMP: False}, None).reason_codes == dict.fromkeys(keys, "conditions_not_met")
    assert estimator.add(120.0, {**BASE, T31: None}, None).reason_codes == dict.fromkeys(keys, "input_unavailable")
    cooling = {**BASE, c.ATTR_DINPUT_INDICATION_WHEN_MIXING_VALVE_1_IS_PRODUCING_PASSIVE_COOLING: True}
    assert estimator.add(180.0, cooling, None).reason_codes == dict.fromkeys(keys, "conditions_not_met")
    estimate = None
    for minute in range(4, 40):
        cooling_down = {**BASE, T31: 40.0 - minute * 0.01, T33: 40.0 - minute * 0.01}
        estimate = estimator.add(60.0 * minute, cooling_down, None)
    assert estimate.value is not None
    assert "hc2_return_temperature" not in estimate.reason_codes
    assert estimate.reason_codes["hc2_heat_pump_return_flow"] == "input_unavailable"


# DHF-REQ: genesis-wp/requirement-60  DHF-TEST: genesis-wp/ac-269
@pytest.mark.unit
def test_room_set_point_reason_codes():
    curve = {key: 30.0 + i for i, key in enumerate(HC2_CURVE)}
    assert derive_hc2_room_set_point(curve, None).reason_code == "not_calibrated"
    reference = hc2_room_set_point_reference(curve, 21.0)
    assert derive_hc2_room_set_point({}, reference).reason_code == "input_unavailable"
    edited = {**curve, HC2_CURVE[0]: 33.0}
    assert derive_hc2_room_set_point(edited, reference).reason_code == "calibration_mismatch"
    shifted = derive_hc2_room_set_point({key: value + 1 for key, value in curve.items()}, reference)
    assert shifted.value == 22.0 and shifted.reason_code is None


# DHF-REQ: genesis-wp/requirement-59 genesis-wp/requirement-60  DHF-TEST: genesis-wp/ac-270
@pytest.mark.unit
def test_curve_gap():
    buffer, circuit = c.ATTR_INPUT_BUFFER_TANK_CHARGE_SET_POINT, c.ATTR_INPUT_DESIRED_TEMPERATURE_DISTRIBUTION_CIRCUIT_MIX_VALVE_1
    assert curve_gap({buffer: 35.0, circuit: 33.45}) == CurveGap(1.55)
    assert curve_gap({buffer: None, circuit: 33.45}) == CurveGap(None, "not_used")
    assert curve_gap({buffer: 35.0, circuit: None}) == CurveGap(None, "input_unavailable")
    assert curve_gap({circuit: 33.45}) == CurveGap(None, "input_unavailable")
    assert curve_gap({buffer: None, circuit: 33.45}, unread={buffer}) == CurveGap(None, "input_unavailable")


# DHF-REQ: genesis-wp/requirement-59 genesis-wp/requirement-60  DHF-TEST: genesis-wp/ac-270
@pytest.mark.fixture
async def test_curve_gap_on_the_emulator(start_emulator):
    emu = await start_emulator(PROFILE_615, overrides={("input_registers", 68): 0})
    client = await updated(emu)
    assert curve_gap(client.data, client.unread) == CurveGap(None, "not_used")
    assert client.value_reason(c.ATTR_INPUT_BUFFER_TANK_CHARGE_SET_POINT) == "not_used"
