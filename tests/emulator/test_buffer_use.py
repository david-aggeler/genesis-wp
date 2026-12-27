"""Buffer use evaluator fed raw client.data from a cycling emulator (requirement-59).

Emulator only, never the plant.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from genesis_wp.const import MODEL_STIEBEL_WPE_I_071

from genesis_wp.buffer_use import CIRCUIT_TARGET, PHASE_INPUTS, BufferUseEvaluator
from genesis_wp.derived import HC2_BUFFER

from .test_compressor import cycling, readings, transitions

pytestmark = pytest.mark.dynamics

START = datetime(2026, 1, 15, 0, 0, tzinfo=ZoneInfo("Europe/Zurich"))


# DHF-REQ: genesis-wp/requirement-59  DHF-TEST: genesis-wp/ac-253
async def test_evaluator_completes_the_phases_of_a_cycling_emulator(start_emulator):
    emu = await cycling(start_emulator)
    rows = await readings(emu, 1440, names=list(PHASE_INPUTS))
    evaluator = BufferUseEvaluator(400, 2.0, model=MODEL_STIEBEL_WPE_I_071)
    for minute, row in enumerate(rows):
        evaluator.add(START + timedelta(minutes=minute), row)
    events = transitions(rows)
    stops = [i for i, kind in events if kind == "stop"]
    restarts = [i for i, kind in events if kind == "start" and any(s < i for s in stops)]
    assert len(restarts) >= 2
    expected = [round(sum(rows[i][key] for key in HC2_BUFFER) / 2 - rows[i][CIRCUIT_TARGET], 3) for i in restarts]
    assert [margin for margin, _ in evaluator.phases] == pytest.approx(expected)
    assert evaluator.judgement in ("keep", "lower", "raise")
