"""Buffer use evaluator (requirement-59): discharge phases, margins, shares and the judgement."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from genesis_wp import const as c
from genesis_wp.buffer_use import BufferUseEvaluator, Discharge
from genesis_wp.derived import HC2_PUMP

pytestmark = pytest.mark.unit

NOON = datetime(2026, 1, 15, 12, tzinfo=ZoneInfo("Europe/Zurich"))
HEAT, HOT_WATER = 4, 3  # input 1 demand codes (requirement-56)
COMPRESSOR = c.ATTR_DINPUT_COMPRESSOR_CONTROL_SIGNAL
DEMAND = c.ATTR_INPUT_FIRST_PRIORITISED_DEMAND
COOLING = c.ATTR_DINPUT_INDICATION_WHEN_MIXING_VALVE_1_IS_PRODUCING_PASSIVE_COOLING
TARGET = c.ATTR_INPUT_DESIRED_TEMPERATURE_DISTRIBUTION_CIRCUIT_MIX_VALVE_1
T31, T33 = c.ATTR_INPUT_BUFFER_TANK_TEMPERATURE, c.ATTR_INPUT_SYSTEM_SUPPLY_LINE_TEMPERATURE


def sample(signal, t31=40.0, t33=40.0, target=35.0, **changes):
    data = {COMPRESSOR: signal, DEMAND: HEAT, HC2_PUMP: True, COOLING: False, TARGET: target, T31: t31, T33: t33}
    data.update(changes)
    return {key: value for key, value in data.items() if value is not ...}


def feed(evaluator, *samples, start=NOON):
    for minute, data in enumerate(samples):
        evaluator.add(start + timedelta(minutes=minute), data)
    return evaluator


# DHF-REQ: genesis-wp/requirement-59  DHF-TEST: genesis-wp/ac-248
def test_phase_reports_margin_share_and_energy():
    evaluator = feed(BufferUseEvaluator(400, 2.0, model=c.MODEL_STIEBEL_WPE_I_071), sample(True), sample(False), sample(False, 36, 36),
                     sample(True, 33, 35))
    assert evaluator.last == Discharge(-1.0, pytest.approx(100 / 6), pytest.approx(400 * 6 * 4.18 / 3600))
    assert evaluator.phases == [(-1.0, pytest.approx(100 / 6))]


# DHF-REQ: genesis-wp/requirement-59  DHF-TEST: genesis-wp/ac-249
@pytest.mark.parametrize("change", [
    {DEMAND: HOT_WATER}, {HC2_PUMP: False}, {COOLING: True}, {DEMAND: ...}, {DEMAND: None},
    {COMPRESSOR: None}, {COOLING: ...},
])
def test_ineligible_sample_during_pause_abandons_the_phase(change):
    evaluator = feed(BufferUseEvaluator(400, 2.0, model=c.MODEL_STIEBEL_WPE_I_071), sample(True), sample(False),
                     sample(False, **change), sample(False), sample(True, 33, 35))
    assert evaluator.last is None and evaluator.phases == []


# DHF-REQ: genesis-wp/requirement-59  DHF-TEST: genesis-wp/ac-250
@pytest.mark.parametrize(("phase", "judgement"), [
    ((-0.5, 0.0), "raise"), ((1.0, 20.0), "raise"), ((2.5, 0.0), "lower"), ((1.0, 15.0), "keep"), ((2.0, 0.0), "keep"),
])
def test_judgement_follows_the_daily_medians(phase, judgement):
    evaluator = BufferUseEvaluator(None, 2.0, model=c.MODEL_STIEBEL_WPE_I_071)
    evaluator.phases.append(phase)
    assert evaluator.judgement == judgement


# DHF-REQ: genesis-wp/requirement-59  DHF-TEST: genesis-wp/ac-250
def test_no_judgement_without_offset_or_phase():
    assert BufferUseEvaluator(None, 2.0, model=c.MODEL_STIEBEL_WPE_I_071).judgement is None
    evaluator = BufferUseEvaluator(None, None, model=c.MODEL_STIEBEL_WPE_I_071)
    evaluator.phases.append((1.0, 0.0))
    assert evaluator.judgement is None


# DHF-REQ: genesis-wp/requirement-59  DHF-TEST: genesis-wp/ac-251
def test_phases_count_on_the_local_day_of_their_restart():
    evaluator = BufferUseEvaluator(None, 2.0, model=c.MODEL_STIEBEL_WPE_I_071)
    evaluator.roll_day(NOON)
    evaluator.phases.extend([(1.0, 0.0), (2.0, 0.0)])
    tomorrow = NOON + timedelta(days=1)
    assert evaluator.roll_day(tomorrow) is True
    assert evaluator.phases == [] and evaluator.daily == (None, None)
    assert evaluator.roll_day(tomorrow) is False


def _with_one_phase():
    evaluator = BufferUseEvaluator(None, 2.0, model=c.MODEL_STIEBEL_WPE_I_071)
    evaluator.roll_day(NOON)
    evaluator.phases.append((1.0, 0.0))
    return evaluator


# DHF-REQ: genesis-wp/requirement-59  DHF-TEST: genesis-wp/ac-252
def test_same_day_snapshot_restores_ahead_of_the_session():
    evaluator = _with_one_phase()
    evaluator.restore(NOON, {"day": NOON.date().isoformat(), "phases": [[0.5, 10]]})
    assert evaluator.phases == [(0.5, 10), (1.0, 0.0)]
    assert evaluator.snapshot() == {"day": NOON.date().isoformat(), "phases": [[0.5, 10], [1.0, 0.0]]}


# DHF-REQ: genesis-wp/requirement-59  DHF-TEST: genesis-wp/ac-252
@pytest.mark.parametrize("snapshot", [
    {"day": "2026-01-14", "phases": [[0.5, 10]]},
    {"day": "2026-01-15", "phases": "0.5,10"},
    {"day": "2026-01-15", "phases": [[0.5, 10, 1]]},
    {"day": "2026-01-15", "phases": [[657, 10]]},
    {"day": "2026-01-15", "phases": [[0.5, -1]]},
    None,
])
def test_malformed_or_other_day_snapshot_restores_nothing(snapshot):
    evaluator = _with_one_phase()
    evaluator.restore(NOON, snapshot)
    assert evaluator.phases == [(1.0, 0.0)]
