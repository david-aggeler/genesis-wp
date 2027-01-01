"""Ground loop values: brine temperature difference and heat extracted from the ground (requirement-61).

I/O-free and stateless. The caller passes ``client.data`` and ``client.unread`` of one update::

    brine_temperature_difference [K] = input 10 brine in − input 11 brine out    while discrete input 218 is on
    ground_heat [kW]                 = input 157 heat output − input 158 consumed power
                                       while discrete input 199 is on and the result is positive

The difference is exact arithmetic (origin computed). Without brine flow it describes no heat
transfer, so it is None while the brine pump stands still. Ground heat assumes all electrical input
in input 158 enters the refrigerant circuit, so it is an estimate (origin estimated) and, given an
accurate input 157, a lower bound: if only a share η ≤ 1 of 158 enters, the heat taken from the
brine is 157 − η·158 ≥ 157 − 158 (issue-47). It is the brine energy balance the brine FlowEstimator rests on (requirement-31), so a
flow × ΔT product would only return the same value.

Each value is None with a reason code (requirement-60): conditions_not_met while the gate signal is
off or ground heat is not positive, input_unavailable while an input or the gate signal is missing,
unread, None or not a number. Values are rounded to 0.01, the registers' resolution.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass

from . import const as c
from .derived import _finite
from .provenance import CONDITIONS_NOT_MET, INPUT_UNAVAILABLE

BRINE_PUMP = c.ATTR_DINPUT_BRINE_PUMP_ON_OFF_CONTROL  # discrete input 218
BRINE_IN = c.ATTR_INPUT_BRINE_IN_TEMPERATURE  # input 10, from the ground
BRINE_OUT = c.ATTR_INPUT_BRINE_OUT_TEMPERATURE  # input 11, to the ground
COMPRESSOR = c.ATTR_DINPUT_COMPRESSOR_CONTROL_SIGNAL  # discrete input 199
HEAT_OUTPUT = c.ATTR_INPUT_CURRENT_POWER_OUTPUT  # input 157
CONSUMED_POWER = c.ATTR_INPUT_CURRENT_CONSUMED_POWER  # input 158


@dataclass(frozen=True)
class GroundLoopValue:
    """A ground loop value, or None with a reason code."""

    value: float | None
    reason_code: str | None = None


def _gate(data: Mapping, unread: Collection, key: str) -> str | None:
    """Reason code why the gate signal ``key`` blocks the value, or None when it is on."""
    flag = None if key in unread else data.get(key)
    if flag is True:
        return None
    return CONDITIONS_NOT_MET if flag is False else INPUT_UNAVAILABLE


def _difference(data: Mapping, unread: Collection, plus: str, minus: str) -> float | None:
    if plus in unread or minus in unread:
        return None
    a, b = _finite(data.get(plus)), _finite(data.get(minus))
    if a is None or b is None:
        return None
    return _finite(a - b)


def _value(data: Mapping, unread: Collection, gate: str, plus: str, minus: str) -> GroundLoopValue | float:
    """The difference ``plus`` − ``minus`` while ``gate`` is on, else the None result."""
    difference = _difference(data, unread, plus, minus)
    if difference is None:
        return GroundLoopValue(None, INPUT_UNAVAILABLE)
    reason = _gate(data, unread, gate)
    if reason is not None:
        return GroundLoopValue(None, reason)
    return difference


# DHF-REQ: genesis-wp/requirement-61
def brine_temperature_difference(data: Mapping, unread: Collection = frozenset()) -> GroundLoopValue:
    """Brine in minus brine out [K] while the brine pump runs (ac-273, ac-274)."""
    result = _value(data, unread, BRINE_PUMP, BRINE_IN, BRINE_OUT)
    return result if isinstance(result, GroundLoopValue) else GroundLoopValue(round(result, 2))


# DHF-REQ: genesis-wp/requirement-61
def ground_heat(data: Mapping, unread: Collection = frozenset()) -> GroundLoopValue:
    """Heat output minus consumed power [kW] while the compressor runs and the result is positive (ac-275)."""
    result = _value(data, unread, COMPRESSOR, HEAT_OUTPUT, CONSUMED_POWER)
    if isinstance(result, GroundLoopValue):
        return result
    heat = round(result, 2)
    return GroundLoopValue(heat) if heat > 0 else GroundLoopValue(None, CONDITIONS_NOT_MET)
