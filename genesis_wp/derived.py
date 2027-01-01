"""Derived flow estimates for the condenser loop and the brine loop (requirement-31).

No register reports a flow. A loop's volumetric flow follows from an energy balance over a
sliding window of library update dicts::

    flow [L/min] = 60 × Σ P·dt / (ρ · cp · Σ ΔT·dt)

with P the loop's heat [kW], ΔT its temperature difference [K], ρ [kg/L] and cp
[kJ/(kg·K)] its fluid. The ratio of sums weights each sample by its own ΔT, so one sample
with a small ΔT cannot drive the result toward infinity. The window must cover
``window_s`` of uninterrupted compressor running and its mean ΔT must reach
``min_delta_t``; otherwise there is no calculated value. Uninterrupted means every sample
is running with valid heat and a positive ΔT, and no two consecutive samples are more than
``max_gap_s`` apart (``max_gap_s`` < ``window_s``); anything else restarts the window. So does a timestamp earlier than the
previous one (a clock step back); a repeated timestamp is dropped.

Each window of ``window_s`` updates a calibration factor [L/min per %]: an exponential mean
of the window's flow over the window's time-weighted mean pump speed, once per window so its
time constant does not depend on the poll rate. Without a calculated value, a calibrated
estimator reports factor × pump speed ("pump_speed"); an uncalibrated one reports None
("unknown"). A value that is not finite or lies outside 0 … ``max_flow`` is never reported.

A consumer that persisted :attr:`FlowEstimator.calibration` can pass it back as the
``calibration`` seed after a restart: the seeded estimator reports factor × pump speed right
away, and its first calculated window blends into the seed like into a learned factor.

:class:`HeatingCircuit2ReturnEstimator` derives the heating circuit 2 return temperature,
which has no sensor, from a buffer energy balance over a window (requirement-45)::

    Q_hc2 [kW] = Q_condenser − V_buffer · ρ · cp · d mean(T31, T33)/dt
    T_return   = mean T32 − Q_hc2 / (flow_hc2 / 60 · ρ · cp)

It holds only where all condenser heat goes into the buffer or to heating circuit 2 (no hot
water, no other consumer), so the consumer constructs it only for such a plant and supplies
the buffer volume and the circuit flow; neither is a register.

With each return estimate it also reports the flows of the mixer legs [L/min]
(requirement-51). The mixing energy balance gives the hot-port share without the valve
position, and mass balance gives the rest::

    hot port (TR9 B -> TR12/13) = 60 · Q_hc2 / (ρ · cp · (mean T33 − T_return))
    bypass                      = flow_hc2 − hot port
    room return into the buffer = hot port
    buffer bottom -> heat pump  = condenser flow
    either-way stub             = condenser flow − hot port   (+ heat pump -> buffer, − buffer -> mixer)

T33 stands for the temperature at the hot inlet (TR9 port B): it sits at the T-piece, so while
the compressor runs it is the mixed value of condenser output and buffer top water.

:func:`derive_hc2_room_set_point` derives the heating circuit 2 room set point, which has no
register (requirement-53). A room set point change moves all seven HC2 curve points (holding
109-115) by the same whole kelvin, 1 K per K, rounded half to even against a reference the
controller keeps hidden (formal_review-3). Against a calibration pair the consumer supplies
(the set point shown on the display and the curve at that moment)::

    value = reference set point + uniform whole-kelvin shift of holding 109-115

Resolution is 1 K. The rounding hides up to 0.5 K and the hidden reference can sit 0.5 K off
the displayed value at calibration, so the bounds are value ± 1 K.

The module performs no Modbus I/O: the consumer feeds it the dicts ``ThermiaGenesis``
returns, with a monotonic timestamp, and owns the estimator's state. It never raises on data.
"""

from __future__ import annotations

import logging
import math
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field

from .const import (
    ATTR_INPUT_FIRST_PRIORITISED_DEMAND,
    KEY_ENUM,
    MODEL_NAMES,
    REGISTERS,
    ATTR_COIL_ENABLE_PASSIVE_COOLING,
    ATTR_DINPUT_COMPRESSOR_CONTROL_SIGNAL,
    ATTR_DINPUT_CONDENSER_PUMP_ON_OFF_CONTROL,
    ATTR_DINPUT_INDICATION_WHEN_MIXING_VALVE_1_IS_PRODUCING_PASSIVE_COOLING,
    ATTR_DINPUT_MIX_VALVE_1_CIRCULATION_PUMP_CONTROL_SIGNAL,
    ATTR_INPUT_BRINE_CIRCULATION_PUMP_SPEED,
    ATTR_INPUT_BRINE_IN_TEMPERATURE,
    ATTR_INPUT_BRINE_OUT_TEMPERATURE,
    ATTR_INPUT_COMPRESSOR_SPEED_RPM,
    ATTR_INPUT_CONDENSER_CIRCULATION_PUMP_SPEED,
    ATTR_INPUT_CONDENSER_IN_TEMPERATURE,
    ATTR_INPUT_CONDENSER_OUT_TEMPERATURE,
    ATTR_INPUT_CURRENT_CONSUMED_POWER,
    ATTR_INPUT_CURRENT_POWER_OUTPUT,
    ATTR_INPUT_BUFFER_TANK_TEMPERATURE,
    ATTR_HOLDING_SET_POINT_CURVE_Y_COORDINATE_1_MIX_VALVE_1,
    ATTR_HOLDING_SET_POINT_CURVE_Y_COORDINATE_2_MIX_VALVE_1,
    ATTR_HOLDING_SET_POINT_CURVE_Y_COORDINATE_3_MIX_VALVE_1,
    ATTR_HOLDING_SET_POINT_CURVE_Y_COORDINATE_4_MIX_VALVE_1,
    ATTR_HOLDING_SET_POINT_CURVE_Y_COORDINATE_5_MIX_VALVE_1,
    ATTR_HOLDING_SET_POINT_CURVE_Y_COORDINATE_6_MIX_VALVE_1,
    ATTR_HOLDING_SET_POINT_CURVE_Y_COORDINATE_7_MIX_VALVE_1,
    ATTR_INPUT_MIX_VALVE_1_SUPPLY_LINE_TEMPERATURE,
    ATTR_INPUT_SYSTEM_SUPPLY_LINE_TEMPERATURE,
)

from .provenance import (
    CALIBRATION_MISMATCH, CONDITIONS_NOT_MET, INPUT_UNAVAILABLE, NOT_CALIBRATED, WARMING_UP,
)

_LOGGER = logging.getLogger(__name__)

CALCULATED = "calculated"
PUMP_SPEED = "pump_speed"
UNKNOWN = "unknown"

#: Weight of a new calculated window in the calibration factor's exponential mean.
CALIBRATION_WEIGHT = 0.1
#: A pump speed [%] outside this range is not trusted.
PUMP_RANGE = (0.0, 100.0)


def _is_finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _finite(value) -> float | None:
    """``value`` as a float when it is a finite number, else None (also for an int too large for a float)."""
    if not _is_finite(value):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


@dataclass(frozen=True)
class Fluid:
    """Heat transfer fluid: specific heat capacity cp [kJ/(kg·K)] and density [kg/L]."""

    cp: float
    density: float
    source: str

    def __post_init__(self) -> None:
        for name in ("cp", "density"):
            value = getattr(self, name)
            if _finite(value) is None or value <= 0:
                raise ValueError(f"fluid {name} must be a positive finite number, got {value!r}")
        # Each factor can be valid while their product underflows to 0 or overflows to inf.
        product = self.density * self.cp
        if not math.isfinite(product) or product <= 0:
            raise ValueError(f"fluid density * cp must be a positive finite number, got {product!r}")

    @property
    def volumetric_heat_capacity(self) -> float:
        """ρ · cp [kJ/(L·K)]"""
        return self.density * self.cp


# DHF-REQ: genesis-wp/requirement-31
WATER = Fluid(4.18, 1.00, "water, textbook values")
BRINE_MEG25 = Fluid(
    3.80, 1.04,
    "25 % ethylene glycol per WPE-I installation manual 7.7.3 (borehole); textbook values at 0-10 °C, about ±3 %",
)


@dataclass(frozen=True)
class Loop:
    """Where a loop's heat [kW], temperature difference [K] and pump speed [%] come from.

    heat = ``heat_in`` − ``heat_out`` (``heat_out`` optional); ΔT = ``warm`` − ``cold``.
    """

    name: str
    heat_in: str
    heat_out: str | None
    warm: str
    cold: str
    pump: str
    fluid: Fluid


CONDENSER = Loop(
    "condenser", ATTR_INPUT_CURRENT_POWER_OUTPUT, None,
    ATTR_INPUT_CONDENSER_OUT_TEMPERATURE, ATTR_INPUT_CONDENSER_IN_TEMPERATURE,
    ATTR_INPUT_CONDENSER_CIRCULATION_PUMP_SPEED, WATER,
)
BRINE = Loop(
    "brine", ATTR_INPUT_CURRENT_POWER_OUTPUT, ATTR_INPUT_CURRENT_CONSUMED_POWER,
    ATTR_INPUT_BRINE_IN_TEMPERATURE, ATTR_INPUT_BRINE_OUT_TEMPERATURE,
    ATTR_INPUT_BRINE_CIRCULATION_PUMP_SPEED, BRINE_MEG25,
)


@dataclass(frozen=True)
class FlowEstimate:
    """A loop's flow [L/min] or None, how it was obtained, and the calibration [L/min per %].

    ``reason_code`` says why ``value`` is None (requirement-60): warming_up before the first
    calibration, input_unavailable without a trusted pump speed; None while there is a value.
    """

    value: float | None
    source: str
    calibration: float | None
    reason_code: str | None = field(default=None, compare=False)


@dataclass(frozen=True)
class _Sample:
    timestamp: float
    running: bool
    heat: float | None
    delta_t: float | None
    pump: float | None


def _difference(data: Mapping, plus: str, minus: str | None) -> float | None:
    a = _finite(data.get(plus))
    b = 0.0 if minus is None else _finite(data.get(minus))
    if a is None or b is None:
        return None
    return _finite(a - b)


# DHF-REQ: genesis-wp/requirement-52
def _log_window_start(name: str, timestamp: float, window_s: float) -> None:
    """One DEBUG record when a valid sample enters an empty window: when the first windowed value is due."""
    _LOGGER.debug("%s: window started at %.0f s, window_s %.0f s, first value due at %.0f s", name, timestamp,
                  window_s, timestamp + window_s)


# DHF-REQ: genesis-wp/requirement-31
class FlowEstimator:
    """Windowed energy-balance flow estimate for one loop; feed it with :meth:`add`."""

    def __init__(self, loop: Loop, fluid: Fluid | None = None, window_s: float = 300,
                 min_delta_t: float = 2.0, max_flow: float = 60.0, max_gap_s: float = 120.0,
                 calibration: float | None = None) -> None:
        if not isinstance(loop, Loop):
            raise ValueError(f"loop must be a Loop, got {loop!r}")
        if fluid is not None and not isinstance(fluid, Fluid):
            raise ValueError(f"fluid must be a Fluid, got {fluid!r}")
        limits = (("window_s", window_s), ("min_delta_t", min_delta_t), ("max_flow", max_flow),
                  ("max_gap_s", max_gap_s))
        for name, value in limits:
            if _finite(value) is None or value <= 0:
                raise ValueError(f"{name} must be a positive finite number, got {value!r}")
        # A calculated value must rest on more than one interval of running samples.
        if max_gap_s >= window_s:
            raise ValueError(f"max_gap_s must be shorter than window_s, got max_gap_s={max_gap_s!r}, "
                             f"window_s={window_s!r}")
        self.loop = loop
        self.fluid = fluid or loop.fluid
        self.window_s = float(window_s)
        self.min_delta_t = float(min_delta_t)
        self.max_flow = float(max_flow)
        self.max_gap_s = float(max_gap_s)
        self._window: deque[_Sample] = deque()
        self._last_timestamp: float | None = None
        self._calibration: float | None = self._seed(calibration)
        self._calibrated_at: float | None = None
        self._skip_run = False
        self._estimate = FlowEstimate(None, UNKNOWN, None, WARMING_UP)

    def _seed(self, calibration) -> float | None:
        """A calibration seed [L/min per %], validated like a learned factor (requirement-31)."""
        if calibration is None:
            return None
        seed = _finite(calibration)
        if seed is None or seed <= 0 or seed * PUMP_RANGE[1] > self.max_flow:
            raise ValueError(f"calibration must be a positive finite number with calibration × "
                             f"{PUMP_RANGE[1]:.0f} % ≤ max_flow {self.max_flow}, got {calibration!r}")
        _LOGGER.debug("%s flow: calibration seeded at %.4f L/min per %%", self.loop.name, seed)
        return seed

    @property
    def calibration(self) -> float | None:
        """Learned flow per pump speed [L/min per %], or None before the first calculated window."""
        return self._calibration

    def add(self, timestamp_s: float, data: Mapping) -> FlowEstimate:
        """Add one update dict taken at ``timestamp_s`` [s, monotonic]; returns the current estimate.

        A sample whose timestamp is not finite or equals the previous one is dropped and the
        previous estimate returned. An earlier timestamp restarts the window.
        """
        timestamp = _finite(timestamp_s)
        if timestamp is None or timestamp == self._last_timestamp:
            _LOGGER.debug("%s flow: sample at %r dropped, timestamp not finite or repeated", self.loop.name,
                          timestamp_s)
            return self._estimate
        if self._last_timestamp is not None and timestamp < self._last_timestamp:
            _LOGGER.debug("%s flow: clock stepped back from %s to %s s, window restarted", self.loop.name,
                          self._last_timestamp, timestamp)
            self._window.clear()
            self._calibrated_at = None
        self._last_timestamp = timestamp
        if not isinstance(data, Mapping):
            _LOGGER.debug("%s flow: update is a %s, not a mapping; treated as empty", self.loop.name,
                          type(data).__name__)
            data = {}
        sample = self._sample(timestamp, data)
        self._update_window(sample)
        flow = self._calculated()
        if flow is not None:
            self._calibrate(flow)
            self._estimate = FlowEstimate(flow, CALCULATED, self._calibration)
        else:
            self._estimate = self._fallback(sample.pump)
        return self._estimate

    def _sample(self, timestamp: float, data: Mapping) -> _Sample:
        loop = self.loop
        speed = _finite(data.get(ATTR_INPUT_COMPRESSOR_SPEED_RPM))
        heat = _difference(data, loop.heat_in, loop.heat_out)
        delta_t = _difference(data, loop.warm, loop.cold)
        pump = _finite(data.get(loop.pump))
        if pump is not None and not PUMP_RANGE[0] <= pump <= PUMP_RANGE[1]:
            _LOGGER.debug("%s flow: pump speed %s %% outside 0 … 100 %%, not trusted", loop.name, pump)
            pump = None
        running = speed is not None and speed > 0 and heat is not None and heat > 0
        return _Sample(timestamp, running, heat, delta_t, pump)

    def _update_window(self, sample: _Sample) -> None:
        """Keep an uninterrupted run of valid running samples that just covers ``window_s``."""
        if not sample.running or sample.delta_t is None or sample.delta_t <= 0:
            if self._window:
                _LOGGER.debug("%s flow: window cleared (running=%s, ΔT=%s)", self.loop.name, sample.running,
                              sample.delta_t)
            self._window.clear()
            return
        if self._window and sample.timestamp - self._window[-1].timestamp > self.max_gap_s:
            _LOGGER.debug("%s flow: window restarted after a %.0f s gap (maximum %.0f s)", self.loop.name,
                          sample.timestamp - self._window[-1].timestamp, self.max_gap_s)
            self._window.clear()
        if not self._window:
            _log_window_start(f"{self.loop.name} flow", sample.timestamp, self.window_s)
        self._window.append(sample)
        cutoff = sample.timestamp - self.window_s
        while len(self._window) > 1 and self._window[1].timestamp <= cutoff:
            self._window.popleft()

    def _calculated(self) -> float | None:
        """The windowed energy-balance flow [L/min], or None when the window does not support one."""
        window = self._window
        if len(window) < 2 or window[-1].timestamp - window[0].timestamp < self.window_s:
            return None
        energy = duration = delta_t_time = 0.0
        for previous, current in zip(window, list(window)[1:]):
            dt = current.timestamp - previous.timestamp
            energy += current.heat * dt
            delta_t_time += current.delta_t * dt
            duration += dt
        mean_delta_t = _finite(delta_t_time / duration)
        if mean_delta_t is None or mean_delta_t < self.min_delta_t:
            _LOGGER.debug("%s flow: mean ΔT %s K below %.2f K, no calculated value", self.loop.name, mean_delta_t,
                          self.min_delta_t)
            return None
        flow = _finite(60.0 * energy / (self.fluid.volumetric_heat_capacity * delta_t_time))
        return self._plausible(flow, CALCULATED)

    def _plausible(self, flow: float | None, source: str) -> float | None:
        if flow is None or not 0.0 <= flow <= self.max_flow:
            _LOGGER.debug("%s flow: %s value %s rejected, outside 0 … %.1f L/min", self.loop.name, source, flow,
                          self.max_flow)
            return None
        _LOGGER.debug("%s flow: %s %.3f L/min", self.loop.name, source, flow)
        return flow

    def _window_pump(self) -> float | None:
        """Time-weighted mean pump speed [%] over the window's intervals, or None when one is unknown."""
        window = self._window
        pump_time = duration = 0.0
        for previous, current in zip(window, list(window)[1:]):
            if current.pump is None:
                return None
            dt = current.timestamp - previous.timestamp
            pump_time += current.pump * dt
            duration += dt
        return _finite(pump_time / duration)

    # DHF-REQ: genesis-wp/requirement-31
    def _calibrate(self, flow: float) -> None:
        """Update the calibration from the window's flow, at most once per ``window_s``."""
        end = self._window[-1].timestamp
        if self._calibrated_at is not None and end - self._calibrated_at < self.window_s:
            return
        pump = self._window_pump()
        factor = None if pump is None or pump <= 0 else _finite(flow / pump)
        if factor is None:
            _LOGGER.debug("%s flow: calibration skipped, window pump speed %s %%", self.loop.name, pump)
            return
        # Adopting a factor whose 100 % flow exceeds max_flow would push the fallback above the clamp.
        if factor * PUMP_RANGE[1] > self.max_flow:
            log = _LOGGER.debug if self._skip_run else _LOGGER.warning
            log("%s flow: calibration skipped, factor %.4f L/min per %% × %.0f %% exceeds %.1f L/min "
                          "(window pump %.1f %%)", self.loop.name, factor, PUMP_RANGE[1], self.max_flow, pump)
            self._skip_run = True
            self._calibrated_at = end
            return
        if self._calibration is None:
            self._calibration = factor
        else:
            self._calibration += CALIBRATION_WEIGHT * (factor - self._calibration)
        self._calibrated_at = end
        self._skip_run = False
        _LOGGER.debug("%s flow: calibration %.4f L/min per %% (window pump %.1f %%)", self.loop.name,
                      self._calibration, pump)

    def _fallback(self, pump: float | None) -> FlowEstimate:
        if self._calibration is None or pump is None:
            _LOGGER.debug("%s flow: unknown (calibration %s, pump %s)", self.loop.name, self._calibration, pump)
            reason = WARMING_UP if self._calibration is None else INPUT_UNAVAILABLE
            return FlowEstimate(None, UNKNOWN, self._calibration, reason)
        flow = self._plausible(_finite(self._calibration * pump), PUMP_SPEED)
        if flow is None:
            return FlowEstimate(None, UNKNOWN, self._calibration, INPUT_UNAVAILABLE)
        return FlowEstimate(flow, PUMP_SPEED, self._calibration)


# Heating circuit 2 return temperature (requirement-45).
HC2_COMPRESSOR = ATTR_DINPUT_COMPRESSOR_CONTROL_SIGNAL  # discrete input 199
HC2_PUMP = ATTR_DINPUT_MIX_VALVE_1_CIRCULATION_PUMP_CONTROL_SIGNAL  # discrete input 209, FR2
HC2_PASSIVE_COOLING = (
    ATTR_COIL_ENABLE_PASSIVE_COOLING,  # coil 33
    ATTR_DINPUT_INDICATION_WHEN_MIXING_VALVE_1_IS_PRODUCING_PASSIVE_COOLING,  # discrete input 245
)
HC2_BUFFER = (ATTR_INPUT_BUFFER_TANK_TEMPERATURE, ATTR_INPUT_SYSTEM_SUPPLY_LINE_TEMPERATURE)  # T31, T33


# DHF-REQ: genesis-wp/requirement-57 genesis-wp/requirement-59
def demand_key(model: str, value: object) -> str | None:
    """Input 1 as decoded for ``model`` to its demand key, for example ``hot_water`` (issue-41).

    Models with an enum table on input 1 decode a raw code (requirement-56) and get its label;
    the others decode upstream text ("Hot water"), lowercased with underscores. A value of the
    wrong form for the model is None. An unknown model raises ValueError.
    """
    if model not in MODEL_NAMES:
        raise ValueError(f"unknown model {model!r}")
    table = REGISTERS[ATTR_INPUT_FIRST_PRIORITISED_DEMAND].get(KEY_ENUM, {}).get(model)
    if table is not None:
        return table.get(value) if type(value) is int else None
    return value.lower().replace(" ", "_") if isinstance(value, str) else None
HC2_SUPPLY = ATTR_INPUT_MIX_VALVE_1_SUPPLY_LINE_TEMPERATURE  # T32
HC2_CONDENSER_PUMP = ATTR_DINPUT_CONDENSER_PUMP_ON_OFF_CONTROL  # discrete input 210
#: Smallest T33 − T_return [K] for which the mixer leg flows are reported (requirement-51).
MIN_MIXER_DELTA_T = 2.0


@dataclass(frozen=True)
class ReturnEstimate:
    """Heating circuit 2 return temperature [°C] and the heat it carries [kW], both None when unknown.

    The mixer leg flows [L/min] (requirement-51) are None per leg when unknown. ``either_way_flow``
    is signed: positive from the heat pump into the buffer top, negative from the buffer top to
    the mixer. T33 stands for the TR9 port B inlet temperature.

    ``reason_codes`` maps the derived key (:data:`RETURN_KEYS`) of every None field to its reason
    code (requirement-60); it is not part of equality.
    """

    value: float | None
    heat: float | None
    hot_port_flow: float | None = None
    bypass_flow: float | None = None
    buffer_return_flow: float | None = None
    heat_pump_return_flow: float | None = None
    either_way_flow: float | None = None
    reason_codes: Mapping[str, str] = field(default_factory=dict, compare=False)


NO_RETURN = ReturnEstimate(None, None)
#: ReturnEstimate field -> derived value key (genesis_wp.provenance.DERIVED_ORIGINS).
RETURN_KEYS = {
    "value": "hc2_return_temperature", "heat": "hc2_heat", "hot_port_flow": "hc2_hot_port_flow",
    "bypass_flow": "hc2_bypass_flow", "buffer_return_flow": "hc2_buffer_return_flow",
    "heat_pump_return_flow": "hc2_heat_pump_return_flow", "either_way_flow": "hc2_either_way_flow",
}


def _return_reasons(estimate: ReturnEstimate, reason: str | None) -> ReturnEstimate:
    """``estimate`` with a reason code for each None field: ``reason`` for a missing value, else per leg."""
    codes = {}
    for name, key in RETURN_KEYS.items():
        if getattr(estimate, name) is not None:
            continue
        if estimate.value is None:
            codes[key] = reason or CONDITIONS_NOT_MET
        elif name in ("heat_pump_return_flow", "either_way_flow") and estimate.heat_pump_return_flow is None:
            codes[key] = INPUT_UNAVAILABLE  # condenser flow unknown
        else:
            codes[key] = CONDITIONS_NOT_MET  # mixer ΔT below the floor or hot-port flow out of range
    return ReturnEstimate(**{name: getattr(estimate, name) for name in RETURN_KEYS}, reason_codes=codes)


@dataclass(frozen=True)
class _CircuitSample:
    timestamp: float
    condenser_heat: float  # [kW]
    buffer: float  # mean(T31, T33) [°C]
    supply: float  # T32 [°C]
    hot_inlet: float  # T33 [°C], the TR9 port B inlet
    condenser_flow: float | None  # [L/min] for the mixer legs; None when unknown
    circuit_flow: float  # [L/min] heating circuit 2 flow set when the sample was added


def _flag(data: Mapping, key: str) -> bool | None:
    value = data.get(key)
    return value if isinstance(value, bool) else None


def _gate(data: Mapping) -> tuple[str, str] | None:
    """Reason code and text why ``data`` cannot enter the window because of a signal, or None."""
    pump = _flag(data, HC2_PUMP)
    if pump is not True:
        code = CONDITIONS_NOT_MET if pump is False else INPUT_UNAVAILABLE
        return code, f"circuit 2 pump signal {'off' if pump is False else 'unknown'}"
    for key in HC2_PASSIVE_COOLING:
        flag = _flag(data, key)
        if flag is not False:
            return (CONDITIONS_NOT_MET if flag else INPUT_UNAVAILABLE), f"{key} {'on' if flag else 'unknown'}"
    return None


def _mean(values) -> float | None:
    # Plain sum: it overflows to inf, which _finite rejects; math.fsum would raise.
    return _finite(sum(values) / len(values))


# DHF-REQ: genesis-wp/requirement-45
class HeatingCircuit2ReturnEstimator:
    """Windowed buffer energy-balance estimate of the heating circuit 2 return; feed it with :meth:`add`.

    ``buffer_volume`` [L] is this plant's constant. ``circuit_flow`` [L/min] is the heating circuit 2
    flow, or None while unknown; :meth:`set_circuit_flow` changes it at runtime without restarting the
    window, and the estimate uses the window's time-mean flow (requirement-65). Every sample in the window must have the circuit 2 pump signal on, passive cooling
    off and known, T31, T33 and T32, and while the compressor signal is on also T8, T9 and the
    condenser flow; anything else, a gap above ``max_gap_s`` or a clock step back restarts it.
    """

    def __init__(self, buffer_volume: float, circuit_flow: float | None, *, fluid: Fluid | None = None,
                 window_s: float = 1800.0, edge_s: float = 180.0, max_gap_s: float = 120.0,
                 min_mixer_delta_t: float = MIN_MIXER_DELTA_T) -> None:
        if fluid is not None and not isinstance(fluid, Fluid):
            raise ValueError(f"fluid must be a Fluid, got {fluid!r}")
        if _finite(min_mixer_delta_t) is None or min_mixer_delta_t <= 0:
            raise ValueError(f"min_mixer_delta_t must be a positive finite number, got {min_mixer_delta_t!r}")
        self.min_mixer_delta_t = float(min_mixer_delta_t)
        values = (("buffer_volume", buffer_volume), ("window_s", window_s), ("edge_s", edge_s),
                  ("max_gap_s", max_gap_s))
        for name, value in values:
            if _finite(value) is None or value <= 0:
                raise ValueError(f"{name} must be a positive finite number, got {value!r}")
        # The two buffer edge groups must not overlap, and a window must span more than one interval.
        if 2 * edge_s >= window_s or max_gap_s >= window_s:
            raise ValueError(f"need 2 × edge_s and max_gap_s below window_s, got edge_s={edge_s!r}, "
                             f"max_gap_s={max_gap_s!r}, window_s={window_s!r}")
        self.buffer_volume = float(buffer_volume)
        self.circuit_flow = _circuit_flow(circuit_flow)
        self.fluid = fluid or WATER
        self.window_s = float(window_s)
        self.edge_s = float(edge_s)
        self.max_gap_s = float(max_gap_s)
        self._window: deque[_CircuitSample] = deque()
        self._last_timestamp: float | None = None
        self._estimate = NO_RETURN

    # DHF-REQ: genesis-wp/requirement-65
    def set_circuit_flow(self, circuit_flow: float | None) -> None:
        """Set the circuit flow [L/min] for the samples added from now on, or None while unknown.

        The window is kept (ac-297); call it when the flow changes, before the next :meth:`add`.
        """
        flow = _circuit_flow(circuit_flow)
        if flow != self.circuit_flow:
            _LOGGER.debug("hc2 return: circuit flow %s → %s L/min", self.circuit_flow, flow)
        self.circuit_flow = flow

    def add(self, timestamp_s: float, data: Mapping, condenser_flow: float | None) -> ReturnEstimate:
        """Add one update dict taken at ``timestamp_s`` [s, monotonic] with the condenser flow [L/min]
        at that time (for example :attr:`FlowEstimate.value`); returns the current estimate.

        A sample whose timestamp is not finite or equals the previous one is dropped and the
        previous estimate returned.
        """
        timestamp = _finite(timestamp_s)
        if timestamp is None or timestamp == self._last_timestamp:
            _LOGGER.debug("hc2 return: sample at %r dropped, timestamp not finite or repeated", timestamp_s)
            return self._estimate
        if self._last_timestamp is not None and timestamp < self._last_timestamp:
            self._restart(f"clock stepped back from {self._last_timestamp} to {timestamp} s")
        self._last_timestamp = timestamp
        sample = self._sample(timestamp, data, condenser_flow)
        reason = None
        if isinstance(sample, tuple):
            reason, text = sample
            self._restart(text)
        else:
            self._append(sample)
        estimate, why = self._calculated()
        self._estimate = _return_reasons(estimate, reason or why)
        return self._estimate

    def _restart(self, reason: str) -> None:
        if self._window:
            _LOGGER.debug("hc2 return: window restarted, %s", reason)
        self._window.clear()

    def _sample(self, timestamp: float, data, condenser_flow) -> _CircuitSample | tuple[str, str]:
        """The sample, or the reason code and text why it cannot enter the window."""
        if not isinstance(data, Mapping):
            return INPUT_UNAVAILABLE, f"update is a {type(data).__name__}, not a mapping"
        reason = _gate(data)
        if reason is not None:
            return reason
        if self.circuit_flow is None:
            return INPUT_UNAVAILABLE, "circuit flow unknown"
        heat = self._condenser_heat(data, condenser_flow)
        buffer = [_finite(data.get(key)) for key in HC2_BUFFER]
        supply = _finite(data.get(HC2_SUPPLY))
        if heat is None or None in buffer or supply is None:
            return INPUT_UNAVAILABLE, f"value missing (condenser heat {heat}, T31/T33 {buffer}, T32 {supply})"
        mean = _mean(buffer)
        if mean is None:
            return INPUT_UNAVAILABLE, f"buffer mean of {buffer} not finite"
        return _CircuitSample(timestamp, heat, mean, supply, buffer[1], _leg_condenser_flow(data, condenser_flow),
                              self.circuit_flow)

    def _condenser_heat(self, data: Mapping, condenser_flow) -> float | None:
        """Condenser heat [kW]: 0 with the compressor signal off, None when it cannot be computed."""
        running = _flag(data, HC2_COMPRESSOR)
        if running is not True:
            return None if running is None else 0.0
        flow = _finite(condenser_flow)
        delta_t = _difference(data, ATTR_INPUT_CONDENSER_OUT_TEMPERATURE, ATTR_INPUT_CONDENSER_IN_TEMPERATURE)
        if flow is None or flow < 0 or delta_t is None:
            return None
        return _finite(flow / 60.0 * self.fluid.volumetric_heat_capacity * delta_t)

    def _append(self, sample: _CircuitSample) -> None:
        """Keep an uninterrupted run of valid samples that just covers ``window_s``."""
        if self._window and sample.timestamp - self._window[-1].timestamp > self.max_gap_s:
            self._restart(f"{sample.timestamp - self._window[-1].timestamp:.0f} s gap above {self.max_gap_s:.0f} s")
        if not self._window:
            _log_window_start("hc2 return", sample.timestamp, self.window_s)
        self._window.append(sample)
        cutoff = sample.timestamp - self.window_s
        while len(self._window) > 1 and self._window[1].timestamp <= cutoff:
            self._window.popleft()

    def _buffer_slope(self) -> float | None:
        """d mean(T31, T33)/dt [K/s] between the means of the window's first and last ``edge_s``."""
        window = self._window
        first = [s for s in window if s.timestamp <= window[0].timestamp + self.edge_s]
        last = [s for s in window if s.timestamp >= window[-1].timestamp - self.edge_s]
        start, end = _mean([s.buffer for s in first]), _mean([s.buffer for s in last])
        elapsed = _mean([s.timestamp for s in last]) - _mean([s.timestamp for s in first])
        if start is None or end is None:
            return None
        return _finite((end - start) / elapsed)

    def _calculated(self) -> tuple[ReturnEstimate, str | None]:
        """The estimate, and the reason code when it has no value."""
        window = self._window
        if len(window) < 2 or window[-1].timestamp - window[0].timestamp < self.window_s:
            return NO_RETURN, WARMING_UP
        sums = _window_sums(window)
        energy, inlet_time, condenser_time, duration = sums.energy, sums.inlet, sums.condenser_flow, sums.duration
        slope = self._buffer_slope()
        capacity = self.fluid.volumetric_heat_capacity
        condenser = _finite(energy / duration)
        if slope is None or condenser is None:
            _LOGGER.debug("hc2 return: condenser heat %s kW or buffer slope %s K/s not finite", condenser, slope)
            return NO_RETURN, INPUT_UNAVAILABLE
        heat = _finite(condenser - self.buffer_volume * capacity * slope)
        # Constant return over the window: Σ f·T32·dt / Σ f·dt − heat / (c · mean flow) (ac-297).
        circuit_flow = _finite(sums.circuit_flow / duration)
        supply = _finite(sums.flow_supply / sums.circuit_flow)
        value = None if heat is None or supply is None else _finite(
            supply - heat / (circuit_flow / 60.0 * capacity))
        if value is None or heat < 0:
            _LOGGER.debug("hc2 return: no value (condenser %.3f kW, buffer slope %s K/s, circuit heat %s kW)",
                          condenser, slope, heat)
            return NO_RETURN, CONDITIONS_NOT_MET
        _LOGGER.debug("hc2 return: %.2f °C, circuit heat %.3f kW (condenser %.3f kW, buffer slope %.2e K/s)",
                      value, heat, condenser, slope)
        condenser_flow = None if condenser_time is None else _finite(condenser_time / duration)
        return ReturnEstimate(value, heat, **self._mixer_legs(heat, value, _finite(inlet_time / duration),
                                                               condenser_flow, circuit_flow)), None

    def _mixer_legs(self, heat: float, t_return: float, hot_inlet: float | None,
                    condenser_flow: float | None, circuit_flow: float) -> dict:
        """The mixer leg flows [L/min] (requirement-51) within the window's mean ``circuit_flow``; a leg is
        None when it cannot be stated."""
        legs = {"heat_pump_return_flow": condenser_flow}
        delta_t = None if hot_inlet is None else _finite(hot_inlet - t_return)
        if delta_t is None or delta_t < self.min_mixer_delta_t:
            _LOGGER.debug("hc2 mixer legs: T33 − T_return %s K below the %.2f K floor", delta_t,
                          self.min_mixer_delta_t)
            return legs
        hot = _finite(60.0 * heat / (self.fluid.volumetric_heat_capacity * delta_t))
        if hot is not None and circuit_flow < hot <= circuit_flow * (1.0 + _FULLY_OPEN_TOLERANCE):
            hot = circuit_flow  # T32 = T33: a fully open mixer, above the bound only by rounding (ac-288)
        if hot is None or not 0.0 <= hot <= circuit_flow:
            _LOGGER.debug("hc2 mixer legs: hot-port flow %s L/min outside 0 … %.2f L/min", hot, circuit_flow)
            return legs
        either = None if condenser_flow is None else _finite(condenser_flow - hot)
        _LOGGER.debug("hc2 mixer legs: hot port %.2f, bypass %.2f, either-way %s L/min", hot,
                      circuit_flow - hot, either)
        return {**legs, "hot_port_flow": hot, "bypass_flow": circuit_flow - hot, "buffer_return_flow": hot,
                "either_way_flow": either}


#: Relative excess of the hot-port flow over the circuit flow that is float rounding, not a T32 above T33.
_FULLY_OPEN_TOLERANCE = 1e-9


def _leg_condenser_flow(data: Mapping, condenser_flow) -> float | None:
    """Condenser flow [L/min] for the mixer legs: the estimate when known, 0 only with the pump signal off."""
    flow = _finite(condenser_flow)
    if flow is not None and flow >= 0:
        return flow
    return 0.0 if _flag(data, HC2_CONDENSER_PUMP) is False else None


@dataclass
class _WindowSums:
    """Time integrals over a window: heat [kJ], T33 [K·s], flows [L/min·s], f·T32 [L/min·K·s], time [s]."""

    energy: float = 0.0
    inlet: float = 0.0
    circuit_flow: float = 0.0
    flow_supply: float = 0.0
    duration: float = 0.0
    condenser_flow: float | None = 0.0


def _window_sums(window) -> _WindowSums:
    """Time integrals over the window's intervals; each interval carries its closing sample."""
    sums = _WindowSums()
    for previous, current in zip(window, list(window)[1:]):
        dt = current.timestamp - previous.timestamp
        sums.energy += current.condenser_heat * dt
        sums.inlet += current.hot_inlet * dt
        sums.circuit_flow += current.circuit_flow * dt
        sums.flow_supply += current.circuit_flow * current.supply * dt
        sums.duration += dt
        if sums.condenser_flow is not None:
            sums.condenser_flow = (None if current.condenser_flow is None
                                   else sums.condenser_flow + current.condenser_flow * dt)
    return sums


def _circuit_flow(value) -> float | None:
    """A circuit flow [L/min]: None, or a positive finite number; anything else raises."""
    if value is None:
        return None
    flow = _finite(value)
    if flow is None or flow <= 0:
        raise ValueError(f"circuit_flow must be a positive finite number or None, got {value!r}")
    return flow


# Heating circuit 2 room set point (requirement-53)

DERIVED_HC2_ROOM_SET_POINT = "derived_hc2_room_set_point"
#: HC2 curve points, holding 109-115, in address order (outdoor 17 … -25 °C).
HC2_CURVE = (
    ATTR_HOLDING_SET_POINT_CURVE_Y_COORDINATE_1_MIX_VALVE_1,
    ATTR_HOLDING_SET_POINT_CURVE_Y_COORDINATE_2_MIX_VALVE_1,
    ATTR_HOLDING_SET_POINT_CURVE_Y_COORDINATE_3_MIX_VALVE_1,
    ATTR_HOLDING_SET_POINT_CURVE_Y_COORDINATE_4_MIX_VALVE_1,
    ATTR_HOLDING_SET_POINT_CURVE_Y_COORDINATE_5_MIX_VALVE_1,
    ATTR_HOLDING_SET_POINT_CURVE_Y_COORDINATE_6_MIX_VALVE_1,
    ATTR_HOLDING_SET_POINT_CURVE_Y_COORDINATE_7_MIX_VALVE_1,
)
#: Resolution of the derived value [K]: the controller moves the curve in whole kelvin.
HC2_ROOM_SET_POINT_RESOLUTION = 1.0
#: Half-width of the bounds [K]: 0.5 K hidden by rounding plus 0.5 K of hidden reference offset.
HC2_ROOM_SET_POINT_TOLERANCE = 1.0
#: Largest deviation [K] from a common whole-kelvin shift still read as one (scale 100 registers).
_SHIFT_TOLERANCE = 0.005


@dataclass(frozen=True)
class Hc2RoomSetPointReference:
    """A calibration pair: the HC2 room set point shown on the display [°C] and holding 109-115 then [°C]."""

    room_set_point: float
    curve: tuple[float, ...]

    def __post_init__(self) -> None:
        if _finite(self.room_set_point) is None:
            raise ValueError(f"room_set_point must be a finite number, got {self.room_set_point!r}")
        curve = tuple(self.curve)
        if len(curve) != len(HC2_CURVE) or any(_finite(point) is None for point in curve):
            raise ValueError(f"curve must be {len(HC2_CURVE)} finite numbers (holding 109-115), got {self.curve!r}")
        object.__setattr__(self, "curve", tuple(float(point) for point in curve))


@dataclass(frozen=True)
class Hc2RoomSetPoint:
    """The derived HC2 room set point [°C] with its bounds; value, low and high are None with a ``reason``."""

    value: float | None
    low: float | None
    high: float | None
    resolution: float = HC2_ROOM_SET_POINT_RESOLUTION
    reason: str | None = None
    #: Stable reason code while value is None (requirement-60): not_calibrated, input_unavailable or
    #: calibration_mismatch. ``reason`` stays the free text for logs.
    reason_code: str | None = field(default=None, compare=False)
    unit = "°C"


def _no_room_set_point(reason: str, code: str) -> Hc2RoomSetPoint:
    _LOGGER.debug("hc2 room set point: None, %s", reason)
    return Hc2RoomSetPoint(None, None, None, HC2_ROOM_SET_POINT_RESOLUTION, reason, code)


def _read_curve(data: Mapping) -> tuple[tuple[float, ...] | None, str | None]:
    """Holding 109-115 from ``data``, or None and the first key that is missing or not finite."""
    points = []
    for key in HC2_CURVE:
        point = _finite(data.get(key))
        if point is None:
            return None, key
        points.append(point)
    return tuple(points), None


def hc2_room_set_point_reference(data: Mapping, room_set_point) -> Hc2RoomSetPointReference:
    """A reference from an update dict and the HC2 room set point shown on the display [°C].

    Raises ValueError when a curve point is missing or not finite, or the set point is not a finite number.
    """
    if _finite(room_set_point) is None:
        raise ValueError(f"room_set_point must be a finite number, got {room_set_point!r}")
    curve, missing = _read_curve(data)
    if curve is None:
        raise ValueError(f"{missing} is missing or not finite: {data.get(missing)!r}")
    return Hc2RoomSetPointReference(float(room_set_point), curve)


def _uniform_shift(curve: tuple[float, ...], reference: tuple[float, ...]) -> tuple[int | None, str | None]:
    """The common whole-kelvin shift of ``curve`` against ``reference``, or None and why not."""
    differences = [now - then for now, then in zip(curve, reference)]
    if max(differences) - min(differences) > 2 * _SHIFT_TOLERANCE:
        return None, f"shift not uniform across holding 109-115: {[round(d, 2) for d in differences]} K"
    mean = sum(differences) / len(differences)
    shift = round(mean)
    if abs(mean - shift) > _SHIFT_TOLERANCE:
        return None, f"shift {mean:.2f} K is not a whole kelvin"
    return shift, None


# DHF-REQ: genesis-wp/requirement-53
def derive_hc2_room_set_point(data: Mapping, reference: Hc2RoomSetPointReference | None) -> Hc2RoomSetPoint:
    """The heating circuit 2 room set point [°C] from the HC2 curve shift against ``reference``.

    Never raises on data and never guesses: without a reference, with a curve point missing or not
    finite, or with a curve that no longer differs from the reference by one whole kelvin (edited
    point by point; logged at WARNING, calibrate again), value, low and high are None with a reason.
    """
    if reference is None:
        return _no_room_set_point("no reference: calibrate with the set point shown on the display", NOT_CALIBRATED)
    curve, missing = _read_curve(data)
    if curve is None:
        return _no_room_set_point(f"{missing} is missing or not finite", INPUT_UNAVAILABLE)
    shift, why = _uniform_shift(curve, reference.curve)
    if shift is None:
        _LOGGER.warning("hc2 room set point: the curve no longer matches the reference (%s); calibrate again", why)
        return Hc2RoomSetPoint(None, None, None, HC2_ROOM_SET_POINT_RESOLUTION, why, CALIBRATION_MISMATCH)
    value = reference.room_set_point + shift
    return Hc2RoomSetPoint(value, value - HC2_ROOM_SET_POINT_TOLERANCE, value + HC2_ROOM_SET_POINT_TOLERANCE)
