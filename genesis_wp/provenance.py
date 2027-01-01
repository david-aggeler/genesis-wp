"""Provenance of library values: where a value comes from, and why it is None (requirement-60).

Every register a model enables and every derived value the library computes has one origin:

- ``measured``: a register the controller reports and no source marks as calculated.
- ``controller_calculated``: the controller computes it; declared per model under ``KEY_ORIGIN``.
- ``configured``: a setting (coil or holding register, :func:`genesis_wp.groups.register_role` setting).
- ``estimated``: a library model resting on plant assumptions (flows, HC2 return, HC2 room set point).
- ``computed``: exact library arithmetic or counts over library values (run statistics, curve gap).

A value that is None carries a stable reason code from :data:`REASONS`; consumers translate the code.
Registers get theirs from :meth:`genesis_wp.ThermiaGenesis.value_reason`, derived values from the
``reason_code`` or ``reason_codes`` field of their result.
"""

from __future__ import annotations

from types import MappingProxyType

from .const import (
    KEY_ORIGIN, MODEL_NAMES, ORIGIN_COMPUTED, ORIGIN_CONFIGURED, ORIGIN_CONTROLLER_CALCULATED, ORIGIN_ESTIMATED,
    ORIGIN_MEASURED, REGISTERS,
)
from .groups import ROLE_SETTING, register_role

MEASURED = ORIGIN_MEASURED
CONTROLLER_CALCULATED = ORIGIN_CONTROLLER_CALCULATED
CONFIGURED = ORIGIN_CONFIGURED
ESTIMATED = ORIGIN_ESTIMATED
COMPUTED = ORIGIN_COMPUTED
ORIGINS = (MEASURED, CONTROLLER_CALCULATED, CONFIGURED, ESTIMATED, COMPUTED)

# Reason codes for a None value.
NOT_READ = "not_read"  # not in the last update: not requested, refused by the device, or its selector unread
NOT_FITTED = "not_fitted"  # a measured register reads its not-fitted sentinel
NOT_USED = "not_used"  # a controller-calculated register reads its sentinel (WPE-I input 68 raw 0)
DISABLED_BY_SETTING = "disabled_by_setting"  # a read setting disables it (holding 117 for 118, coil 41 for 116)
NOT_INSTALLED = "not_installed"  # a capability that gates it is absent
WARMING_UP = "warming_up"  # an estimator's window has not yet covered its span
CONDITIONS_NOT_MET = "conditions_not_met"  # the plant state does not support the estimate (pump off, cooling)
INPUT_UNAVAILABLE = "input_unavailable"  # an input of the derived value is missing or not finite
NOT_CONFIGURED = "not_configured"  # a constant the consumer must supply is missing (buffer volume, offset)
NOT_CALIBRATED = "not_calibrated"  # no calibration reference (HC2 room set point)
CALIBRATION_MISMATCH = "calibration_mismatch"  # the inputs no longer match the calibration reference
NO_COMPLETED_RUN = "no_completed_run"  # no compressor run completed today
NO_COMPLETED_DISCHARGE = "no_completed_discharge"  # no buffer discharge phase completed (today)
NOT_MODELED = "not_modeled"  # the model has no value for the configured input (FR2: no crossing on the curve)
NO_OPEN_VALVES = "no_open_valves"  # FR2 circuit with every zone valve closed: no circuit flow (requirement-65)
NO_VALID_READING = "no_valid_reading"  # a fitted sensor reads its declared invalid value (WPE-I input 319 raw 200)
REASONS = (
    NOT_READ, NOT_FITTED, NOT_USED, DISABLED_BY_SETTING, NOT_INSTALLED, WARMING_UP, CONDITIONS_NOT_MET,
    INPUT_UNAVAILABLE, NOT_CONFIGURED, NOT_CALIBRATED, CALIBRATION_MISMATCH, NO_COMPLETED_RUN, NO_COMPLETED_DISCHARGE,
    NOT_MODELED, NO_OPEN_VALVES, NO_VALID_READING,
)

_ESTIMATED_KEYS = (
    "condenser_flow", "brine_flow",  # FlowEstimate per loop (requirement-31)
    "hc2_return_temperature", "hc2_heat",  # ReturnEstimate.value, .heat (requirement-45)
    "hc2_hot_port_flow", "hc2_bypass_flow", "hc2_buffer_return_flow", "hc2_heat_pump_return_flow",
    "hc2_either_way_flow",  # ReturnEstimate mixer legs (requirement-51)
    "hc2_room_set_point",  # Hc2RoomSetPoint (requirement-53)
    "last_discharge_energy",  # BufferUseEvaluator.last.energy: assumed buffer volume (requirement-59)
    "hc2_circuit_flow",  # hc2_pump.hc2_circuit_flow: measured FR2 model by open valves (requirement-65)
    "ground_heat",  # ground_loop.ground_heat: all of input 158 assumed to enter the refrigerant (requirement-61)
)
_COMPUTED_KEYS = (
    "starts_today", "hot_water_starts_today", "short_heating_runs_today", "running_hours_today",
    "heating_run_minimum", "heating_run_mean", "heating_run_maximum", "last_run_length",  # RunTracker.values
    "last_restart_margin", "last_cold_tail_share", "median_restart_margin_today", "median_cold_tail_share_today",
    "buffer_judgement",  # BufferUseEvaluator
    "curve_gap",  # buffer_use.curve_gap
    "brine_temperature_difference",  # ground_loop.brine_temperature_difference (requirement-61)
    "metered_power",  # power_meter.metered_power: external meter, optionally minus a second (requirement-62)
)
#: Origin of every derived value key; the same on every model.
DERIVED_ORIGINS = MappingProxyType({
    **{key: ESTIMATED for key in _ESTIMATED_KEYS},
    **{key: COMPUTED for key in _COMPUTED_KEYS},
})


# DHF-REQ: genesis-wp/requirement-60
def value_origin(model: str, key: str) -> str:
    """The origin of register or derived value ``key`` on ``model``.

    Raises ValueError for an unknown model, an unknown key, or a register ``model`` does not enable.
    """
    if model not in MODEL_NAMES:
        raise ValueError(f"unknown model {model!r}")
    if key in DERIVED_ORIGINS:
        return DERIVED_ORIGINS[key]
    meta = REGISTERS.get(key)
    if meta is None:
        raise ValueError(f"unknown register or derived value {key!r}")
    if not meta[model]:
        raise ValueError(f"register {key} is not enabled for {model}")
    declared = meta.get(KEY_ORIGIN, {}).get(model)
    if declared is not None:
        return declared
    return CONFIGURED if register_role(key) == ROLE_SETTING else MEASURED


def integral_origin(origin: str) -> str:
    """The origin of a time integral (for example DailyHeat kWh) over a power of ``origin``."""
    if origin not in ORIGINS:
        raise ValueError(f"unknown origin {origin!r}; known: {', '.join(ORIGINS)}")
    return ESTIMATED if origin == ESTIMATED else COMPUTED
