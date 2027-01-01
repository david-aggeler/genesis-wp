"""Metered power input from an external electricity meter (requirement-62)."""

from __future__ import annotations

import math

import pytest

from genesis_wp.const import MODEL_NAMES
from genesis_wp.power_meter import MeteredPower, metered_power
from genesis_wp.provenance import COMPUTED, CONDITIONS_NOT_MET, INPUT_UNAVAILABLE, REASONS, value_origin

BAD = [None, True, False, "1.0", math.nan, math.inf, -math.inf, 10**400]


# DHF-REQ: genesis-wp/requirement-62  DHF-TEST: genesis-wp/ac-277
@pytest.mark.unit
def test_metered_power_value():
    assert metered_power(1.23456) == MeteredPower(1.235, None)
    assert metered_power(1.23456, 0.0784, subtracting=True) == MeteredPower(1.156, None)
    assert metered_power(1.23456, 0.0784) == MeteredPower(1.235, None)
    assert metered_power(2, 1, subtracting=True) == MeteredPower(1.0, None)


# DHF-REQ: genesis-wp/requirement-62  DHF-TEST: genesis-wp/ac-277
@pytest.mark.unit
def test_subtract_is_ignored_when_not_subtracting():
    for bad in BAD:
        assert metered_power(1.0, bad) == MeteredPower(1.0, None)


# DHF-REQ: genesis-wp/requirement-62  DHF-TEST: genesis-wp/ac-278
@pytest.mark.unit
@pytest.mark.parametrize("bad", BAD)
def test_missing_reading_is_input_unavailable(bad):
    assert metered_power(bad) == MeteredPower(None, INPUT_UNAVAILABLE)
    assert metered_power(bad, 0.1, subtracting=True) == MeteredPower(None, INPUT_UNAVAILABLE)
    assert metered_power(1.0, bad, subtracting=True) == MeteredPower(None, INPUT_UNAVAILABLE)


# DHF-REQ: genesis-wp/requirement-62  DHF-TEST: genesis-wp/ac-278
@pytest.mark.unit
def test_missing_subtract_defaults_to_input_unavailable():
    assert metered_power(1.0, subtracting=True) == MeteredPower(None, INPUT_UNAVAILABLE)


# DHF-REQ: genesis-wp/requirement-62  DHF-TEST: genesis-wp/ac-279
@pytest.mark.unit
def test_negative_result_is_conditions_not_met():
    assert metered_power(0.5, 0.6, subtracting=True) == MeteredPower(None, CONDITIONS_NOT_MET)
    assert metered_power(-0.01) == MeteredPower(None, CONDITIONS_NOT_MET)


# DHF-REQ: genesis-wp/requirement-62  DHF-TEST: genesis-wp/ac-279
@pytest.mark.unit
def test_zero_is_a_value():
    for result in (metered_power(0.0), metered_power(0.6, 0.6, subtracting=True), metered_power(-0.0004)):
        assert result == MeteredPower(0.0, None)
        assert math.copysign(1.0, result.value) == 1.0


# DHF-REQ: genesis-wp/requirement-62  DHF-TEST: genesis-wp/ac-280
@pytest.mark.unit
def test_metered_power_origin():
    assert INPUT_UNAVAILABLE in REASONS and CONDITIONS_NOT_MET in REASONS
    for model in MODEL_NAMES:
        assert value_origin(model, "metered_power") == COMPUTED
