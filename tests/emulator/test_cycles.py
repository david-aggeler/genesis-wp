"""Compressor run tracker fed from a cycling emulator (requirement-57). Emulator only, never the plant."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from genesis_wp.const import MODEL_STIEBEL_WPE_I_071

from genesis_wp.cycles import RunTracker

from .test_compressor import DEMAND, SIGNAL, cycling, readings, transitions

pytestmark = pytest.mark.dynamics

START = datetime(2026, 1, 15, 0, 0, tzinfo=ZoneInfo("Europe/Zurich"))


# DHF-REQ: genesis-wp/requirement-57  DHF-TEST: genesis-wp/ac-238
async def test_tracker_counts_the_starts_of_a_cycling_emulator(start_emulator):
    emu = await cycling(start_emulator)
    rows = await readings(emu, 1440, names=[SIGNAL, DEMAND])
    tracker = RunTracker(MODEL_STIEBEL_WPE_I_071)
    for minute, row in enumerate(rows):
        tracker.add(START + timedelta(minutes=minute), row[SIGNAL], row[DEMAND], elapsed=minute * 60.0)
    events = transitions(rows)
    starts = [i for i, kind in events if kind == "start"]
    assert len(starts) >= 2
    assert tracker.values["starts_today"] == len(starts)
    expected = []
    for i, kind in events:
        if kind == "stop" and any(s < i for s in starts):
            expected.append(i - max(s for s in starts if s < i))
    assert [minutes for _, minutes in tracker.daily.runs] == pytest.approx(expected)
