"""Heating circuit 2 circulation flow from the FR2 pump settings (requirement-63).

I/O-free and stateless. FR2 is the owner's Grundfos ALPHA2 GO 25-60 180; it has no register, so its
settings come from the consumer. Curve data are the XX-60 charts of the Grundfos ALPHA2 GO
installation and operating instructions (TM090145 to TM090147), read to about ±0.1 m and
±0.05 m³/h (genesis-wp interface_spec-10). The pump runs on H(Q) = min(setting curve, maximum curve).

- With a display flow: flow = display, head = H(display), circuit_k = head / display².
- Otherwise with a circuit curve constant k: the flow where H(Q) = k·Q², head = k·Q².
- Neither: None, not_configured. Constant curve I and II (only their shut-off heads are charted), or
  no crossing within the charted 0 … 3.85 m³/h: None, not_modeled.

hc2_flow_table (requirement-64) gives all nine settings from several display readings: a row with a
reading uses it; the others use the curve with a circuit curve constant combined from all readings.

Not modeled: AUTOADAPT, night setback and the GO app modes. Flow is reported in L/min for
:class:`genesis_wp.derived.HeatingCircuit2ReturnEstimator` (origin estimated, key ``hc2_circuit_flow``).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum

from .derived import _finite
from .provenance import NOT_CONFIGURED, NOT_MODELED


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


RATED_MAX_FLOW = 3.5  # m³/h, XX-60 rating
#: Maximum curve, (Q [m³/h], H [m]), linear between points.
MAX_CURVE = ((0.0, 5.9), (0.62, 6.1), (1.2, 4.6), (2.05, 3.0), (2.7, 2.0), (3.05, 1.55), (3.85, 0.7))
CHART_END = MAX_CURVE[-1][0]
#: Proportional pressure: (H at Q 0 [m], Q [m³/h], H [m]) where the line meets the maximum curve.
PROPORTIONAL = {PumpLevel.I: (1.0, 2.7, 2.0), PumpLevel.II: (1.5, 2.05, 3.0), PumpLevel.III: (2.3, 1.2, 4.6)}
CONSTANT = {PumpLevel.I: 1.5, PumpLevel.II: 3.0, PumpLevel.III: 4.5}  # constant pressure head [m]
_BISECTIONS = 60
#: Display resolution [m³/h] (relayed by wpe-ha-1; consistent with the readings 0.8 and 1.1).
DISPLAY_STEP = 0.1


@dataclass(frozen=True)
class Hc2PumpSettings:
    """FR2 settings. ``display_flow`` [m³/h] as the display shows it; ``circuit_k`` [m/(m³/h)²]."""

    mode: PumpMode
    level: PumpLevel
    display_flow: float | None = None
    circuit_k: float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "mode", _member(PumpMode, self.mode, "mode"))
        object.__setattr__(self, "level", _member(PumpLevel, self.level, "level"))
        if self.display_flow is not None:
            flow = _finite(self.display_flow)
            if flow is None or not 0 < flow <= RATED_MAX_FLOW:
                raise ValueError(f"display_flow must be a number in (0, {RATED_MAX_FLOW}] m³/h, "
                                 f"got {self.display_flow!r}")
            object.__setattr__(self, "display_flow", flow)
        if self.circuit_k is not None:
            k = _finite(self.circuit_k)
            if k is None or k <= 0:
                raise ValueError(f"circuit_k must be a positive finite number, got {self.circuit_k!r}")
            object.__setattr__(self, "circuit_k", k)


@dataclass(frozen=True)
class Hc2PumpFlow:
    """Circuit flow [L/min], head [m], source and circuit_k [m/(m³/h)²], or None with a reason code."""

    flow: float | None
    head: float | None = None
    source: str | None = None
    reason_code: str | None = None
    circuit_k: float | None = None


@dataclass(frozen=True)
class Hc2FlowRow:
    """One FR2 setting: the flow to use and the (low, high) curve flow range [L/min], or None."""

    used: Hc2PumpFlow
    curve_range: tuple[float, float] | None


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


def _setting_head(settings: Hc2PumpSettings, q: float) -> float | None:
    """Head [m] of the selected setting curve at ``q``, or None where it is not modeled."""
    if settings.mode is PumpMode.CONSTANT_PRESSURE:
        return CONSTANT[settings.level]
    if settings.mode is PumpMode.PROPORTIONAL_PRESSURE:
        h0, q_end, h_end = PROPORTIONAL[settings.level]
        return h0 + (h_end - h0) / q_end * q
    return _interpolate(MAX_CURVE, q) if settings.level is PumpLevel.III else None


def pump_head(settings: Hc2PumpSettings, q: float) -> float | None:
    """H(Q) [m] = min(setting curve, maximum curve) at ``q`` [m³/h], or None where not modeled."""
    head = _setting_head(settings, q)
    return None if head is None else min(head, _interpolate(MAX_CURVE, q))


def _crossing(settings: Hc2PumpSettings, k: float) -> float | None:
    """Q [m³/h] in [0, CHART_END] where H(Q) = k·Q², or None; H(0) > 0, so a sign change is a root."""
    if pump_head(settings, 0.0) is None or pump_head(settings, CHART_END) - k * CHART_END**2 > 0:
        return None
    low, high = 0.0, CHART_END
    for _ in range(_BISECTIONS):
        middle = (low + high) / 2
        if pump_head(settings, middle) - k * middle * middle > 0:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def _flow(q: float) -> float:
    return round(q * 1000 / 60, 2)


# DHF-REQ: genesis-wp/requirement-63
def hc2_circuit_flow(settings: Hc2PumpSettings) -> Hc2PumpFlow:
    """Heating circuit 2 flow [L/min] from the FR2 settings (ac-281 to ac-284)."""
    if settings.display_flow is not None:
        q = settings.display_flow
        head = pump_head(settings, q)
        if head is None:
            return Hc2PumpFlow(_flow(q), None, "display")
        return Hc2PumpFlow(_flow(q), round(head, 2), "display", None, round(head / (q * q), 3))
    if settings.circuit_k is None:
        return Hc2PumpFlow(None, reason_code=NOT_CONFIGURED)
    q = _crossing(settings, settings.circuit_k)
    if q is None:
        return Hc2PumpFlow(None, reason_code=NOT_MODELED)
    return Hc2PumpFlow(_flow(q), round(settings.circuit_k * q * q, 2), "curve", None, settings.circuit_k)


def _reading_constant(settings: Hc2PumpSettings) -> tuple[float, float] | None:
    """(k, weight) of a display reading, or None on an unmodeled setting.

    The weight is 1 / w², w half the spread of k over the display rounding band q ± DISPLAY_STEP / 2,
    its lower end at least q / 2.
    """
    q = settings.display_flow
    if pump_head(settings, q) is None:
        return None
    low = max(q - DISPLAY_STEP / 2, q / 2)
    high = q + DISPLAY_STEP / 2

    def k_at(x: float) -> float:
        return pump_head(settings, x) / (x * x)

    half_width = abs(k_at(low) - k_at(high)) / 2
    return k_at(q), 1.0 / half_width**2


def _parse_readings(readings: Mapping) -> dict[tuple[PumpMode, PumpLevel], Hc2PumpSettings]:
    if not isinstance(readings, Mapping):
        raise ValueError(f"readings must be a mapping, got {readings!r}")
    parsed = {}
    for key, reading in readings.items():
        if not isinstance(key, tuple) or len(key) != 2:
            raise ValueError(f"reading key must be a (mode, level) pair, got {key!r}")
        settings = Hc2PumpSettings(key[0], key[1], display_flow=reading)
        parsed[(settings.mode, settings.level)] = settings
    return parsed


def _curve_row(mode: PumpMode, level: PumpLevel, constants: list[float], combined: float) -> Hc2FlowRow:
    used = hc2_circuit_flow(Hc2PumpSettings(mode, level, circuit_k=combined))
    if used.flow is not None:
        used = replace(used, circuit_k=round(combined, 3))
    flows = [hc2_circuit_flow(Hc2PumpSettings(mode, level, circuit_k=k)).flow for k in [*constants, combined]]
    flows = [flow for flow in flows if flow is not None]
    return Hc2FlowRow(used, (min(flows), max(flows)) if flows else None)


# DHF-REQ: genesis-wp/requirement-64
def hc2_flow_table(readings: Mapping) -> dict[tuple[PumpMode, PumpLevel], Hc2FlowRow]:
    """All nine FR2 settings from display readings [m³/h] keyed by (mode, level) (ac-289 to ac-293).

    The combined circuit constant is the inverse-variance weighted mean of the single-reading
    constants, so it lies within them; curve_range is the envelope of the setting's curve flows under
    the single constants and the combined one.
    """
    parsed = _parse_readings(readings)
    weighted = [c for c in (_reading_constant(s) for s in parsed.values()) if c is not None]
    constants = [k for k, _ in weighted]
    combined = sum(k * w for k, w in weighted) / sum(w for _, w in weighted) if weighted else None
    return {(mode, level): _table_row(mode, level, parsed.get((mode, level)), constants, combined)
            for mode in PumpMode for level in PumpLevel}


def _table_row(mode, level, reading: Hc2PumpSettings | None, constants: list[float],
               combined: float | None) -> Hc2FlowRow:
    modeled = pump_head(Hc2PumpSettings(mode, level), 0.0) is not None
    row = _curve_row(mode, level, constants, combined) if modeled and combined is not None else None
    if reading is not None:
        return Hc2FlowRow(hc2_circuit_flow(reading), row.curve_range if row else None)
    if row is not None:
        return row
    return Hc2FlowRow(Hc2PumpFlow(None, reason_code=NOT_CONFIGURED if modeled else NOT_MODELED), None)
