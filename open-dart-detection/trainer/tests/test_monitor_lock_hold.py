"""The reader threads must not be blocked while a median burst is computed.

MEASURED on the rig (0.5.5, DT_PERF=1, ~3 min of live play): the per-camera buffer append —
which is just `deque.append` under `self._lock` — cost **8.6 s on cam1 and cam2** while cam0 paid
**13 ms**. p50/p95 were both 0.01 ms, so this is not steady cost: it is a small number of very
long stalls (~86 ms each).

The asymmetry names the cause. `snapshot()` and `_settled_frames()` both run `median_burst()` —
a per-pixel median over 1280x720x3 frames, for THREE cameras — while holding `self._lock`. Every
reader thread needs that same lock 30x/second just to append its frame, so every settle stalls all
three cameras behind hundreds of milliseconds of numpy.

The fix is not to make the median faster: it is to stop holding a lock across CPU work. Copy the
frame REFERENCES under the lock (cheap), compute outside it. Safe because stored frames are never
mutated — each `cap.read()` produces a fresh array — and holding references keeps evicted frames
alive for the duration of the computation.
"""
import threading
import time

import numpy as np

from trainer import monitor as monitor_mod
from trainer.monitor import CameraMonitor

H, W = 180, 320


def _frame():
    return np.full((H, W, 3), 60, np.uint8)


def _monitor():
    m = CameraMonitor(devices={0: "/dev/null", 1: "/dev/null", 2: "/dev/null"})
    now = time.time()
    for c in (0, 1, 2):
        m._caps[c] = object()                     # pretend the camera is open
        for i in range(5):
            m._buf[c].append((now - i * 0.03, _frame()))
    return m, now


def _lock_free_during(fn, m) -> bool:
    """True if another thread could take m._lock while `fn` was running.

    `median_burst` is monkeypatched slow so the window is unambiguous — this asserts the LOCKING
    DISCIPLINE, not a timing coincidence.
    """
    got = threading.Event()

    def _slow_median(frames):
        time.sleep(0.25)                          # the expensive numpy work, stood in for
        return frames[-1]

    orig = monitor_mod.median_burst
    monitor_mod.median_burst = _slow_median
    try:
        def _grabber():
            time.sleep(0.05)                      # let fn get into the median
            if m._lock.acquire(timeout=0.10):     # must NOT be held by the median
                m._lock.release()
                got.set()

        t = threading.Thread(target=_grabber)
        t.start()
        fn()
        t.join()
    finally:
        monitor_mod.median_burst = orig
    return got.is_set()


def test_snapshot_does_not_hold_the_lock_while_computing_the_median():
    m, _ = _monitor()
    assert _lock_free_during(m.snapshot, m), \
        "snapshot() held self._lock across median_burst — every reader thread stalls behind it"


def test_settled_frames_does_not_hold_the_lock_while_computing_the_median():
    m, now = _monitor()
    assert _lock_free_during(lambda: m._settled_frames(now - 1.0, min_frames=1), m), \
        "_settled_frames() held self._lock across median_burst — same stall, on the settle path"


def test_snapshot_still_returns_one_median_frame_per_camera():
    """The fix must not change what these return — only when the lock is held."""
    m, _ = _monitor()
    out = m.snapshot()
    assert set(out) == {0, 1, 2}
    assert all(f.shape == (H, W, 3) for f in out.values())


def test_settled_frames_still_gates_on_too_few_fresh_frames():
    """Its contract: None means 'not yet, wait' — that check reads the buffer and must stay
    inside the lock even though the median moves out."""
    m, now = _monitor()
    assert m._settled_frames(now + 5.0, min_frames=3) is None      # nothing that fresh exists
    assert m._settled_frames(now - 1.0, min_frames=3) is not None
