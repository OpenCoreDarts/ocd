"""Golden pixel test: every effect id renders byte-identically to the pre-refactor shim.

`golden_effects.json` was captured from the single-file shim (the ~1,070-line
if/elif `_effect_loop`, before it became a dispatch table). Each case runs the real
`_effect_loop` with a fake clock (sleep advances it, and ends the run after N sleeps),
a seeded `random.Random` in place of the `random` module, and a list-backed pixel
buffer. Per case the golden keeps a `pixels` digest (every frame's buffer at each
`show()`, every sleep duration = the frame pacing, and the final buffer) and, apart from
it, the `log` the loop printed (run-length encoded: "Effect loop error: ..." from
effects that raise on tiny segments, the unknown-effect notice) - so a log rewording is
a readable diff, not an opaque pixel mismatch.

Regenerate ONLY against code you trust to be the reference:
    WLED_GOLDEN_REGEN=1 python3 -m pytest open-dart-detection/ocd-wled/tests/shim/test_effects.py
"""
import contextlib
import hashlib
import io
import json
import os
import pathlib
import random
import threading
import types

import pytest

from ocd_wled.shim import effects as effects_mod
from ocd_wled.shim import shim as shim_mod

# Every module the render path reads time/random/threading from: all get the SAME fake
# clock and the SAME seeded Random, so call order across modules is what is pinned.
PATCHED = (shim_mod, effects_mod)

GOLDEN = pathlib.Path(__file__).with_name("golden_effects.json")
FX_IDS = list(range(0, 102)) + [102, 255, -1]   # 102/255/-1: the unknown-effect fallback

COL3 = [[255, 0, 0, 0], [0, 255, 0, 0], [0, 0, 255, 0]]
COL_A = [[200, 120, 40, 0], [10, 20, 250, 0], [90, 0, 160, 0]]
COL_B = [[0, 255, 128, 0], [255, 255, 0, 0]]


def fx_cases(fx):
    """(name, led_count, seg_list, frames, seed). Kept small but covering: default
    params, extreme speed/intensity, single primary colour (rgb(1)/rgb(2) fall back),
    3 uneven segments with per-seg bri, a zone layout beside a solid neighbour,
    2-LED segments, a 1-LED strip, and more segments than LEDs (capped to one per LED)."""
    return [
        ("base", 158, [{"fx": fx, "sx": 128, "ix": 128, "col": COL3}], 320, 1),
        ("fast_primary", 158, [{"fx": fx, "sx": 255, "ix": 255, "col": [[10, 200, 30]]}], 60, 2),
        ("slow_noint", 60, [{"fx": fx, "sx": 0, "ix": 0, "col": [[255, 255, 255, 0], [0, 0, 0, 0]]}], 60, 3),
        ("multi3", 158, [{"fx": fx, "sx": 100, "ix": 200, "col": COL_A},
                         {"fx": fx, "sx": 220, "ix": 30, "col": COL_B, "bri": 77},
                         {"fx": fx, "sx": 30, "ix": 250, "col": COL3}], 80, 4),
        ("zones", 158, [{"fx": fx, "sx": 180, "col": [[255, 82, 0, 0]], "bri": 51},
                        {"fx": 0, "col": [[0, 0, 255, 0]]}], 50, 5),
        ("tiny", 10, [{"fx": fx}, {"fx": fx, "col": COL_A}, {"fx": fx, "sx": 255},
                      {"fx": fx, "ix": 255, "col": COL_B}], 30, 6),
        ("one", 1, [{"fx": fx, "col": COL3}], 20, 7),
        # more segments than LEDs: capped to 3 one-LED segments (before 2026-10-28 these
        # were zero-length segments and many effects raised on every frame)
        # (ZeroDivisionError / empty randint) and the loop's error path is pinned too
        ("zero", 3, [{"fx": fx}, {"fx": fx, "col": COL_A}, {"fx": 0}, {"fx": fx}], 20, 11),
    ]


def shell_cases():
    """The loop shell around the effects: master off, a segment off, live mode."""
    return [
        ("master_off", 40, [{"fx": 9}], 10, 8, {"on": False}),
        ("seg_off", 40, [{"fx": 9}, {"fx": 3, "on": False}], 20, 9, {}),
        ("live_expires", 40, [{"fx": 9}], 200, 10, {"live_for": 1.0}),
    ]


class _Stop(BaseException):
    """BaseException so the loop's `except Exception` cannot swallow it."""


class FakeClock:
    def __init__(self, max_sleeps):
        self.now = 1_000_000.0
        self.sleeps = []
        self.max_sleeps = max_sleeps

    def time(self):
        return self.now

    def sleep(self, d):
        self.sleeps.append(repr(d))
        self.now += d
        if len(self.sleeps) >= self.max_sleeps:
            raise _Stop()

    def strftime(self, fmt, *a):
        return "2026-01-01T00:00:00"


class _NoThread:
    def __init__(self, *a, **kw):
        pass

    def start(self):
        pass


def _loaded_fake_pixels(led_count):
    """The list-backed buffer from this directory's conftest.

    Importing that file again would define a second class and re-register its fixtures.
    Pytest has already loaded it; reuse that module. The constructor then never opens SPI.
    """
    import sys
    target = pathlib.Path(__file__).resolve().with_name("conftest.py")
    for module in sys.modules.values():
        file = getattr(module, "__file__", None)
        if file and pathlib.Path(file).resolve() == target:
            return module.FakePixels(None, led_count, brightness=0.5)
    raise RuntimeError("shim conftest was not loaded")


def make_shim(led_count, presets_file):
    """Construct a shim without hardware or background threads.

    The golden was captured from the single-file shim through an earlier version of this
    harness (it set the then-global LED_COUNT/PRESETS_FILE); the constructor shape and
    where time/random live are the only things allowed to differ - the render path is not.
    """
    return shim_mod.WLEDShimPi5(led_count=led_count, pixels=_loaded_fake_pixels(led_count),
                                presets_file=presets_file, start_threads=False)


def _rle(lines):
    """Consecutive identical log lines -> [[line, count], ...] (order kept, readable)."""
    out = []
    for line in lines:
        if out and out[-1][0] == line:
            out[-1][1] += 1
        else:
            out.append([line, 1])
    return out


def run_case(tmp_path, led_count, seg_list, frames, seed, extra=None):
    """-> {"pixels": digest of every show() buffer + every sleep + the final buffer,
           "log": the loop's stdout, run-length encoded}. Kept apart so a reworded log
    line shows up as a readable diff of "log", never as an opaque pixel mismatch."""
    extra = extra or {}
    saved = [(mod, k, getattr(mod, k)) for mod in PATCHED for k in ("time", "random", "threading")
             if hasattr(mod, k)]
    clock = FakeClock(frames)
    rng = random.Random(seed)
    fakes = {"time": clock, "random": rng, "threading": types.SimpleNamespace(Thread=_NoThread, RLock=threading.RLock)}
    for mod, k, _ in saved:
        setattr(mod, k, fakes[k])
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            shim = make_shim(led_count, str(tmp_path / "presets.json"))
            shim.set_state({"on": True, "seg": seg_list})
            if "on" in extra:
                shim.set_state({"on": extra["on"]})
            if "live_for" in extra:
                shim.live = True
                shim.live_timeout = clock.now + extra["live_for"]
        frames_seen = []
        shim.pixels.on_show = lambda px: frames_seen.append(
            hashlib.sha256(repr(px.buf).encode()).hexdigest()[:16])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                shim._effect_loop()
            except _Stop:
                pass
        blob = json.dumps({
            "shows": frames_seen,
            "sleeps": clock.sleeps,
            "final": repr(shim.pixels.buf),
        })
        return {"pixels": hashlib.sha256(blob.encode()).hexdigest(),
                "log": _rle(out.getvalue().splitlines())}
    finally:
        for mod, k, v in saved:
            setattr(mod, k, v)


def _all_digests(tmp_path):
    got = {}
    for fx in FX_IDS:
        for name, n, segs, frames, seed in fx_cases(fx):
            got[f"fx{fx}/{name}"] = run_case(tmp_path, n, segs, frames, seed)
    for name, n, segs, frames, seed, extra in shell_cases():
        got[f"shell/{name}"] = run_case(tmp_path, n, segs, frames, seed, extra)
    return got


@pytest.fixture(scope="module")
def digests(tmp_path_factory):
    return _all_digests(tmp_path_factory.mktemp("golden"))


def test_regen_or_load(digests):
    if os.environ.get("WLED_GOLDEN_REGEN") == "1":
        GOLDEN.write_text(json.dumps(digests, indent=1, sort_keys=True) + "\n")
    assert GOLDEN.exists(), "golden missing: regenerate from the reference code"


@pytest.mark.parametrize("fx", FX_IDS + ["shell"])
def test_effect_matches_golden(digests, fx):
    golden = json.loads(GOLDEN.read_text())
    prefix = f"fx{fx}/" if fx != "shell" else "shell/"
    keys = sorted(k for k in golden if k.startswith(prefix))
    assert keys, f"no golden cases for {prefix}"
    bad_px = [k for k in keys if digests[k]["pixels"] != golden[k]["pixels"]]
    bad_log = {k: {"want": golden[k]["log"], "got": digests[k]["log"]}
               for k in keys if digests[k]["log"] != golden[k]["log"]}
    assert not bad_px, f"pixel output changed for: {bad_px}"
    assert not bad_log, f"log output changed: {json.dumps(bad_log, indent=1)}"


def test_golden_covers_every_case(digests):
    golden = json.loads(GOLDEN.read_text())
    assert set(golden) == set(digests)


def test_unknown_effect_logs_once_per_switch_at_any_frame(capsys):
    from ocd_wled.shim.segments import Segment
    px = [(0, 0, 0)] * 4
    seg, ss = Segment(stop=4, fx=200), {}
    cols = ((9, 9, 9), (0, 0, 0), (0, 0, 0))
    effects_mod.fx_unknown(px, seg, ss, 57, cols)      # not frame 0: used to be silent
    effects_mod.fx_unknown(px, seg, ss, 58, cols)
    seg.fx = -1
    effects_mod.fx_unknown(px, seg, ss, 59, cols)
    assert capsys.readouterr().out.splitlines() == [
        "Effect 200 (unknown(200)) not implemented, using solid",
        "Effect -1 (unknown(-1)) not implemented, using solid"]
    assert px == [(9, 9, 9)] * 4
