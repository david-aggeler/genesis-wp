"""Measured FR2 model for heating circuit 2 (requirement-65)."""

from __future__ import annotations

import math

import pytest

from genesis_wp.const import MODEL_NAMES
from genesis_wp.hc2_pump import (
    OWNER_CIRCUIT,
    Hc2Circuit,
    Hc2PumpFlow,
    PumpLevel,
    PumpMode,
    circuit_k,
    hc2_circuit_flow,
    pump_head,
)
from genesis_wp.provenance import ESTIMATED, NO_OPEN_VALVES, NOT_MODELED, REASONS, value_origin

pytestmark = pytest.mark.unit

PP, CP, CC = PumpMode.PROPORTIONAL_PRESSURE, PumpMode.CONSTANT_PRESSURE, PumpMode.CONSTANT_CURVE
I, II, III = PumpLevel.I, PumpLevel.II, PumpLevel.III
ALL = [(mode, level) for mode in PumpMode for level in PumpLevel]

#: Owner display readings (m³/h, m), midpoints of a displayed range; requirement-65.
READINGS = [
    (11, PP, I, 0.9, 1.4), (11, PP, II, 1.2, 2.3), (11, PP, III, 1.5, 3.85),
    (11, CP, I, 0.9, 1.45), (11, CP, II, 1.3, 2.95), (11, CP, III, 1.5, 3.85),
    (11, CC, II, 1.3, 2.7), (11, CC, III, 1.5, 3.85),
    (1, PP, I, 0.0, 1.05), (1, PP, II, 0.05, 1.5), (1, PP, III, 0.1, 2.5),
    (1, CP, I, 0.05, 1.45), (1, CP, II, 0.1, 2.9), (1, CP, III, 0.1, 4.45),
    (1, CC, I, 0.05, 1.0), (1, CC, II, 0.1, 2.95), (1, CC, III, 0.15, 5.9),
    (8, CP, I, 0.8, 1.4), (8, PP, II, 1.1, 2.3), (8, PP, II, 1.0, 2.2),
]


def test_enum_values_are_translation_keys():
    assert [m.value for m in PumpMode] == ["proportional_pressure", "constant_pressure", "constant_curve"]
    assert [level.value for level in PumpLevel] == ["i", "ii", "iii"]


# DHF-REQ: genesis-wp/requirement-65  DHF-TEST: genesis-wp/ac-294
@pytest.mark.parametrize("n, mode, level, flow, head", READINGS)
def test_the_model_reproduces_the_owner_readings(n, mode, level, flow, head):
    result = hc2_circuit_flow(mode, level, n)
    assert result.source == "model" and result.reason_code is None
    assert result.flow / 1000 * 60 == pytest.approx(flow, abs=0.1 + 0.6e-3)
    assert result.head == pytest.approx(head, abs=0.1 + 1e-9)


# DHF-TEST: genesis-wp/ac-294
def test_constant_curve_i_with_all_valves_open_is_the_known_outlier():
    result = hc2_circuit_flow(CC, I, 11)
    assert result.flow / 1000 * 60 == pytest.approx(0.6, abs=0.11)
    assert result.head == pytest.approx(0.9, abs=0.1)


# DHF-TEST: genesis-wp/ac-295
def test_circuit_k_follows_the_formula():
    assert circuit_k(11) == pytest.approx(1.30 + 1 / 1.55**2)
    assert circuit_k(11) == pytest.approx(1.716, abs=5e-4)
    assert circuit_k(8) == pytest.approx(2.126, abs=5e-4)
    assert circuit_k(1) == pytest.approx(401.3, abs=0.05)


# DHF-TEST: genesis-wp/ac-295
@pytest.mark.parametrize("mode, level", ALL)
def test_flow_rises_with_open_valves_and_head_is_k_q_squared(mode, level):
    flows = []
    for n in range(1, 12):
        result = hc2_circuit_flow(mode, level, n)
        q = result.flow / 1000 * 60
        rounding = 0.005 + 2 * circuit_k(n) * q * 0.005 * 60 / 1000  # head 0.01 m, flow 0.01 L/min
        assert result.head == pytest.approx(circuit_k(n) * q * q, abs=rounding)
        flows.append(result.flow)
    assert all(a < b for a, b in zip(flows, flows[1:]))


# DHF-TEST: genesis-wp/ac-296
@pytest.mark.parametrize("mode, level", ALL)
def test_no_open_valve_is_no_open_valves(mode, level):
    assert hc2_circuit_flow(mode, level, 0) == Hc2PumpFlow(None, reason_code=NO_OPEN_VALVES)
    assert NO_OPEN_VALVES == "no_open_valves" and NO_OPEN_VALVES in REASONS


# DHF-TEST: genesis-wp/ac-296
@pytest.mark.parametrize("arguments", [
    ("constant_pressure", "i", True), ("constant_pressure", "i", 1.0), ("constant_pressure", "i", "3"),
    ("constant_pressure", "i", -1), ("constant_pressure", "i", 12), ("constant_pressure", "i", None),
    ("autoadapt", "i", 3), ("constant_pressure", "iv", 3), (PumpLevel.I, "i", 3), ("constant_pressure", CP, 3),
])
def test_invalid_arguments_raise(arguments):
    with pytest.raises(ValueError):
        hc2_circuit_flow(*arguments)


# DHF-TEST: genesis-wp/ac-296
@pytest.mark.parametrize("fields", [
    {"total_valves": 0}, {"total_valves": True}, {"total_valves": 11.0},
    {"series_k": -0.1}, {"series_k": math.nan}, {"series_k": "1.3"},
    {"first_loop": 0}, {"first_loop": math.inf}, {"loop": -0.15}, {"loop": True},
])
def test_invalid_circuits_raise(fields):
    arguments = {"total_valves": 11, "series_k": 1.30, "first_loop": 0.05, "loop": 0.15, **fields}
    with pytest.raises(ValueError):
        Hc2Circuit(**arguments)


def test_invalid_circuit_arguments_raise():
    with pytest.raises(ValueError):
        hc2_circuit_flow(CP, I, 3, circuit="owner")
    with pytest.raises(ValueError):
        circuit_k(0)


def test_strings_and_members_give_the_same_result():
    assert hc2_circuit_flow("constant_pressure", "i", 8) == hc2_circuit_flow(CP, I, 8)


def test_another_circuit_uses_its_own_constants():
    small = Hc2Circuit(total_valves=4, series_k=0.0, first_loop=0.5, loop=0.5)
    result = hc2_circuit_flow(CP, I, 4, small)
    assert circuit_k(4, small) == pytest.approx(0.25)
    assert result.flow == pytest.approx(math.sqrt(1.5 / 0.25) * 1000 / 60, abs=0.01)
    with pytest.raises(ValueError):
        hc2_circuit_flow(CP, I, 5, small)


def test_no_crossing_on_the_setting_curve_is_not_modeled():
    wide = Hc2Circuit(total_valves=2, series_k=0.0, first_loop=10.0, loop=10.0)
    assert hc2_circuit_flow(CC, I, 2, wide) == Hc2PumpFlow(None, reason_code=NOT_MODELED)


def test_pump_head_is_the_lower_curve_and_none_beyond_it():
    assert pump_head(CP, III, 1.5) == pytest.approx(3.85)
    assert pump_head(CP, I, 1.0) == 1.5
    assert pump_head(CC, I, 1.6) is None
    assert pump_head(PP, I, -0.1) is None


def test_circuit_flow_origin():
    for model in MODEL_NAMES:
        assert value_origin(model, "hc2_circuit_flow") == ESTIMATED
    assert OWNER_CIRCUIT.total_valves == 11
