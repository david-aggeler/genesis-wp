"""FR2 pump model for heating circuit 2 (requirement-63)."""

from __future__ import annotations

import math

import pytest

from genesis_wp.const import MODEL_NAMES
from genesis_wp.hc2_pump import Hc2PumpFlow, Hc2PumpSettings, PumpLevel, PumpMode, hc2_circuit_flow
from genesis_wp.provenance import ESTIMATED, NOT_CONFIGURED, NOT_MODELED, REASONS, value_origin

pytestmark = pytest.mark.unit

CP, PP, CC = PumpMode.CONSTANT_PRESSURE, PumpMode.PROPORTIONAL_PRESSURE, PumpMode.CONSTANT_CURVE
NONE = Hc2PumpFlow(None, None, None, NOT_CONFIGURED, None)
UNMODELED = Hc2PumpFlow(None, None, None, NOT_MODELED, None)


def test_enum_values_are_translation_keys():
    assert [m.value for m in PumpMode] == ["proportional_pressure", "constant_pressure", "constant_curve"]
    assert [level.value for level in PumpLevel] == ["i", "ii", "iii"]


# DHF-REQ: genesis-wp/requirement-63  DHF-TEST: genesis-wp/ac-281
def test_display_flow_gives_flow_curve_head_and_implied_k():
    result = hc2_circuit_flow(Hc2PumpSettings("constant_pressure", "i", display_flow=0.8, circuit_k=1.0))
    assert result == Hc2PumpFlow(13.33, 1.5, "display", None, 2.344)


# DHF-REQ: genesis-wp/requirement-63  DHF-TEST: genesis-wp/ac-281
@pytest.mark.parametrize(("mode", "level", "display", "head"), [
    (PP, PumpLevel.II, 1.1, 2.3),  # 1.5 + 0.7317 × 1.1
    (PP, PumpLevel.I, 2.7, 2.0),  # end of the line, on the maximum curve
    (CC, PumpLevel.III, 1.2, 4.6),  # maximum curve point
    (CP, PumpLevel.III, 2.05, 3.0),  # above the crossing, on the maximum curve
])
def test_display_head_is_the_selected_curve(mode, level, display, head):
    result = hc2_circuit_flow(Hc2PumpSettings(mode, level, display_flow=display))
    assert result.source == "display" and result.reason_code is None
    assert result.flow == round(display * 1000 / 60, 2)
    assert result.head == pytest.approx(head, abs=0.011)
    assert result.circuit_k == pytest.approx(result.head / display**2, abs=0.01)


# DHF-REQ: genesis-wp/requirement-63  DHF-TEST: genesis-wp/ac-282
@pytest.mark.parametrize(("mode", "level", "k", "flow", "head"), [
    (CP, PumpLevel.I, 2.2, 13.76, 1.5),
    (PP, PumpLevel.II, 1.9, 18.36, 2.31),
    (CP, PumpLevel.III, 1.0, 30.70, 3.39),  # crossing on the maximum curve
])
def test_curve_flow_is_the_crossing_with_the_circuit_curve(mode, level, k, flow, head):
    result = hc2_circuit_flow(Hc2PumpSettings(mode, level, circuit_k=k))
    assert result.source == "curve" and result.reason_code is None and result.circuit_k == k
    assert result.flow == pytest.approx(flow, abs=0.011)
    assert result.head == pytest.approx(head, abs=0.011)
    q = result.flow * 60 / 1000
    assert result.head == pytest.approx(k * q * q, abs=0.01)


# DHF-REQ: genesis-wp/requirement-63  DHF-TEST: genesis-wp/ac-283
@pytest.mark.parametrize("mode", list(PumpMode))
@pytest.mark.parametrize("level", list(PumpLevel))
def test_neither_display_nor_k_is_not_configured(mode, level):
    assert hc2_circuit_flow(Hc2PumpSettings(mode, level)) == NONE


# DHF-REQ: genesis-wp/requirement-63  DHF-TEST: genesis-wp/ac-284
@pytest.mark.parametrize("level", [PumpLevel.I, PumpLevel.II])
def test_constant_curve_i_and_ii_are_not_modeled(level):
    assert hc2_circuit_flow(Hc2PumpSettings(CC, level, circuit_k=2.0)) == UNMODELED
    assert hc2_circuit_flow(Hc2PumpSettings(CC, level, display_flow=1.2)) == Hc2PumpFlow(20.0, None, "display", None, None)


# DHF-REQ: genesis-wp/requirement-63  DHF-TEST: genesis-wp/ac-284
def test_a_crossing_beyond_the_chart_is_not_modeled():
    assert hc2_circuit_flow(Hc2PumpSettings(CP, PumpLevel.I, circuit_k=0.01)) == UNMODELED


# DHF-REQ: genesis-wp/requirement-63  DHF-TEST: genesis-wp/ac-285
def test_strings_construct_the_enums():
    settings = Hc2PumpSettings("constant_pressure", "i")
    assert settings.mode is PumpMode.CONSTANT_PRESSURE and settings.level is PumpLevel.I


# DHF-REQ: genesis-wp/requirement-63  DHF-TEST: genesis-wp/ac-285
@pytest.mark.parametrize("options", [
    {"mode": "autoadapt"}, {"level": "iv"}, {"mode": PumpLevel.I}, {"level": PumpMode.CONSTANT_CURVE},
    {"mode": None}, {"level": 1},
    *({"display_flow": bad} for bad in (0, -0.1, 3.6, math.nan, math.inf, True, "0.8")),
    *({"circuit_k": bad} for bad in (0, -1, math.inf, math.nan, True, "2")),
])
def test_invalid_settings_raise(options):
    arguments = {"mode": "constant_pressure", "level": "i", **options}
    with pytest.raises(ValueError):
        Hc2PumpSettings(**arguments)


def test_rated_maximum_display_flow_is_accepted():
    assert hc2_circuit_flow(Hc2PumpSettings(CC, PumpLevel.III, display_flow=3.5)).flow == 58.33


# DHF-REQ: genesis-wp/requirement-63  DHF-TEST: genesis-wp/ac-287
def test_circuit_flow_origin_and_reason():
    assert NOT_MODELED == "not_modeled" and NOT_MODELED in REASONS
    for model in MODEL_NAMES:
        assert value_origin(model, "hc2_circuit_flow") == ESTIMATED
