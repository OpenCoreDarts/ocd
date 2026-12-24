"""clock_synced: each branch via an injected probe. No real adjtimex required."""
import ctypes
import sys
from datetime import datetime, timezone

import pytest

from trainer import clock
from trainer.clock import BUILD_EPOCH, SYNC_FILE, TIME_ERROR, _Timex, _read_adjtimex, clock_synced

_MISSING = "/no/such/timesync/synchronized"


def _reset() -> None:
    clock._cache_mono = -1.0e9
    clock._cache_value = False


def test_build_epoch_is_2026_12_01_utc() -> None:
    assert BUILD_EPOCH == int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp())


def test_time_error_is_the_kernel_constant() -> None:
    assert TIME_ERROR == 5


@pytest.mark.parametrize("rc", [0, 1, 4, 6])
def test_linux_adjtimex_other_than_time_error_is_synced(rc: int) -> None:
    assert clock_synced(_linux=True, _adjtimex=lambda: rc, _sync_file=_MISSING) is True


def test_linux_time_error_without_the_file_is_not_synced() -> None:
    assert clock_synced(_linux=True, _adjtimex=lambda: TIME_ERROR, _sync_file=_MISSING) is False


def test_linux_failed_syscall_is_not_a_clock_state() -> None:
    # -1 is errno, not "anything but TIME_ERROR".
    assert clock_synced(_linux=True, _adjtimex=lambda: -1, _sync_file=_MISSING) is False


def test_linux_sync_file_covers_time_error(tmp_path) -> None:
    mark = tmp_path / "synchronized"
    mark.write_text("")
    assert clock_synced(_linux=True, _adjtimex=lambda: TIME_ERROR, _sync_file=str(mark)) is True


def test_linux_sync_file_covers_a_raising_adjtimex(tmp_path) -> None:
    mark = tmp_path / "synchronized"
    mark.write_text("")

    def boom() -> int:
        raise OSError("no adjtimex")

    assert clock_synced(_linux=True, _adjtimex=boom, _sync_file=str(mark)) is True


def test_linux_both_probes_failing_is_not_synced() -> None:
    def boom() -> int:
        raise OSError("no adjtimex")

    assert clock_synced(_linux=True, _adjtimex=boom, _sync_file=_MISSING) is False


def test_linux_file_probe_raising_fail_closes(monkeypatch) -> None:
    def boom_adj() -> int:
        raise OSError("no adjtimex")

    def boom_file(_path: str) -> bool:
        raise OSError("unreadable")

    monkeypatch.setattr(clock, "_sync_present", boom_file)
    assert clock_synced(_linux=True, _adjtimex=boom_adj, _sync_file=SYNC_FILE) is False


def test_linux_ignores_dt_clock_synced() -> None:
    assert clock_synced(
        _linux=True, _adjtimex=lambda: TIME_ERROR, _sync_file=_MISSING, _env="1",
        _now=BUILD_EPOCH,
    ) is False


def test_non_linux_does_not_call_adjtimex() -> None:
    def boom() -> int:
        raise AssertionError("adjtimex on a non-linux probe")

    assert clock_synced(_linux=False, _adjtimex=boom, _now=float(BUILD_EPOCH), _env="") is True


def test_non_linux_before_the_epoch_is_not_synced() -> None:
    assert clock_synced(_linux=False, _now=float(BUILD_EPOCH - 1), _env="") is False


def test_non_linux_env_flag_overrides_a_stale_clock() -> None:
    assert clock_synced(_linux=False, _now=float(BUILD_EPOCH - 1), _env="1") is True


def test_non_linux_other_env_values_are_not_the_flag() -> None:
    assert clock_synced(_linux=False, _now=float(BUILD_EPOCH - 1), _env="true") is False
    assert clock_synced(_linux=False, _now=float(BUILD_EPOCH - 1), _env="0") is False


def test_probes_do_not_write_the_cache(monkeypatch) -> None:
    _reset()
    state = {"rc": 0}

    def adj() -> int:
        return state["rc"]

    monkeypatch.setattr(clock, "_is_linux", lambda: True)
    monkeypatch.setattr(clock, "_read_adjtimex", adj)
    monkeypatch.setattr(clock, "_sync_present", lambda _path: False)
    assert clock_synced() is True
    state["rc"] = TIME_ERROR
    assert clock_synced(_linux=True, _adjtimex=lambda: TIME_ERROR, _sync_file=_MISSING) is False
    # The probed False must not replace the cached True, even though a fresh read is now 5.
    assert clock_synced() is True


def test_unprobed_call_is_cached(monkeypatch) -> None:
    _reset()
    calls = {"n": 0}

    def adj() -> int:
        calls["n"] += 1
        return 0

    monkeypatch.setattr(clock, "_is_linux", lambda: True)
    monkeypatch.setattr(clock, "_read_adjtimex", adj)
    monkeypatch.setattr(clock, "_sync_present", lambda _path: False)
    assert clock_synced() is True
    assert clock_synced() is True
    assert calls["n"] == 1
    clock._cache_mono = 0.0
    assert clock_synced() is True
    assert calls["n"] == 2


def test_lp64_timex_is_208_bytes() -> None:
    if sys.maxsize <= 2**32:
        pytest.skip("32-bit timex is the time64 layout")
    assert ctypes.sizeof(_Timex) == 208


@pytest.mark.skipif(not sys.platform.startswith("linux") or sys.maxsize <= 2**32,
                    reason="LP64 Linux adjtimex")
def test_live_adjtimex_returns_a_small_nonnegative_state() -> None:
    rc = _read_adjtimex()
    assert type(rc) is int
    assert 0 <= rc < 16


def test_a_32_bit_build_skips_adjtimex(monkeypatch) -> None:
    monkeypatch.setattr(clock.sys, "maxsize", 2**31)
    called = {"n": 0}

    def boom(*_args: object, **_kwargs: object) -> None:
        called["n"] += 1
        raise AssertionError("adjtimex")

    monkeypatch.setattr(clock.ctypes, "CDLL", boom)
    with pytest.raises(OSError, match="LP64"):
        _read_adjtimex()
    assert called["n"] == 0
