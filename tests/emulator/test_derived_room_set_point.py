"""The derived HC2 room set point inverts the emulator's measured curve-shift rule (requirement-53)."""

from __future__ import annotations

import pytest

from genesis_wp.derived import derive_hc2_room_set_point, hc2_room_set_point_reference

from ..harness import PROFILE_615, library_full_update

pytestmark = pytest.mark.dynamics  # drives the emulator's HC2 room set point, like test_room_set_points

# formal_review-3 change sequence, as replayed by tests/emulator/test_room_set_points.py.
SEQUENCE = (22.5, 19.5, 21.0, 21.5, 22.0, 25.0, 24.0, 24.5, 25.0, 21.0, 21.5)


# DHF-REQ: genesis-wp/requirement-53  DHF-TEST: genesis-wp/ac-218
async def test_the_measured_hc2_sequence_stays_within_the_bounds(start_emulator):
    emu = await start_emulator(PROFILE_615)
    assert emu.room_set_point_hc2 == 21.0
    reference = hc2_room_set_point_reference(await library_full_update(emu), 21.0)
    for set_point in SEQUENCE:
        emu.set_room_set_point_hc2(set_point)
        result = derive_hc2_room_set_point(await library_full_update(emu), reference)
        assert result.value is not None, f"after {set_point}: {result.reason}"
        assert result.low <= set_point <= result.high, f"after {set_point}: {result}"


# DHF-REQ: genesis-wp/requirement-53  DHF-TEST: genesis-wp/ac-218
async def test_calibrating_off_the_hidden_reference_stays_within_the_bounds(start_emulator):
    """Calibrated at 21.5 °C while the controller's reference is still 21.0 (formal_review-3 change 4)."""
    emu = await start_emulator(PROFILE_615)
    emu.set_room_set_point_hc2(21.5)
    reference = hc2_room_set_point_reference(await library_full_update(emu), 21.5)
    for set_point in (22.0, 22.5, 20.5, 23.5, 21.5):
        emu.set_room_set_point_hc2(set_point)
        result = derive_hc2_room_set_point(await library_full_update(emu), reference)
        assert result.low <= set_point <= result.high, f"after {set_point}: {result}"
