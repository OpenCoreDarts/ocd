"""The LED timing contract with the trainer, pinned instead of stated in comments.

The trainer suppresses board-reading for a guard window after a verdict flash and after the
win rainbow (trainer/params.py _ANCHOR_FLASH_GUARD_S / _CELEBRATE_GUARD_S), deriving each from
the SAME DT_LED_* variables this bridge reads for the effect's length. If the two defaults ever
disagree, the trainer measures the board while this bridge is still lighting it — the failure
the LED-phase-colour incident was. Read from the source file, not imported: the two live in
different packages and the trainer's params pulls in model/ (no shared import path in CI)."""
import re
from pathlib import Path

import pytest

from ocd_wled.config import Config

PARAMS = Path(__file__).resolve().parents[3] / "open-dart-detection" / "trainer" / "params.py"


def _trainer_default(var: str) -> float:
    m = re.search(r'_env_s\("%s",\s*([0-9.]+)\)' % var, PARAMS.read_text())
    assert m, "trainer/params.py no longer derives a guard from %s" % var
    return float(m.group(1))


@pytest.mark.skipif(not PARAMS.exists(), reason="trainer source not in this checkout")
@pytest.mark.parametrize("var,field", [("DT_LED_FLASH_S", "flash_s"),
                                       ("DT_LED_CELEBRATE_S", "celebrate_s")])
def test_both_sides_default_the_same_led_timing(var, field):
    assert _trainer_default(var) == getattr(Config(), field)


@pytest.mark.skipif(not PARAMS.exists(), reason="trainer source not in this checkout")
def test_the_board_repeats_its_wake_sooner_than_the_strip_can_go_dark():
    """A second wake inside the pause is left out because the strip is still lit from the first."""
    from ocd_wled.config import MIN_IDLE_OFF_MIN
    m = re.search(r"^BOARD_WAKE_REPEAT_S = _env_s\(\"DT_BOARD_WAKE_REPEAT_S\", ([0-9.]+)\)", PARAMS.read_text(), re.M)
    assert m, "trainer/params.py no longer names the pause between two wakes"
    assert float(m.group(1)) < MIN_IDLE_OFF_MIN * 60
