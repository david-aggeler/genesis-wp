"""Buffer use evaluator: discharge phases of the heating buffer (requirement-59).

I/O-free. Per update the caller passes a timezone-aware local timestamp and a decoded library
sample: ``client.data`` or a subset of it, input 1 as decoded for the evaluator's model and
read through ``demand_key``.
A phase runs from a compressor stop to the next start while the heating circuit 2 pump runs, no
hot water is charged and passive cooling is off. snapshot() and restore() exchange plain data in
the format genesis-wp-ha stores. Taken over from genesis-wp-ha (design_decision-4 there); the
judgement follows its design_decision-3.
"""

from dataclasses import dataclass
from datetime import date, datetime
from math import isclose, isfinite
from statistics import median

from . import const as c
from .derived import HC2_BUFFER, HC2_PUMP, demand_key
from .provenance import INPUT_UNAVAILABLE, NO_COMPLETED_DISCHARGE, NOT_CONFIGURED, NOT_USED

COMPRESSOR = c.ATTR_DINPUT_COMPRESSOR_CONTROL_SIGNAL
MODE = c.ATTR_INPUT_FIRST_PRIORITISED_DEMAND
PASSIVE_COOLING = c.ATTR_DINPUT_INDICATION_WHEN_MIXING_VALVE_1_IS_PRODUCING_PASSIVE_COOLING
CIRCUIT_TARGET = c.ATTR_INPUT_DESIRED_TEMPERATURE_DISTRIBUTION_CIRCUIT_MIX_VALVE_1
BUFFER_TARGET = c.ATTR_INPUT_BUFFER_TANK_CHARGE_SET_POINT
PHASE_INPUTS = (COMPRESSOR, MODE, HC2_PUMP, PASSIVE_COOLING, CIRCUIT_TARGET, *HC2_BUFFER)
CURVE_INPUTS = (BUFFER_TARGET, CIRCUIT_TARGET)

# Conservative bounds for the decoded centi-degree inputs. The full signed
# temperature span is under 656 K, and the smallest positive mean drop is 0.005 K.
MAX_RESTART_MARGIN = 656
MAX_COLD_TAIL_SHARE = 13_120_000


LAST_KEYS = ("last_restart_margin", "last_cold_tail_share", "last_discharge_energy")
DAILY_KEYS = ("median_restart_margin_today", "median_cold_tail_share_today")
JUDGEMENT_KEY = "buffer_judgement"


@dataclass(frozen=True)
class CurveGap:
    """Input 68 buffer charge set point minus input 147 HC2 supply set point [K], or None with a reason code."""

    value: float | None
    reason_code: str | None = None


# DHF-REQ: genesis-wp/requirement-59 genesis-wp/requirement-60
def curve_gap(data: dict, unread=frozenset()) -> CurveGap:
    """The live set point gap between the buffer charge and the HC2 supply set point (ac-270).

    ``data`` is ``client.data`` and ``unread`` ``client.unread``. Rounded to 0.01 K, the registers'
    resolution, so float noise of the two scaled values does not show. Input 68 read as None without
    being unread is its "not used" sentinel (raw 0): not_used; anything else missing: input_unavailable.
    """
    buffer, circuit = (data.get(key) for key in CURVE_INPUTS)
    if any(key in unread or key not in data for key in CURVE_INPUTS):
        return CurveGap(None, INPUT_UNAVAILABLE)
    if buffer is None:
        return CurveGap(None, NOT_USED)
    if circuit is None:
        return CurveGap(None, INPUT_UNAVAILABLE)
    return CurveGap(round(buffer - circuit, 2))


@dataclass(frozen=True)
class Discharge:
    margin: float
    share: float
    energy: float | None


# DHF-REQ: genesis-wp/requirement-59
class BufferUseEvaluator:
    """Track complete compressor pauses and aggregate phases by local restart day."""

    def __init__(self, volume: float | None, offset: float | None, *, model: str):
        demand_key(model, None)  # unknown model: ValueError
        self.model = model
        self.volume = volume
        self.offset = offset
        self.day: date | None = None
        self.last: Discharge | None = None
        self.phases: list[tuple[float, float]] = []
        self._signal: bool | None = None
        self._stop: float | None = None

    def roll_day(self, now: datetime) -> bool:
        if now.date() == self.day:
            return False
        self.day = now.date()
        self.phases.clear()
        return True

    def add(self, now: datetime, data: dict) -> None:
        self.roll_day(now)
        previous = self._signal
        self._signal = data.get(COMPRESSOR)
        if (
            self._signal is None
            or data.get(HC2_PUMP) is not True
            or data.get(PASSIVE_COOLING) is not False
            or demand_key(self.model, data.get(MODE)) in (None, "hot_water")
        ):
            self._stop = None
            return

        if previous is True and self._signal is False:
            self._stop = self._temperature(data)
        elif self._signal is True:
            if previous is False and self._stop is not None:
                self._finish(data)
            self._stop = None

    @staticmethod
    def _temperature(data: dict) -> float | None:
        buffer, supply = (data.get(key) for key in HC2_BUFFER)
        if buffer is None or supply is None:
            return None
        return (buffer + supply) / 2

    def _finish(self, data: dict) -> None:
        restart = self._temperature(data)
        target = data.get(CIRCUIT_TARGET)
        if restart is None or target is None:
            return
        # The mean of two centi-degree readings is exact to half a centi-degree.
        margin = round(restart - target, 3)
        drop = round(self._stop - restart, 3)
        share = 100 * max(0, -margin) / drop if drop > 0 else 0.0
        energy = None
        if self.volume is not None:
            converted = self.volume * (drop * (4.18 / 3600))
            if isfinite(converted):
                energy = converted
        self.last = Discharge(margin, share, energy)
        self.phases.append((margin, share))

    @property
    def daily(self) -> tuple[float | None, float | None]:
        if not self.phases:
            return None, None
        margins, shares = zip(*self.phases)
        # A median can halve the 0.005 K resolution of a phase margin.
        return round(median(margins), 4), median(shares)

    @property
    def judgement(self) -> str | None:
        if self.offset is None or not self.phases:
            return None
        margin, share = self.daily
        # Division and the median of two ratios can round just above the limit.
        if margin < 0 or (share > 15 and not isclose(share, 15, rel_tol=0, abs_tol=1e-12)):
            return "raise"
        return "lower" if margin > self.offset else "keep"

    @property
    def reason_codes(self) -> dict[str, str]:
        """Reason code of every buffer use key without a value (requirement-60, ac-268)."""
        codes = {}
        if self.last is None:
            codes.update(dict.fromkeys(LAST_KEYS, NO_COMPLETED_DISCHARGE))
        elif self.last.energy is None:
            codes[LAST_KEYS[2]] = NOT_CONFIGURED if self.volume is None else INPUT_UNAVAILABLE
        if not self.phases:
            codes.update(dict.fromkeys((*DAILY_KEYS, JUDGEMENT_KEY), NO_COMPLETED_DISCHARGE))
        elif self.offset is None:
            codes[JUDGEMENT_KEY] = NOT_CONFIGURED
        return codes

    def snapshot(self) -> dict:
        return {
            "day": self.day.isoformat() if self.day else None,
            "phases": [list(phase) for phase in self.phases],
        }

    def restore(self, now: datetime, snapshot: object) -> None:
        self.roll_day(now)
        if not isinstance(snapshot, dict) or snapshot.get("day") != now.date().isoformat():
            return
        phases = snapshot.get("phases")
        if not isinstance(phases, list):
            return
        restored = []
        for phase in phases:
            if (
                not isinstance(phase, (list, tuple)) or len(phase) != 2
                or not all(type(value) in (int, float) for value in phase)
                or not -MAX_RESTART_MARGIN <= phase[0] <= MAX_RESTART_MARGIN
                or not 0 <= phase[1] <= MAX_COLD_TAIL_SHARE
            ):
                return
            restored.append(tuple(phase))
        self.phases[:0] = restored
