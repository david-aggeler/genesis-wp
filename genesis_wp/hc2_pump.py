"""Heating circuit 2 circulation flow from the measured FR2 model (requirement-65).

I/O-free and stateless. FR2 is the owner's Grundfos ALPHA2 GO 25-60 180; it has no register, so the
consumer supplies the active setting and the number of open zone valves. The pump runs on
H(Q) = min(setting curve, maximum curve); the circuit on H = k(n)·Q² with
k(n) = series_k + 1 / (first_loop + loop·(n − 1))²: a shared series resistance plus n parallel loops,
the first (the always-open bathroom) weaker.

Measured on one plant: the curves and :data:`OWNER_CIRCUIT` are fitted to the owner's display
readings of 2027-01-01 (all 11 valves open, bathroom only, and 8 open), relayed by genesis-wp-ha; see
genesis-wp interface_spec-10. The proportional and constant pressure lines are the manual's XX-60
charts (TM090145 to TM090147); the maximum curve is lowered to the readings; constant curve I and II
are measured up to 0.6 and 1.3 m³/h and estimated beyond. Every reading is reproduced within one
display step (0.1 m³/h, 0.1 m) except constant curve I with 11 open (model 0.70, display 0.6 m³/h).
Another plant passes its own :class:`Hc2Circuit`; a different valve total is never scaled.

Chart data (requirement-66): :func:`pump_curve` and :func:`circuit_curve` give (Q, H) points for a
head over flow diagram; :data:`OWNER_READINGS` holds the readings the model is fitted to.

Not modeled: AUTOADAPT, night setback and the GO app modes. Flow is reported in L/min for
:class:`genesis_wp.derived.HeatingCircuit2ReturnEstimator` (origin estimated, key ``hc2_circuit_flow``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from typing import NamedTuple

from .derived import _finite
from .provenance import NO_OPEN_VALVES, NOT_MODELED


class PumpMode(StrEnum):
    """Control mode on the FR2 panel; values are stable translation keys."""

    PROPORTIONAL_PRESSURE = "proportional_pressure"
    CONSTANT_PRESSURE = "constant_pressure"
    CONSTANT_CURVE = "constant_curve"


class PumpLevel(StrEnum):
    """Setting I, II or III on the FR2 panel; values are stable translation keys."""

    I = "i"  # noqa: E741 - the panel's name
    II = "ii"
    III = "iii"


#: Maximum curve, (Q [m³/h], H [m]), linear between points; lowered to the readings up to 1.5 m³/h.
MAX_CURVE = ((0.0, 5.9), (0.62, 5.9), (1.2, 4.5), (1.5, 3.85), (2.05, 3.0), (2.7, 2.0), (3.05, 1.55),
             (3.85, 0.7))
CHART_END = MAX_CURVE[-1][0]
#: Proportional pressure: (H at Q 0 [m], Q [m³/h], H [m]) where the line meets the maximum curve.
PROPORTIONAL = {PumpLevel.I: (1.0, 2.7, 2.0), PumpLevel.II: (1.5, 2.05, 3.0), PumpLevel.III: (2.3, 1.2, 4.6)}
CONSTANT = {PumpLevel.I: 1.5, PumpLevel.II: 3.0, PumpLevel.III: 4.5}  # constant pressure head [m]
#: Constant curve I and II, (Q [m³/h], H [m]); measured to 0.6 and 1.3 m³/h, estimated beyond.
CONSTANT_CURVE = {
    PumpLevel.I: ((0.0, 1.0), (0.6, 0.9), (0.9, 0.75), (1.5, 0.3)),
    PumpLevel.II: ((0.0, 3.0), (0.1, 2.95), (1.3, 2.7), (2.0, 2.2)),
    PumpLevel.III: MAX_CURVE,
}
_BISECTIONS = 60
_DIGITS = 4  # chart point rounding: 0.1 mm head, 0.1 L/h flow
_CIRCUIT_POINTS = 25


def _count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass(frozen=True)
class Hc2Circuit:
    """Circuit curve H = k(n)·Q²: ``total_valves`` zone valves, ``series_k`` [m/(m³/h)²] and the loop
    conductances ``first_loop`` and ``loop`` [m³/h/√m]."""

    total_valves: int
    series_k: float
    first_loop: float
    loop: float

    def __post_init__(self) -> None:
        if not _count(self.total_valves) or self.total_valves < 1:
            raise ValueError(f"total_valves must be a positive int, got {self.total_valves!r}")
        series_k = _finite(self.series_k)
        if series_k is None or series_k < 0:
            raise ValueError(f"series_k must be a finite number ≥ 0, got {self.series_k!r}")
        object.__setattr__(self, "series_k", series_k)
        for name in ("first_loop", "loop"):
            value = _finite(getattr(self, name))
            if value is None or value <= 0:
                raise ValueError(f"{name} must be a positive finite number, got {getattr(self, name)!r}")
            object.__setattr__(self, name, value)


#: The owner's heating circuit 2, 11 zone valves; fitted by genesis-wp-ha to the 2027-01-01 readings.
OWNER_CIRCUIT = Hc2Circuit(total_valves=11, series_k=1.30, first_loop=0.05, loop=0.15)


class Hc2Reading(NamedTuple):
    """One FR2 display reading: open zone valves, setting, flow [m³/h] and head [m]."""

    open_valves: int
    mode: PumpMode
    level: PumpLevel
    flow: float
    head: float


_PP, _CP, _CC = PumpMode.PROPORTIONAL_PRESSURE, PumpMode.CONSTANT_PRESSURE, PumpMode.CONSTANT_CURVE
_I, _II, _III = PumpLevel.I, PumpLevel.II, PumpLevel.III
#: Owner display readings of 2027-01-01 (11 and 1 open) and of 2026-11-19, 2026-11-21 and 2027-01-01
#: (8 open), relayed by genesis-wp-ha; a displayed range is stored as its midpoint (interface_spec-10).
#: The last entry, constant curve I with 11 open, is the one the model misses (0.70 m³/h).
OWNER_READINGS = (
    Hc2Reading(11, _PP, _I, 0.9, 1.4), Hc2Reading(11, _PP, _II, 1.2, 2.3), Hc2Reading(11, _PP, _III, 1.5, 3.85),
    Hc2Reading(11, _CP, _I, 0.9, 1.45), Hc2Reading(11, _CP, _II, 1.3, 2.95), Hc2Reading(11, _CP, _III, 1.5, 3.85),
    Hc2Reading(11, _CC, _II, 1.3, 2.7), Hc2Reading(11, _CC, _III, 1.5, 3.85),
    Hc2Reading(1, _PP, _I, 0.0, 1.05), Hc2Reading(1, _PP, _II, 0.05, 1.5), Hc2Reading(1, _PP, _III, 0.1, 2.5),
    Hc2Reading(1, _CP, _I, 0.05, 1.45), Hc2Reading(1, _CP, _II, 0.1, 2.9), Hc2Reading(1, _CP, _III, 0.1, 4.45),
    Hc2Reading(1, _CC, _I, 0.05, 1.0), Hc2Reading(1, _CC, _II, 0.1, 2.95), Hc2Reading(1, _CC, _III, 0.15, 5.9),
    Hc2Reading(8, _CP, _I, 0.8, 1.4), Hc2Reading(8, _PP, _II, 1.1, 2.3), Hc2Reading(8, _PP, _II, 1.0, 2.2),
    Hc2Reading(11, _CC, _I, 0.6, 0.9),
)


@dataclass(frozen=True)
class Hc2PumpFlow:
    """Circuit flow [L/min], head [m] and source, or None with a reason code."""

    flow: float | None
    head: float | None = None
    source: str | None = None
    reason_code: str | None = None


def _member(enum, value, name: str):
    """``value`` as a member of ``enum``: the member itself or its value string, never another enum's."""
    if isinstance(value, enum):
        return value
    if isinstance(value, str) and not isinstance(value, StrEnum) and value in enum._value2member_map_:
        return enum(value)
    raise ValueError(f"{name} must be one of {[m.value for m in enum]}, got {value!r}")


def _interpolate(points, q: float) -> float:
    for (q0, h0), (q1, h1) in zip(points, points[1:]):
        if q <= q1:
            return h0 + (h1 - h0) * (q - q0) / (q1 - q0)
    return points[-1][1]


def _curve_end(mode: PumpMode, level: PumpLevel) -> float:
    """Largest flow [m³/h] the setting curve is defined for."""
    return CONSTANT_CURVE[level][-1][0] if mode is PumpMode.CONSTANT_CURVE else CHART_END


def _setting_head(mode: PumpMode, level: PumpLevel, q: float) -> float:
    if mode is PumpMode.CONSTANT_PRESSURE:
        return CONSTANT[level]
    if mode is PumpMode.PROPORTIONAL_PRESSURE:
        h0, q_end, h_end = PROPORTIONAL[level]
        return h0 + (h_end - h0) / q_end * q
    return _interpolate(CONSTANT_CURVE[level], q)


def pump_head(mode, level, q: float) -> float | None:
    """H(Q) [m] = min(setting curve, maximum curve) at ``q`` [m³/h], None beyond the setting curve."""
    mode, level = _member(PumpMode, mode, "mode"), _member(PumpLevel, level, "level")
    if not 0 <= q <= _curve_end(mode, level):
        return None
    return min(_setting_head(mode, level, q), _interpolate(MAX_CURVE, q))


def _breakpoints(mode: PumpMode, level: PumpLevel, end: float) -> list[float]:
    """Flows where the setting or the maximum curve bends, plus where the two cross, in [0, end]."""
    setting = [q for q, _ in CONSTANT_CURVE[level]] if mode is PumpMode.CONSTANT_CURVE else []
    flows = sorted({0.0, end, *setting, *(q for q, _ in MAX_CURVE if q <= end)})
    crossings = []
    for low, high in zip(flows, flows[1:]):
        d_low = _setting_head(mode, level, low) - _interpolate(MAX_CURVE, low)
        d_high = _setting_head(mode, level, high) - _interpolate(MAX_CURVE, high)
        if d_low * d_high < 0:
            crossings.append(low - d_low * (high - low) / (d_high - d_low))
    return sorted(flows + crossings)


def _collinear(a, b, c) -> bool:
    return abs((b[1] - a[1]) * (c[0] - a[0]) - (c[1] - a[1]) * (b[0] - a[0])) < 1e-9


# DHF-REQ: genesis-wp/requirement-66
def pump_curve(mode, level) -> tuple[tuple[float, float], ...]:
    """(Q [m³/h], H [m]) points of :func:`pump_head` from 0 to the setting curve end (ac-299).

    Every bend of min(setting curve, maximum curve) is a point, so straight lines between the points
    reproduce pump_head; points on a straight run are left out. Values rounded to 4 decimals.
    """
    mode, level = _member(PumpMode, mode, "mode"), _member(PumpLevel, level, "level")
    points = [(q, pump_head(mode, level, q)) for q in _breakpoints(mode, level, _curve_end(mode, level))]
    kept = [points[0]]
    for point, following in zip(points[1:], points[2:]):
        if not _collinear(kept[-1], point, following):
            kept.append(point)
    kept.append(points[-1])
    return tuple((round(q, _DIGITS), round(h, _DIGITS)) for q, h in kept)


def circuit_curve(open_valves: int, circuit: Hc2Circuit = OWNER_CIRCUIT) -> tuple[tuple[float, float], ...]:
    """25 (Q [m³/h], H [m]) points of H = k(n)·Q² from 0 to CHART_END or the largest head of
    MAX_CURVE, whichever comes first (ac-300); ValueError as :func:`circuit_k` (ac-301)."""
    k = circuit_k(open_valves, circuit)
    end = min(CHART_END, math.sqrt(max(h for _, h in MAX_CURVE) / k))
    flows = [round(end * step / (_CIRCUIT_POINTS - 1), _DIGITS) for step in range(_CIRCUIT_POINTS)]
    return tuple((q, round(k * q * q, _DIGITS)) for q in flows)


def circuit_k(open_valves: int, circuit: Hc2Circuit = OWNER_CIRCUIT) -> float:
    """k(n) [m/(m³/h)²] for ``open_valves`` ≥ 1 open zone valves."""
    _check_valves(open_valves, circuit)
    if open_valves == 0:
        raise ValueError("circuit_k needs at least one open valve")
    return circuit.series_k + 1.0 / (circuit.first_loop + circuit.loop * (open_valves - 1)) ** 2


def _check_valves(open_valves, circuit: Hc2Circuit) -> None:
    if not isinstance(circuit, Hc2Circuit):
        raise ValueError(f"circuit must be an Hc2Circuit, got {circuit!r}")
    if not _count(open_valves) or not 0 <= open_valves <= circuit.total_valves:
        raise ValueError(f"open_valves must be an int in 0 … {circuit.total_valves}, got {open_valves!r}")


def _crossing(mode: PumpMode, level: PumpLevel, k: float) -> float | None:
    """Q [m³/h] where H(Q) = k·Q² within the setting curve, or None; H(0) > 0, so a sign change is a root."""
    end = _curve_end(mode, level)
    if pump_head(mode, level, end) - k * end * end > 0:
        return None
    low, high = 0.0, end
    for _ in range(_BISECTIONS):
        middle = (low + high) / 2
        if pump_head(mode, level, middle) - k * middle * middle > 0:
            low = middle
        else:
            high = middle
    return (low + high) / 2


# DHF-REQ: genesis-wp/requirement-65
def hc2_circuit_flow(mode, level, open_valves: int, circuit: Hc2Circuit = OWNER_CIRCUIT) -> Hc2PumpFlow:
    """Heating circuit 2 flow [L/min] and head [m] for an FR2 setting and open valve count (ac-294 to ac-296).

    ``mode`` and ``level`` take the enum or its value string. 0 open valves: None, ``no_open_valves``;
    no crossing within the setting curve (only for another circuit): None, ``not_modeled``.
    """
    mode, level = _member(PumpMode, mode, "mode"), _member(PumpLevel, level, "level")
    _check_valves(open_valves, circuit)
    if open_valves == 0:
        return Hc2PumpFlow(None, reason_code=NO_OPEN_VALVES)
    k = circuit_k(open_valves, circuit)
    q = _crossing(mode, level, k)
    if q is None:
        return Hc2PumpFlow(None, reason_code=NOT_MODELED)
    return Hc2PumpFlow(round(q * 1000 / 60, 2), round(k * q * q, 2), "model")
