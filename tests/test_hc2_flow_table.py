"""FR2 flow table over all nine pump settings (requirement-64)."""

from __future__ import annotations

import math

import pytest

from genesis_wp.hc2_pump import (
    Hc2FlowRow,
    Hc2PumpFlow,
    Hc2PumpSettings,
    PumpLevel,
    PumpMode,
    hc2_circuit_flow,
    hc2_flow_table,
    pump_head,
)
from genesis_wp.provenance import NOT_CONFIGURED, NOT_MODELED

pytestmark = pytest.mark.unit

CP, PP, CC = PumpMode.CONSTANT_PRESSURE, PumpMode.PROPORTIONAL_PRESSURE, PumpMode.CONSTANT_CURVE
I, II, III = PumpLevel.I, PumpLevel.II, PumpLevel.III
ALL = [(mode, level) for mode in PumpMode for level in PumpLevel]
UNMODELED_KEYS = [(CC, I), (CC, II)]
OWNER = {(CP, I): 0.8, (PP, II): 1.1}


def _k(mode, level, q):
    return pump_head(Hc2PumpSettings(mode, level), q) / (q * q)


def _weighted_k(readings):
    total = weight_sum = 0.0
    for (mode, level), q in readings.items():
        w = abs(_k(mode, level, q - 0.05) - _k(mode, level, q + 0.05)) / 2
        total += _k(mode, level, q) / w**2
        weight_sum += 1 / w**2
    return total / weight_sum


def _curve(mode, level, k):
    return hc2_circuit_flow(Hc2PumpSettings(mode, level, circuit_k=k))


# DHF-REQ: genesis-wp/requirement-64  DHF-TEST: genesis-wp/ac-289
@pytest.mark.parametrize("readings", [{}, OWNER, {(CC, I): 1.2}])
def test_the_table_has_all_nine_settings(readings):
    table = hc2_flow_table(readings)
    assert list(table) == ALL
    assert all(isinstance(row, Hc2FlowRow) for row in table.values())


# DHF-TEST: genesis-wp/ac-289
@pytest.mark.parametrize("key, q", [((CP, I), 0.8), ((PP, II), 1.1), ((CC, I), 1.2), ((CC, III), 2.0)])
def test_a_row_with_a_reading_uses_it(key, q):
    table = hc2_flow_table({**OWNER, key: q})
    assert table[key].used == hc2_circuit_flow(Hc2PumpSettings(*key, display_flow=q))
    assert table[key].used.source == "display"


# DHF-TEST: genesis-wp/ac-290
def test_rows_without_a_reading_use_the_combined_constant():
    combined = _weighted_k(OWNER)
    assert combined == pytest.approx(1.989, abs=5e-4)
    assert min(_k(CP, I, 0.8), _k(PP, II, 1.1)) < combined < max(_k(CP, I, 0.8), _k(PP, II, 1.1))
    table = hc2_flow_table(OWNER)
    for key in ALL:
        if key in OWNER or key in UNMODELED_KEYS:
            continue
        expected = _curve(*key, combined)
        used = table[key].used
        assert used.source == "curve"
        assert used.flow == expected.flow
        assert used.head == expected.head
        assert used.circuit_k == round(combined, 3)


# DHF-TEST: genesis-wp/ac-290
def test_a_single_reading_gives_its_own_constant():
    table = hc2_flow_table({(CP, I): 0.8})
    used = table[(PP, III)].used
    assert used.circuit_k == 2.344
    assert used.flow == _curve(PP, III, 0.8**-2 * 1.5).flow


# DHF-TEST: genesis-wp/ac-291
def test_curve_range_spans_the_single_and_combined_constants():
    table = hc2_flow_table(OWNER)
    constants = [_k(CP, I, 0.8), _k(PP, II, 1.1), _weighted_k(OWNER)]
    for key in ALL:
        if key in UNMODELED_KEYS:
            assert table[key].curve_range is None
            continue
        flows = [_curve(*key, k).flow for k in constants]
        assert table[key].curve_range == (min(flows), max(flows))
        used = table[key].used
        if used.source == "curve":
            low, high = table[key].curve_range
            assert low <= used.flow <= high


# DHF-TEST: genesis-wp/ac-291
def test_one_reading_gives_a_point_range_and_excludes_the_display():
    table = hc2_flow_table({(CP, I): 0.8})
    low, high = table[(CP, I)].curve_range
    assert low == high == pytest.approx(13.33, abs=0.01)
    assert table[(PP, II)].curve_range[0] == table[(PP, II)].curve_range[1] == table[(PP, II)].used.flow


# DHF-TEST: genesis-wp/ac-291
def test_an_unmodeled_row_with_a_reading_has_no_range():
    table = hc2_flow_table({**OWNER, (CC, II): 1.0})
    assert table[(CC, II)].used.source == "display"
    assert table[(CC, II)].curve_range is None


# DHF-TEST: genesis-wp/ac-292
def test_without_a_constant_rows_are_not_configured_or_not_modeled():
    for readings in ({}, {(CC, I): 1.2, (CC, II): 0.9}):
        table = hc2_flow_table(readings)
        for key in ALL:
            if key in readings:
                continue
            reason = NOT_MODELED if key in UNMODELED_KEYS else NOT_CONFIGURED
            assert table[key] == Hc2FlowRow(Hc2PumpFlow(None, reason_code=reason), None)


# DHF-TEST: genesis-wp/ac-292
def test_unmodeled_rows_stay_not_modeled_with_other_readings():
    table = hc2_flow_table(OWNER)
    for key in UNMODELED_KEYS:
        assert table[key] == Hc2FlowRow(Hc2PumpFlow(None, reason_code=NOT_MODELED), None)


# DHF-TEST: genesis-wp/ac-293
@pytest.mark.parametrize(
    "readings",
    [
        {(CP, I): 0.0},
        {(CP, I): -0.1},
        {(CP, I): 3.6},
        {(CP, I): math.nan},
        {(CP, I): math.inf},
        {(CP, I): "0.8"},
        {(CP, I): True},
        {("constant_pressure", "iv"): 0.8},
        {(I, CP): 0.8},
        {(CP,): 0.8},
        {"constant_pressure": 0.8},
    ],
)
def test_invalid_readings_raise(readings):
    with pytest.raises(ValueError):
        hc2_flow_table(readings)


# DHF-TEST: genesis-wp/ac-293
def test_value_strings_are_accepted_as_keys():
    assert hc2_flow_table({("constant_pressure", "i"): 0.8}) == hc2_flow_table({(CP, I): 0.8})
