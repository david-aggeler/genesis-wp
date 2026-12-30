"""Compressor run tracker: daily starts, run lengths and bands (requirement-57).

I/O-free. Per sample the caller passes a timezone-aware local timestamp, the compressor control
signal (discrete input 199), input 1 as ``client.data`` holds it for the tracker's model (code or
text, read through ``demand_key``) and ``elapsed``,
a monotonic clock reading in seconds (for example ``time.monotonic()``). Run lengths come from
``elapsed`` only, so a wall-clock correction does not change them; the local timestamp decides the
day. snapshot() and restore() exchange plain data in the format genesis-wp-ha stores. Taken over
from genesis-wp-ha (design_decision-4 there); bands per its design_decision-2.

Running hours are on-time, not completed runs (issue-43): the elapsed interval from a sample with
the signal on to the next sample with a known signal counts, split at local midnight when the local
date advanced. An interval that starts or ends in an unavailable sample does not count.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from math import isfinite
from statistics import mean
from sys import float_info

from .derived import demand_key
from .provenance import NO_COMPLETED_RUN

RUN_BANDS = ((60, "good"), (30, "acceptable"), (10, "short"), (6, "very_short"), (0, "short_cycle"))
MEAN_BANDS = ((120, "good"), (60, "acceptable"), (30, "warning"), (0, "bad"))
SHORT_RUN_BANDS = frozenset({"short_cycle", "very_short"})
HEATING = "heating"
HOT_WATER = "hot_water"
# Far above any real day (one start per 30 s poll is 2880); bounds restored counts so the
# published state stays within Home Assistant's 255-character limit (ac-237).
MAX_DAILY_STARTS = 100_000
# Local dates kept, so a corrected clock jump across midnight finds its day again (ac-235).
KEPT_DAYS = 2
# Upper bound of one local date's on-time [s]: a 25 h day at the end of daylight saving time.
MAX_DAY_SECONDS = 90_000


def run_band(minutes: float) -> str:
    return next(label for minimum, label in RUN_BANDS if minutes >= minimum)


def mean_band(minutes: float) -> str:
    return next(label for minimum, label in MEAN_BANDS if minutes >= minimum)


@dataclass
class DailyRuns:
    """Starts observed and runs completed on a local date."""

    day: date
    starts: int = 0
    hot_water_starts: int = 0
    runs: list[tuple[str, float]] = field(default_factory=list)
    #: Compressor on-time [s] on this date, the run in progress included (issue-43).
    on_seconds: float = 0.0

    def credit(self, seconds: float) -> None:
        self.on_seconds = min(MAX_DAY_SECONDS, self.on_seconds + seconds)

    def count_start(self, kind: str) -> None:
        self.starts += 1
        if kind == HOT_WATER:
            self.hot_water_starts += 1

    def values(self) -> dict[str, int | float | None]:
        heating = [minutes for kind, minutes in self.runs if kind == HEATING]
        return {
            "starts_today": self.starts,
            "hot_water_starts_today": self.hot_water_starts,
            "short_heating_runs_today": sum(run_band(minutes) in SHORT_RUN_BANDS for minutes in heating),
            "running_hours_today": self.on_seconds / 3600,
            "heating_run_minimum": min(heating, default=None),
            "heating_run_mean": mean(heating) if heating else None,
            "heating_run_maximum": max(heating, default=None),
            "last_run_length": self.runs[-1][1] if self.runs else None,
        }

    def as_dict(self) -> dict:
        return {
            "day": self.day.isoformat(),
            "starts": self.starts,
            "hot_water_starts": self.hot_water_starts,
            "runs": [list(run) for run in self.runs],
            "on_seconds": self.on_seconds,
        }

    @classmethod
    def from_dict(cls, day: date, data: object) -> "DailyRuns | None":
        if not isinstance(data, dict) or data.get("day") != day.isoformat():
            return None
        starts, hot_water_starts, runs = (data.get(key) for key in ("starts", "hot_water_starts", "runs"))
        if not _valid_counts(starts, hot_water_starts, runs) or not all(map(_valid_run, runs)):
            return None
        # Every completed run needs a counted start of its own kind (ac-237).
        hot_water_runs = sum(run[0] == HOT_WATER for run in runs)
        if hot_water_runs > hot_water_starts or len(runs) - hot_water_runs > starts - hot_water_starts:
            return None
        durations = [(kind, float(minutes)) for kind, minutes in runs]
        if not isfinite(sum(minutes for _, minutes in durations)):
            return None
        on_seconds = data.get("on_seconds", _MISSING)
        if on_seconds is _MISSING:  # written before issue-43: the completed runs are the on-time known
            on_seconds = min(MAX_DAY_SECONDS, 60 * sum(minutes for _, minutes in durations))
        elif not _valid_on_seconds(on_seconds):
            return None
        return cls(day, starts, hot_water_starts, durations, float(on_seconds))


_MISSING = object()


def _valid_on_seconds(value: object) -> bool:
    """A finite on-time [s] within one local date."""
    return type(value) in (int, float) and 0 <= value <= MAX_DAY_SECONDS


def _valid_counts(starts: object, hot_water_starts: object, runs: object) -> bool:
    """Integer counts within the publishable bound and no more runs than starts (ac-237)."""
    if type(starts) is not int or type(hot_water_starts) is not int or not isinstance(runs, list):
        return False
    return 0 <= hot_water_starts <= starts <= MAX_DAILY_STARTS and len(runs) <= starts


def _valid_run(run: object) -> bool:
    """A [kind, minutes] pair with a known kind and a representable, non-negative duration."""
    if not isinstance(run, list) or len(run) != 2 or run[0] not in (HEATING, HOT_WATER):
        return False
    return type(run[1]) in (int, float) and 0 <= run[1] <= float_info.max


def _midnight(day: date, like: datetime) -> datetime:
    """Local midnight starting ``day`` in the time zone of ``like``."""
    return datetime.combine(day, time(0), tzinfo=like.tzinfo)


# DHF-REQ: genesis-wp/requirement-57
class RunTracker:
    """Observe signal edges and keep completed runs and daily counts."""

    def __init__(self, model: str):
        demand_key(model, None)  # unknown model: ValueError
        self.model = model
        self.daily: DailyRuns | None = None
        self._days: dict[date, DailyRuns] = {}
        self._previous: bool | None = None
        self._previous_at: tuple[datetime, float] | None = None  # local time and elapsed clock of the last sample
        self._open_run: tuple[date, float, str] | None = None
        self.values: dict[str, int | float | None] = {}

    def _select(self, day: date) -> bool:
        """Publish the observations of ``day``; report whether the published day changed.

        Observations are kept per local date (the latest ``KEPT_DAYS``), so a clock step in
        either direction across midnight returns to that date's counts (ac-234, ac-239, ac-235).
        """
        if day not in self._days:
            self._days[day] = DailyRuns(day)
            for old in sorted(self._days)[:-KEPT_DAYS]:
                del self._days[old]
        daily = self._days.get(day)
        if daily is None:  # older than every kept date: observe it without publishing
            daily = DailyRuns(day)
        changed = daily is not self.daily
        self.daily = daily
        return changed

    def add(self, now_local: datetime, signal: bool | None, demand: object = None, *, elapsed: float) -> bool:
        """Record a sample on its local date and report whether the published values changed.

        ``demand`` is input 1 as decoded for the model; ``elapsed`` the caller's monotonic clock [s].
        """
        day = now_local.date()
        changed = self._select(day)
        if signal is True and self._previous is False:
            kind = HOT_WATER if demand_key(self.model, demand) == HOT_WATER else HEATING
            self._open_run = (day, elapsed, kind)
            self.daily.count_start(kind)
            changed = True
        elif signal is not True:
            if signal is False and self._open_run is not None:
                start_day, started_at, kind = self._open_run
                minutes = (elapsed - started_at) / 60
                if start_day != day:  # started on another date: the run counts on its end day (ac-231)
                    self.daily.count_start(kind)
                self.daily.runs.append((kind, minutes))
                changed = True
            self._open_run = None
        credited = self._credit_on_time(now_local, signal, elapsed)
        self._previous = signal
        self._previous_at = (now_local, elapsed)
        if changed or credited:
            self.values = self.daily.values()
        return changed

    # DHF-REQ: genesis-wp/requirement-57
    def _credit_on_time(self, now_local: datetime, signal: bool | None, elapsed: float) -> bool:
        """Credit the interval since an on sample to the date(s) it falls on; report whether it counted.

        When the local date advanced, the part after local midnight (at most the interval) counts on
        the new date and the rest, up to the previous date's own midnight, on the previous date if kept.
        Otherwise the whole interval counts on the current date (ac-258, ac-261).
        """
        if self._previous is not True or signal is None or self._previous_at is None:
            return False
        previous_local, previous_elapsed = self._previous_at
        seconds = elapsed - previous_elapsed
        if not isfinite(seconds) or seconds <= 0:
            return False
        if now_local.date() <= previous_local.date():
            self.daily.credit(seconds)
            return True
        after = min(seconds, max(0.0, now_local.timestamp() - _midnight(now_local.date(), now_local).timestamp()))
        self.daily.credit(after)
        earlier = self._days.get(previous_local.date())
        if earlier is not None:
            end = _midnight(previous_local.date() + timedelta(days=1), previous_local)
            earlier.credit(min(seconds - after, max(0.0, end.timestamp() - previous_local.timestamp())))
        return True

    @property
    def reason_codes(self) -> dict[str, str]:
        """Reason code of every None key in :attr:`values` (requirement-60): no run completed today."""
        return {key: NO_COMPLETED_RUN for key, value in self.values.items() if value is None}

    def snapshot(self) -> dict | None:
        """The published day's observations as plain data, or None before the first sample."""
        return self.daily.as_dict() if self.daily is not None else None

    def restore(self, now_local: datetime, data: object) -> None:
        """Seed daily observations before polling begins."""
        if (daily := DailyRuns.from_dict(now_local.date(), data)) is not None:
            self._days = {daily.day: daily}
            self.daily = daily
            self.values = daily.values()
