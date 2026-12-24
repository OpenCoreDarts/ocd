"""Whether the board's clock is NTP-synced (the unified ``tu`` rule).

Linux: the kernel's ``adjtimex`` state (a read, ``modes = 0`` — not ``ADJ_OFFSET_SS_READ``)
is synced when the call succeeds and the state is anything but ``TIME_ERROR`` (5), or when
systemd has written ``/run/systemd/timesync/synchronized``. A negative return is a failed
syscall, not a clock state, so it does not count as synced. ``DT_CLOCK_SYNCED`` and
``BUILD_EPOCH`` are the non-Linux fallback only: a stray env var on a rig must not mark
an unsynced clock synced.

Never raises. Any error is not synced (fail closed). The unprobed call is cached for a
couple of seconds; injected probes skip the cache.
"""
from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from collections.abc import Callable

# A non-Linux clock earlier than this build is not synced.
BUILD_EPOCH = 1796083200

TIME_ERROR = 5
SYNC_FILE = "/run/systemd/timesync/synchronized"
_CACHE_S = 2.0

_cache_lock = threading.Lock()
_cache_mono: float = -1.0e9
_cache_value: bool = False


class _Timeval(ctypes.Structure):
    _fields_ = [("tv_sec", ctypes.c_long), ("tv_usec", ctypes.c_long)]


class _Timex(ctypes.Structure):
    """glibc ``struct timex`` on LP64 (the ``#else`` branch of ``bits/timex.h``).

    ``modes`` is ``unsigned int``; the next field is a long, so ctypes inserts the
    4-byte alignment pad itself. 208 bytes. The 32-bit time64 layout is different and
    is not used: a wrong size would let the kernel write past this buffer.
    """

    _fields_ = [
        ("modes", ctypes.c_uint),
        ("offset", ctypes.c_long),
        ("freq", ctypes.c_long),
        ("maxerror", ctypes.c_long),
        ("esterror", ctypes.c_long),
        ("status", ctypes.c_int),
        ("constant", ctypes.c_long),
        ("precision", ctypes.c_long),
        ("tolerance", ctypes.c_long),
        ("time", _Timeval),
        ("tick", ctypes.c_long),
        ("ppsfreq", ctypes.c_long),
        ("jitter", ctypes.c_long),
        ("shift", ctypes.c_int),
        ("stabil", ctypes.c_long),
        ("jitcnt", ctypes.c_long),
        ("calcnt", ctypes.c_long),
        ("errcnt", ctypes.c_long),
        ("stbcnt", ctypes.c_long),
        ("tai", ctypes.c_int),
        ("_pad0", ctypes.c_int),
        ("_pad1", ctypes.c_int),
        ("_pad2", ctypes.c_int),
        ("_pad3", ctypes.c_int),
        ("_pad4", ctypes.c_int),
        ("_pad5", ctypes.c_int),
        ("_pad6", ctypes.c_int),
        ("_pad7", ctypes.c_int),
        ("_pad8", ctypes.c_int),
        ("_pad9", ctypes.c_int),
        ("_pad10", ctypes.c_int),
    ]


def _is_linux() -> bool:
    return sys.platform.startswith("linux")


def _env_synced() -> str:
    return os.environ.get("DT_CLOCK_SYNCED", "")


def _sync_present(path: str) -> bool:
    return os.path.exists(path)


def _read_adjtimex() -> int:
    """Kernel clock state. ``modes = 0`` reads; it does not step or slew the clock.

    Returns the syscall's integer, including a negative failure. 32-bit raises so the
    caller falls through to the systemd file instead of using the wrong struct.
    """
    if sys.maxsize <= 2**32:
        raise OSError("adjtimex layout is LP64 only")
    buf = _Timex()
    buf.modes = 0
    libc = ctypes.CDLL(None, use_errno=True)
    fn = libc.adjtimex
    fn.argtypes = [ctypes.POINTER(_Timex)]
    fn.restype = ctypes.c_int
    return int(fn(ctypes.byref(buf)))


def _linux_synced(adj: Callable[[], int], sync_file: str) -> bool:
    adj_ok = False
    try:
        rc = adj()
        adj_ok = type(rc) is int and rc >= 0 and rc != TIME_ERROR
    except Exception:
        adj_ok = False
    file_ok = False
    try:
        file_ok = _sync_present(sync_file)
    except Exception:
        file_ok = False
    return adj_ok or file_ok


def _fallback_synced(now: float, env: str) -> bool:
    if env == "1":
        return True
    return float(now) >= BUILD_EPOCH


def clock_synced(
    *,
    _linux: bool | None = None,
    _adjtimex: Callable[[], int] | None = None,
    _sync_file: str | None = None,
    _now: float | None = None,
    _env: str | None = None,
) -> bool:
    """True when the clock is synced. Injected probes are for tests; they skip the cache.

    ``_env=None`` reads ``DT_CLOCK_SYNCED``. Pass ``_env=""`` for unset.
    """
    global _cache_mono, _cache_value
    probed = (
        _linux is not None or _adjtimex is not None or _sync_file is not None
        or _now is not None or _env is not None
    )
    try:
        if not probed:
            with _cache_lock:
                now_m = time.monotonic()
                if now_m - _cache_mono < _CACHE_S:
                    return _cache_value
                value = _evaluate(None, None, None, None, None)
                _cache_mono = now_m
                _cache_value = value
                return value
        return _evaluate(_linux, _adjtimex, _sync_file, _now, _env)
    except Exception:
        return False


def _evaluate(
    linux: bool | None,
    adj: Callable[[], int] | None,
    sync_file: str | None,
    now: float | None,
    env: str | None,
) -> bool:
    on_linux = _is_linux() if linux is None else linux
    if on_linux:
        return _linux_synced(
            _read_adjtimex if adj is None else adj,
            SYNC_FILE if sync_file is None else sync_file,
        )
    flag = _env_synced() if env is None else env
    wall = time.time() if now is None else now
    return _fallback_synced(wall, flag)
