"""The decision worker's 400ms tick was a BLIND sleep: a settled dart waited up to
400ms (avg ~200) in the monitor's queue for the next tick — pure latency
(measured: settle 0.45s + tick 0..0.4 + propose 0.13s ≈ 0.8s dart→LED). The kick
semaphore lets the monitor's FSM thread wake the worker the moment it queues an
event: identical decision code, just sooner. Without a kick (tests, manual rigs)
the periodic tick is unchanged."""
import threading
import time
from types import SimpleNamespace

from trainer.worker import DecisionWorker


class _Pipe:
    def __init__(self):
        self.calls = []

    def decide_once(self):
        self.calls.append(time.monotonic())
        return {"event": False}


def _ctx():
    return SimpleNamespace(maybe_apply_fieldab=lambda **kw: None,
                           maybe_swap_model=lambda: None,
                           elog=lambda *a, **kw: None)


def _wait_for_ticks(pipe, n, interval):
    """Return as soon as the worker has ticked n times, instead of sleeping a fixed span. The
    deadline is derived from the interval (20 of them) so a slow CI box still has room."""
    deadline = time.monotonic() + 20 * interval
    while len(pipe.calls) < n and time.monotonic() < deadline:
        time.sleep(interval / 5)
    return len(pipe.calls)


def test_kick_wakes_worker_immediately():
    """interval=5s would mean a 5s wait; the kick must cut through it."""
    kick = threading.Semaphore(0)
    pipe = _Pipe()
    w = DecisionWorker(_ctx(), pipe, interval=5.0, kick=kick)
    w.start()
    try:
        time.sleep(0.15)
        assert pipe.calls == [], "nothing should tick before the kick at interval=5s"
        t0 = time.monotonic()
        kick.release()
        deadline = time.monotonic() + 1.0
        while not pipe.calls and time.monotonic() < deadline:
            time.sleep(0.01)
        assert pipe.calls, "kick did not wake the worker"
        assert pipe.calls[0] - t0 < 0.5, "wake took %.3fs — not a wake, a tick" % (pipe.calls[0] - t0)
    finally:
        # The worker is parked in kick.acquire(timeout=5s): set stop, then kick it awake so it
        # sees the flag now — otherwise stop()'s join waits out its whole 2s timeout.
        w._stop.set()
        kick.release()
        w.stop()


def test_periodic_tick_still_runs_with_idle_kick():
    """The tick is not only for darts (dispute timeouts, fieldab, OTA swap) — with a
    kick attached but never released, the interval fallback must keep ticking."""
    kick = threading.Semaphore(0)
    pipe = _Pipe()
    w = DecisionWorker(_ctx(), pipe, interval=0.05, kick=kick)
    w.start()
    try:
        assert _wait_for_ticks(pipe, 2, w.interval) >= 2
    finally:
        w.stop()


def test_no_kick_keeps_legacy_behavior():
    pipe = _Pipe()
    w = DecisionWorker(_ctx(), pipe, interval=0.05)
    w.start()
    try:
        assert _wait_for_ticks(pipe, 2, w.interval) >= 2
    finally:
        w.stop()


def test_stop_is_prompt_with_kick():
    w = DecisionWorker(_ctx(), _Pipe(), interval=0.2, kick=threading.Semaphore(0))
    w.start()
    thread = w._t
    assert thread is not None
    t0 = time.monotonic()
    w.stop()
    assert time.monotonic() - t0 < 1.5
    assert not thread.is_alive()


def test_monitor_emit_releases_kick():
    """_emit (the FSM thread's queue-append) must release the kick — that is the wake."""
    from trainer.monitor import CameraMonitor
    kick = threading.Semaphore(0)
    m = CameraMonitor({}, kick=kick)          # no cameras: threads only start in .start()
    m._emit({}, flight=None, peak=42)
    assert kick.acquire(timeout=0.2), "emit did not release the kick"
    assert m.poll_event() == {}               # the event itself is queued as before
