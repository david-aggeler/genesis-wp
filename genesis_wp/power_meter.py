"""Metered power input from an external electricity meter (requirement-62).

I/O-free and stateless. The caller reads the meter sensors and converts them to kW::

    metered_power [kW] = meter                  by default
                       = meter − subtract       with subtracting=True

An external meter covers the whole unit (compressor, circulation pumps, controls); input 158
consumed power does not. The value is exact arithmetic over measured inputs (origin computed),
rounded to 0.001 kW.

The value is None with a reason code (requirement-60): input_unavailable while the meter, or while
subtracting the second reading, is None or not a finite number (a bool or string included). The
unsubtracted meter is never returned in that case. conditions_not_met while the result is negative:
two meters sampled at different moments while the load switches.
"""

from __future__ import annotations

from dataclasses import dataclass

from .derived import _finite
from .provenance import CONDITIONS_NOT_MET, INPUT_UNAVAILABLE


@dataclass(frozen=True)
class MeteredPower:
    """Metered power [kW], or None with a reason code."""

    value: float | None
    reason_code: str | None = None


# DHF-REQ: genesis-wp/requirement-62
def metered_power(meter: float | None, subtract: float | None = None, *, subtracting: bool = False) -> MeteredPower:
    """``meter``, or ``meter`` − ``subtract`` when ``subtracting`` [kW] (ac-277 to ac-279)."""
    reading = _finite(meter)
    if reading is None:
        return MeteredPower(None, INPUT_UNAVAILABLE)
    if subtracting:
        other = _finite(subtract)
        reading = None if other is None else _finite(reading - other)
        if reading is None:
            return MeteredPower(None, INPUT_UNAVAILABLE)
    power = round(reading, 3)
    if power < 0:
        return MeteredPower(None, CONDITIONS_NOT_MET)
    return MeteredPower(power + 0.0)  # + 0.0 turns a rounded −0.0 into 0.0
