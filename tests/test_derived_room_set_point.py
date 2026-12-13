"""Derived heating circuit 2 room set point from the HC2 curve shift (requirement-53).

Hermetic: the derivation takes update dicts and a reference, and needs no device and no emulator.
"""

from __future__ import annotations

import logging
import math

import pytest

from genesis_wp.derived import (
    DERIVED_HC2_ROOM_SET_POINT,
    HC2_CURVE,
    Hc2RoomSetPoint,
    Hc2RoomSetPointReference,
    derive_hc2_room_set_point,
    hc2_room_set_point_reference,
)

pytestmark = pytest.mark.unit

# Holding 109-115 on the owner's plant at 21.0 °C (formal_review-3).
CURVE = (23.0, 28.0, 30.0, 33.0, 35.0, 40.0, 44.0)
REFERENCE = Hc2RoomSetPointReference(21.0, CURVE)


def update(curve=CURVE, **extra) -> dict:
    data = dict(zip(HC2_CURVE, curve))
    data["input_outdoor_temperature"] = 3.5
    data.update(extra)
    return data


def shifted(k: float) -> tuple[float, ...]:
    return tuple(point + k for point in CURVE)


def warnings(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "genesis_wp.derived" and r.levelno == logging.WARNING]


def test_the_curve_is_holding_109_to_115_in_address_order():
    assert HC2_CURVE == tuple(f"holding_set_point_curve_y_coordinate_{i}_mix_valve_1" for i in range(1, 8))
    assert DERIVED_HC2_ROOM_SET_POINT == "derived_hc2_room_set_point"


# DHF-REQ: genesis-wp/requirement-53  DHF-TEST: genesis-wp/ac-215
@pytest.mark.parametrize("k", [0, 1, 2, 4, -1, -3])
def test_a_uniform_whole_kelvin_shift_adds_to_the_reference(k):
    result = derive_hc2_room_set_point(update(shifted(k)), REFERENCE)
    assert result == Hc2RoomSetPoint(21.0 + k, 20.0 + k, 22.0 + k, 1.0, None)
    assert result.unit == "°C"


# DHF-REQ: genesis-wp/requirement-53  DHF-TEST: genesis-wp/ac-215
def test_scale_100_noise_inside_the_tolerance_still_counts_as_whole():
    curve = tuple(p + 2 + (0.004 if i % 2 else -0.004) for i, p in enumerate(CURVE))
    assert derive_hc2_room_set_point(update(curve), REFERENCE).value == 23.0


# DHF-REQ: genesis-wp/requirement-53  DHF-TEST: genesis-wp/ac-216
def test_no_reference_is_none_with_a_reason(caplog):
    result = derive_hc2_room_set_point(update(), None)
    assert (result.value, result.low, result.high) == (None, None, None)
    assert "reference" in result.reason
    assert not warnings(caplog)


# DHF-REQ: genesis-wp/requirement-53  DHF-TEST: genesis-wp/ac-216
@pytest.mark.parametrize("bad", ["missing", None, math.nan, math.inf, "23", True])
def test_a_missing_or_non_finite_curve_point_is_none_with_a_reason(bad, caplog):
    data = update()
    if bad == "missing":
        del data[HC2_CURVE[3]]
    else:
        data[HC2_CURVE[3]] = bad
    result = derive_hc2_room_set_point(data, REFERENCE)
    assert (result.value, result.low, result.high) == (None, None, None)
    assert HC2_CURVE[3] in result.reason
    assert not warnings(caplog)


# DHF-REQ: genesis-wp/requirement-53  DHF-TEST: genesis-wp/ac-216
@pytest.mark.parametrize("curve, cause", [
    ((24.0, 29.0, 31.0, 34.0, 36.0, 41.0, 46.0), "not uniform"),  # one point edited
    (shifted(0.5), "not a whole kelvin"),
])
def test_an_edited_curve_is_none_and_warns_once(curve, cause, caplog):
    with caplog.at_level(logging.WARNING, logger="genesis_wp.derived"):
        result = derive_hc2_room_set_point(update(curve), REFERENCE)
    assert (result.value, result.low, result.high) == (None, None, None)
    assert cause in result.reason
    records = warnings(caplog)
    assert len(records) == 1
    assert "no longer matches the reference" in records[0].getMessage()


# DHF-REQ: genesis-wp/requirement-53  DHF-TEST: genesis-wp/ac-217
@pytest.mark.parametrize("room", [21.0, 22.5, 19.5])
def test_the_helper_snapshots_the_curve_and_derives_back_the_set_point(room):
    data = update(shifted(3))
    reference = hc2_room_set_point_reference(data, room)
    assert reference == Hc2RoomSetPointReference(room, shifted(3))
    assert derive_hc2_room_set_point(data, reference).value == room


# DHF-REQ: genesis-wp/requirement-53  DHF-TEST: genesis-wp/ac-217
@pytest.mark.parametrize("bad", ["missing", None, math.nan, -math.inf])
def test_the_helper_rejects_a_bad_curve_point(bad):
    data = update()
    if bad == "missing":
        del data[HC2_CURVE[0]]
    else:
        data[HC2_CURVE[0]] = bad
    with pytest.raises(ValueError, match=HC2_CURVE[0]):
        hc2_room_set_point_reference(data, 21.0)


# DHF-REQ: genesis-wp/requirement-53  DHF-TEST: genesis-wp/ac-217
@pytest.mark.parametrize("room", [None, True, "21", math.nan, math.inf])
def test_the_helper_rejects_a_bad_set_point(room):
    with pytest.raises(ValueError, match="room_set_point"):
        hc2_room_set_point_reference(update(), room)


@pytest.mark.parametrize("curve", [CURVE[:6], (*CURVE[:6], math.nan), (*CURVE[:6], None)])
def test_a_hand_built_reference_is_validated(curve):
    with pytest.raises(ValueError, match="curve"):
        Hc2RoomSetPointReference(21.0, curve)
