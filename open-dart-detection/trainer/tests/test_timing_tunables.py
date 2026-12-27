"""Timing tunables are env-configurable with the tuned values as defaults: changing a window must never need a
release. Subprocess-based — params reads env at import, so in-process monkeypatching cannot
exercise the real path."""
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

TUNABLES = {
    "DT_TAKEOUT_CONFIRM_MAX_S": ("_TAKEOUT_CONFIRM_MAX_S", 3.0),
    "DT_TAKEOUT_CONFIRM_MIN_QUIET_S": ("_TAKEOUT_CONFIRM_MIN_QUIET_S", 0.35),
    "DT_POST_PULL_SUPPRESS_S": ("_POST_PULL_SUPPRESS_S", 1.0),
    "DT_POST_PULL_SUPPRESS_DIRTY_S": ("_POST_PULL_SUPPRESS_DIRTY_S", 1.8),
    "DT_CLEAN_BOARD_WAIT_S": ("_CLEAN_BOARD_WAIT_S", 1.0),
    "DT_RECONCILE_EVERY_S": ("RECONCILE_EVERY_S", 1.5),
    "DT_SAVE_FIRST_MAX_S": ("_SAVE_FIRST_MAX_S", 4.0),
    "DT_CELEBRATE_GUARD_S": ("_CELEBRATE_GUARD_S", 3.5),
    "DT_ANCHOR_FLASH_GUARD_S": ("_ANCHOR_FLASH_GUARD_S", 1.8),
    "DT_BOARD_WAKE_REPEAT_S": ("BOARD_WAKE_REPEAT_S", 30.0),
    # an obstruction is never a dart (test_occlusion.py)
    "DT_TAKEOUT_MIN_AFTER_HOLD_S": ("_TAKEOUT_MIN_AFTER_HOLD_S", 1.0),
    "DT_OCCLUSION_INC": ("_OCCLUSION_INC", 4000.0),
    "DT_OCCLUSION_LEAVE_S": ("_OCCLUSION_LEAVE_S", 10.0),
    "DT_OCCLUSION_SIZE_RATIO": ("_OCCLUSION_SIZE_RATIO", 8.0),
}


def _params_value(attr, env=None):
    e = {**os.environ, **(env or {})}
    out = subprocess.run(
        [sys.executable, "-c",
         "from trainer import params; print(repr(getattr(params, '%s')))" % attr],
        capture_output=True, text=True, cwd=ROOT, env=e)
    assert out.returncode == 0, out.stderr
    return eval(out.stdout.strip())


def test_defaults_are_the_tuned_values():
    for attr, default in TUNABLES.values():
        assert _params_value(attr) == default, attr


def test_env_override_reaches_every_tunable():
    for env_name, (attr, default) in TUNABLES.items():
        got = _params_value(attr, {env_name: str(default + 7.25)})
        assert got == default + 7.25, env_name


def test_celebrate_guard_derives_from_the_led_env():
    """guard = rainbow + 1s from the SAME env the sidecar reads; explicit guard wins."""
    assert _params_value("_CELEBRATE_GUARD_S", {"DT_LED_CELEBRATE_S": "4.0"}) == 5.0
    assert _params_value("_CELEBRATE_GUARD_S",
                         {"DT_LED_CELEBRATE_S": "4.0", "DT_CELEBRATE_GUARD_S": "9"}) == 9.0
    assert _params_value("_ANCHOR_FLASH_GUARD_S", {"DT_LED_FLASH_S": "2.0"}) == 2.3


def test_garbage_env_falls_back_to_default():
    assert _params_value("_TAKEOUT_CONFIRM_MAX_S", {"DT_TAKEOUT_CONFIRM_MAX_S": "nope"}) == 3.0


def test_no_new_bare_timing_constants_in_params():
    """Every module-level *_S timing assignment goes through _env_s (or a documented exception).
    A new bare `_FOO_S = 2.0` fails here — tunings are config, not constants."""
    src = (ROOT / "trainer" / "params.py").read_text()
    bare = re.findall(r"^(_?[A-Z][A-Z_0-9]*_S) = (?!_env_s\()[^#\n]*", src, re.M)
    allowed = set()   # add documented exceptions here, with a comment in params.py
    offenders = [n for n, in [(m,) for m in [b[0] for b in bare]] if n not in allowed]
    assert not offenders, "bare timing constants (route through _env_s): %s" % offenders
