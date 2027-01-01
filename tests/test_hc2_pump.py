"""Measured FR2 model for heating circuit 2 (requirement-65)."""

from __future__ import annotations

import math

import pytest

from genesis_wp.const import MODEL_NAMES
from genesis_wp.hc2_pump import (
    CHART_END,
    MAX_CURVE,
    OWNER_CIRCUIT,
    OWNER_READINGS,
    Hc2Circuit,
    Hc2PumpFlow,
    Hc2Reading,
    PumpLevel,
    PumpMode,
    circuit_curve,
    circuit_k,
    hc2_circuit_flow,
    pump_curve,
    pump_head,
)
from genesis_wp.provenance import ESTIMATED, NO_OPEN_VALVES, NOT_MODELED, REASONS, value_origin

pytestmark = pytest.mark.unit

PP, CP, CC = PumpMode.PROPORTIONAL_PRESSURE, PumpMode.CONSTANT_PRESSURE, PumpMode.CONSTANT_CURVE
I, II, III = PumpLevel.I, PumpLevel.II, PumpLevel.III
ALL = [(mode, level) for mode in PumpMode for level in PumpLevel]

OUTLIER = Hc2Reading(11, CC, I, 0.6, 0.9)
READINGS = [reading for reading in OWNER_READINGS if reading != OUTLIER]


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
    assert OUTLIER in OWNER_READINGS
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


# DHF-REQ: genesis-wp/requirement-66  DHF-TEST: genesis-wp/ac-302
def test_owner_readings_are_a_public_constant():
    assert isinstance(OWNER_READINGS, tuple) and len(OWNER_READINGS) == 21 and len(READINGS) == 20
    for reading in OWNER_READINGS:
        assert isinstance(reading, Hc2Reading)
        assert type(reading.open_valves) is int and 1 <= reading.open_valves <= OWNER_CIRCUIT.total_valves
        assert isinstance(reading.mode, PumpMode) and isinstance(reading.level, PumpLevel)
        assert 0 <= reading.flow <= CHART_END and 0 < reading.head <= 6.0
    assert OWNER_READINGS[0] == (11, PP, I, 0.9, 1.4)


def _linear(points, q):
    for (q0, h0), (q1, h1) in zip(points, points[1:]):
        if q <= q1:
            return h0 + (h1 - h0) * (q - q0) / (q1 - q0)
    raise AssertionError(f"{q} beyond the points")


# DHF-TEST: genesis-wp/ac-299
@pytest.mark.parametrize("mode, level", ALL)
def test_pump_curve_points_reproduce_pump_head(mode, level):
    points = pump_curve(mode, level)
    assert isinstance(points, tuple) and points[0][0] == 0
    assert all(a[0] < b[0] for a, b in zip(points, points[1:]))
    end = points[-1][0]
    assert pump_head(mode, level, end) is not None and pump_head(mode, level, end + 1e-3) is None
    for step in range(2001):
        q = end * step / 2000
        assert _linear(points, q) == pytest.approx(pump_head(mode, level, q), abs=0.02)


# DHF-TEST: genesis-wp/ac-299
def test_pump_curve_has_the_kinks():
    assert pump_curve(CP, I)[-1] == pytest.approx((CHART_END, 0.7))
    crossing = [q for q, h in pump_curve(CP, II) if 0 < q < CHART_END and h == pytest.approx(3.0)]
    assert crossing[-1] == pytest.approx(2.05)
    assert pump_curve(CC, I) == ((0.0, 1.0), (0.6, 0.9), (0.9, 0.75), (1.5, 0.3))
    assert pump_curve(CC, III) == MAX_CURVE
    assert pump_curve("proportional_pressure", "ii") == pump_curve(PP, II)
    with pytest.raises(ValueError):
        pump_curve("autoadapt", "i")


# DHF-TEST: genesis-wp/ac-300
@pytest.mark.parametrize("n", range(1, 12))
def test_circuit_curve_follows_k_q_squared(n):
    points = circuit_curve(n)
    k = circuit_k(n)
    assert isinstance(points, tuple) and 2 <= len(points) <= 25 and points[0] == (0.0, 0.0)
    assert all(a[0] < b[0] for a, b in zip(points, points[1:]))
    for q, h in points:
        assert h == pytest.approx(k * q * q, abs=1e-3)
    top = max(h for _, h in MAX_CURVE)
    assert points[-1][0] == pytest.approx(min(CHART_END, math.sqrt(top / k)), abs=1e-4)


# DHF-TEST: genesis-wp/ac-300
def test_circuit_curve_of_another_circuit_runs_to_the_chart_end():
    small = Hc2Circuit(total_valves=4, series_k=0.0, first_loop=0.5, loop=0.5)
    assert circuit_curve(4, small)[-1] == pytest.approx((CHART_END, 0.25 * CHART_END**2), abs=1e-3)


# DHF-TEST: genesis-wp/ac-301
@pytest.mark.parametrize("arguments", [(0,), (12,), (True,), (1.0,), ("3",), (None,), (3, "owner")])
def test_circuit_curve_rejects_invalid_arguments(arguments):
    with pytest.raises(ValueError):
        circuit_curve(*arguments)
