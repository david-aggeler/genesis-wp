"""Compressor run tracker (requirement-57): starts, run lengths and bands per local day."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from genesis_wp.const import MODEL_STIEBEL_WPE_I_071

from genesis_wp.cycles import DailyRuns, RunTracker, mean_band, run_band

pytestmark = pytest.mark.unit

ZURICH = ZoneInfo("Europe/Zurich")
HEAT, HOT_WATER = 4, 3  # input 1 demand codes (requirement-56)


class Driver:
    """Feed samples with a local clock and an elapsed clock that move independently."""

    def __init__(self, tracker: RunTracker | None = None, start=datetime(2026, 1, 15, 12, tzinfo=ZURICH)):
        self.tracker = tracker or RunTracker(MODEL_STIEBEL_WPE_I_071)
        self.now, self.elapsed = start, 0.0

    def sample(self, on, minutes=0, hot_water=False, clock_correction=0, demand=None):
        self.now += timedelta(minutes=minutes + clock_correction)
        self.elapsed += minutes * 60
        if demand is None:
            demand = HOT_WATER if hot_water else HEAT
        self.tracker.add(self.now, on, demand, elapsed=self.elapsed)

    def run(self, minutes, hot_water=False):
        self.sample(True, hot_water=hot_water)
        self.sample(False, minutes)

    @property
    def values(self):
        return self.tracker.values


@pytest.fixture
def cycles():
    drive = Driver()
    drive.sample(False)
    return drive


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-227
def test_starts_count_only_signal_edges(cycles):
    cycles.run(8)
    cycles.sample(True, hot_water=True)
    cycles.sample(True, 20)  # demand back to heat while running: no new start
    cycles.sample(False, 20)
    cycles.sample(True)
    assert cycles.values["starts_today"] == 3
    assert cycles.values["hot_water_starts_today"] == 1
    assert cycles.tracker.daily.runs[-1][0] == "hot_water"


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-228
def test_heating_statistics_and_running_hours(cycles):
    for minutes in (8, 25, 70):
        cycles.run(minutes)
    cycles.run(40, hot_water=True)
    values = cycles.values
    assert values["heating_run_minimum"] == pytest.approx(8)
    assert values["heating_run_mean"] == pytest.approx(103 / 3)
    assert values["heating_run_maximum"] == pytest.approx(70)
    assert values["running_hours_today"] == pytest.approx(143 / 60)
    assert values["last_run_length"] == pytest.approx(40)


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-229
@pytest.mark.parametrize(("minutes", "band"), [(5.9, "short_cycle"), (6, "very_short"), (10, "short"),
                                             (30, "acceptable"), (60, "good")])
def test_run_bands(minutes, band):
    assert run_band(minutes) == band


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-229
@pytest.mark.parametrize(("minutes", "band"), [(29.9, "bad"), (30, "warning"), (60, "acceptable"), (120, "good")])
def test_mean_bands(minutes, band):
    assert mean_band(minutes) == band


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-230
def test_only_heating_runs_under_ten_minutes_count_as_short(cycles):
    for minutes in (5, 9.9, 10):
        cycles.run(minutes)
    cycles.run(4, hot_water=True)
    assert cycles.values["short_heating_runs_today"] == 2


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-231
def test_run_crossing_midnight_counts_on_its_end_day(cycles):
    cycles.run(5)
    cycles.run(70)
    cycles.sample(True, 625)  # 23:40 local
    cycles.sample(True, 20)  # 00:00 next day
    assert cycles.values["running_hours_today"] == 0  # on-time before midnight stays on the previous date (ac-258)
    cycles.sample(False, 20)  # 00:20
    values = cycles.values
    assert values["starts_today"] == 1
    assert values["short_heating_runs_today"] == 0
    assert values["heating_run_maximum"] == pytest.approx(40)
    assert values["running_hours_today"] == pytest.approx(20 / 60)


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-232
def test_unavailable_signal_discards_length_and_keeps_start(cycles):
    cycles.run(25)
    cycles.sample(True)
    cycles.sample(None, 15)
    cycles.sample(False, 1)
    assert cycles.values["starts_today"] == 2
    for metric in ("minimum", "mean", "maximum"):
        assert cycles.values[f"heating_run_{metric}"] == pytest.approx(25)


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-233
def test_run_length_comes_from_the_elapsed_clock(cycles):
    cycles.sample(True)
    cycles.sample(False, 20, clock_correction=30)
    assert cycles.values["last_run_length"] == pytest.approx(20)


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-234
def test_backward_clock_correction_across_midnight_keeps_the_start(cycles):
    cycles.sample(False, 724)  # 00:04 next day
    cycles.sample(True, 1)  # 00:05
    cycles.sample(True, clock_correction=-10)  # 23:55 previous date
    cycles.sample(False, 1, clock_correction=10)  # 00:06
    assert cycles.values["starts_today"] == 1
    assert cycles.values["last_run_length"] == pytest.approx(1)


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-239
def test_run_on_corrected_previous_date_stays_out_of_the_new_day(cycles):
    cycles.sample(False, 725)  # 00:05 next day
    cycles.sample(True, clock_correction=-10)  # 23:55 previous date
    cycles.sample(False, 4)  # 23:59
    cycles.sample(False, 2)  # 00:01 next day
    assert cycles.values["starts_today"] == 0
    assert cycles.values["last_run_length"] is None


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-235
def test_corrected_forward_jump_across_midnight_keeps_the_start(cycles):
    cycles.sample(True, 711)  # 23:51
    cycles.sample(False, 1)  # 23:52
    cycles.sample(False, clock_correction=10)  # 00:02 next date
    assert cycles.values["starts_today"] == 0
    cycles.sample(False, 1, clock_correction=-10)  # 23:53 original date
    assert cycles.values["starts_today"] == 1


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-236
@pytest.mark.parametrize(("days", "starts", "mean"), [(0, 5, 35), (1, 1, 40)])
def test_snapshot_restores_only_on_its_own_date(cycles, days, starts, mean):
    for minutes in (20, 30, 50):
        cycles.run(minutes)
    cycles.sample(True)  # an open start without a completed run
    snapshot = cycles.tracker.snapshot()
    assert set(snapshot) == {"day", "starts", "hot_water_starts", "runs", "on_seconds"}
    restored = Driver(start=cycles.now + timedelta(days=days))
    restored.tracker.restore(restored.now, snapshot)
    restored.sample(False)
    restored.run(40)
    assert restored.values["starts_today"] == starts
    assert restored.values["heating_run_mean"] == pytest.approx(mean)


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-237
@pytest.mark.parametrize("snapshot", [
    {"starts": 1, "hot_water_starts": 0, "runs": [["hot_water", 10]]},
    {"starts": 100_001, "hot_water_starts": 0, "runs": []},
    {"starts": 1, "hot_water_starts": 0, "runs": [["heating", 10**400]]},
])
def test_inconsistent_snapshot_restores_empty(cycles, snapshot):
    tracker = RunTracker(MODEL_STIEBEL_WPE_I_071)
    tracker.restore(cycles.now, {"day": cycles.now.date().isoformat(), **snapshot})
    assert tracker.snapshot() is None
    assert DailyRuns.from_dict(cycles.now.date(), {"day": cycles.now.date().isoformat(), **snapshot}) is None
    tracker.add(cycles.now, False, HEAT, elapsed=0)
    assert tracker.values["starts_today"] == 0


def on_seconds(drive: Driver, days: int = 0) -> float:
    """On-time [s] the tracker holds for the driver's current local date shifted by ``days``."""
    daily = drive.tracker._days.get(drive.now.date() + timedelta(days=days))
    return daily.on_seconds if daily is not None else 0.0


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-256
def test_run_in_progress_counts_toward_running_hours(cycles):
    cycles.sample(True)
    cycles.sample(True, 30)
    assert cycles.values["running_hours_today"] == pytest.approx(0.5)
    assert cycles.values["last_run_length"] is None


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-257
def test_compressor_already_on_at_the_first_sample_counts():
    drive = Driver()
    drive.sample(True)
    drive.sample(True, 10)
    assert drive.values["running_hours_today"] == pytest.approx(600 / 3600)
    assert drive.values["starts_today"] == 0


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-258
def test_on_time_across_midnight_is_split():
    drive = Driver(start=datetime(2026, 1, 15, 23, 50, tzinfo=ZURICH))
    drive.sample(True)
    drive.sample(True, 20)  # 00:10 next date
    assert drive.values["running_hours_today"] == pytest.approx(600 / 3600)
    assert on_seconds(drive, -1) == pytest.approx(600)


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-259
def test_interval_touching_an_unavailable_sample_adds_no_on_time():
    drive = Driver()
    drive.sample(True)
    drive.sample(None, 10)
    drive.sample(True, 10)
    drive.sample(True, 10)
    assert drive.values["running_hours_today"] == pytest.approx(600 / 3600)


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-260
def test_on_time_survives_snapshot_and_restore(cycles):
    cycles.sample(True)
    cycles.sample(True, 30)
    snapshot = cycles.tracker.snapshot()
    assert snapshot["on_seconds"] == pytest.approx(1800)
    restored = RunTracker(MODEL_STIEBEL_WPE_I_071)
    restored.restore(cycles.now, snapshot)
    assert restored.values["running_hours_today"] == pytest.approx(0.5)


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-260
def test_snapshot_without_on_seconds_restores_its_completed_runs(cycles):
    day = cycles.now.date().isoformat()
    tracker = RunTracker(MODEL_STIEBEL_WPE_I_071)
    tracker.restore(cycles.now, {"day": day, "starts": 2, "hot_water_starts": 0, "runs": [["heating", 20], ["heating", 10]]})
    assert tracker.values["running_hours_today"] == pytest.approx(0.5)
    assert tracker.snapshot()["on_seconds"] == pytest.approx(1800)


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-260
@pytest.mark.parametrize("value", [-1, 90_001, float("inf"), float("nan"), "60", True, None])
def test_invalid_on_seconds_restores_empty(cycles, value):
    day = cycles.now.date().isoformat()
    tracker = RunTracker(MODEL_STIEBEL_WPE_I_071)
    tracker.restore(cycles.now, {"day": day, "starts": 0, "hot_water_starts": 0, "runs": [], "on_seconds": value})
    assert tracker.snapshot() is None


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-261
def test_on_time_follows_the_elapsed_clock(cycles):
    cycles.sample(True)
    cycles.sample(True, 20, clock_correction=30)
    assert cycles.values["running_hours_today"] == pytest.approx(20 / 60)


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-261
@pytest.mark.parametrize(("start", "step"), [
    (datetime(2026, 1, 15, 23, 40, tzinfo=ZURICH), 20),  # forward across midnight and back
    (datetime(2026, 1, 16, 0, 5, tzinfo=ZURICH), -20),  # backward across midnight and back
])
def test_on_time_survives_a_temporary_jump_across_midnight(start, step):
    drive = Driver(start=start)
    original = start.date()
    drive.sample(True)
    drive.sample(True, 10)
    assert drive.tracker._days[original].on_seconds == pytest.approx(600)
    drive.sample(True, 1, clock_correction=step)  # other date
    assert drive.now.date() != original
    drive.sample(True, 1, clock_correction=-step)  # original date again
    assert drive.now.date() == original
    days = drive.tracker._days
    assert days[original].on_seconds >= 600
    assert sum(daily.on_seconds for daily in days.values()) == pytest.approx(720)
    assert drive.values["running_hours_today"] == pytest.approx(days[original].on_seconds / 3600)


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-262
def test_add_reports_a_change_on_start_and_stop_only(cycles):
    tracker = cycles.tracker
    assert tracker.add(cycles.now, True, HEAT, elapsed=0) is True
    assert tracker.add(cycles.now + timedelta(minutes=5), True, HEAT, elapsed=300) is False
    assert tracker.values["running_hours_today"] == pytest.approx(300 / 3600)
    assert tracker.add(cycles.now + timedelta(minutes=6), False, HEAT, elapsed=360) is True
