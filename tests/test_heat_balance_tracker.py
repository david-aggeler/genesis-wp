"""Daily heat accumulator (requirement-58): kWh per local day from timestamped power samples."""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from genesis_wp.heat_balance import DailyHeat

pytestmark = pytest.mark.unit

ZURICH = ZoneInfo("Europe/Zurich")
NOON = datetime(2026, 1, 15, 12, tzinfo=ZURICH)


def feed(heat: DailyHeat, *samples):
    """Feed (seconds after NOON, power, pump) samples."""
    for offset, power, *pump in samples:
        heat.add(NOON + timedelta(seconds=offset), power, *pump)
    return heat


# DHF-REQ: genesis-wp/requirement-58  DHF-TEST: genesis-wp/ac-240
def test_valid_pairs_at_most_120_s_apart_integrate_by_trapezoid():
    heat = feed(DailyHeat(), (0, 2), (60, 4), (181, 4), (241, None), (301, -1), (361, 4))
    assert heat.energy == pytest.approx(0.05)


# DHF-REQ: genesis-wp/requirement-58  DHF-TEST: genesis-wp/ac-241
def test_pair_spanning_midnight_counts_its_new_day_part_and_rolls_over_once():
    heat = DailyHeat()
    before = datetime(2026, 1, 15, 23, 58, 30, tzinfo=ZURICH)
    heat.add(before, 2)
    heat.add(before + timedelta(seconds=60), 2)
    assert heat.energy > 0 and not heat.take_rollover()
    heat.add(before + timedelta(seconds=120), 4)
    assert heat.day == before.date() + timedelta(days=1)
    assert heat.energy == pytest.approx((3 + 4) * 30 / 7200)
    assert heat.take_rollover() is True
    assert heat.take_rollover() is False


# DHF-REQ: genesis-wp/requirement-58  DHF-TEST: genesis-wp/ac-242
def test_clock_step_back_never_counts_time_twice():
    heat = feed(DailyHeat(), *((60 * i, 2) for i in range(11)))
    feed(heat, *((60 * i, 2) for i in range(5, 13)))
    assert heat.energy == pytest.approx(2 * 12 / 60)


# DHF-REQ: genesis-wp/requirement-58  DHF-TEST: genesis-wp/ac-243
def test_missing_reading_during_step_back_breaks_the_pair():
    heat = feed(DailyHeat(), (0, 2), (60, 2), (30, None), (120, 2))
    assert heat.energy == pytest.approx(2 / 60)


# DHF-REQ: genesis-wp/requirement-58  DHF-TEST: genesis-wp/ac-244
def test_coverage_is_the_integrated_share_of_pump_time():
    heat = feed(DailyHeat(), (0, 2, True), (60, 2, True), (120, 2, True), (180, None, True), (240, None, True))
    assert heat.coverage == pytest.approx(50.0)
    assert feed(DailyHeat(), (0, 2, True), (60, 2, False), (120, 2, True)).coverage is None


def _started() -> DailyHeat:
    return feed(DailyHeat(), (0, 2, True), (60, 2, True))


# DHF-REQ: genesis-wp/requirement-58  DHF-TEST: genesis-wp/ac-245
def test_same_day_snapshot_adds_to_the_session_once():
    heat = _started()
    session = (heat.energy, heat.covered_seconds, heat.pump_seconds)
    later = (NOON + timedelta(hours=1)).timestamp()
    snapshot = {"day": NOON.date().isoformat(), "energy": 1.5, "covered_seconds": 60,
                "pump_seconds": 120, "counted_until": later}
    heat.restore(snapshot)
    heat.restore(snapshot)
    assert (heat.energy, heat.covered_seconds, heat.pump_seconds) == pytest.approx(
        (session[0] + 1.5, session[1] + 60, session[2] + 120))
    assert heat.counted_until == later
    assert set(heat.snapshot()) == {"day", "energy", "covered_seconds", "pump_seconds", "counted_until"}


# DHF-REQ: genesis-wp/requirement-58  DHF-TEST: genesis-wp/ac-246
@pytest.mark.parametrize("change", [
    {"day": "2026-01-14"}, {"energy": -1}, {"energy": math.nan}, {"energy": math.inf},
    {"covered_seconds": 200}, None,
])
def test_invalid_or_other_day_snapshot_is_ignored(change):
    heat = _started()
    session = (heat.energy, heat.covered_seconds, heat.pump_seconds)
    snapshot = None if change is None else {"day": NOON.date().isoformat(), "energy": 1.0,
                                            "covered_seconds": 60, "pump_seconds": 120, **change}
    heat.restore(snapshot)
    assert (heat.energy, heat.covered_seconds, heat.pump_seconds) == session
