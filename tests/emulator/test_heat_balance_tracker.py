"""Daily heat accumulator fed from the emulator (requirement-58). Emulator only, never the plant."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from genesis_wp.const import ATTR_INPUT_CURRENT_POWER_OUTPUT as POWER
from genesis_wp.heat_balance import DailyHeat

from .test_compressor import cycling, readings

pytestmark = pytest.mark.dynamics

START = datetime(2026, 1, 15, 9, tzinfo=ZoneInfo("Europe/Zurich"))


# DHF-REQ: genesis-wp/requirement-58  DHF-TEST: genesis-wp/ac-247
async def test_daily_heat_equals_the_trapezoid_of_emulator_power(start_emulator):
    emu = await cycling(start_emulator)
    rows = await readings(emu, 180, names=[POWER])
    heat = DailyHeat()
    for minute, row in enumerate(rows):
        heat.add(START + timedelta(minutes=minute), row[POWER])
    powers = [row[POWER] for row in rows]
    expected = sum((a + b) * 60 / 7200 for a, b in zip(powers, powers[1:]))
    assert expected > 0
    assert heat.energy == pytest.approx(expected, abs=1e-9)
