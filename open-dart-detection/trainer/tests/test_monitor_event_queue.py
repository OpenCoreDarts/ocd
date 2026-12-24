"""A settled throw nobody has collected yet must not be destroyed by the next one.

monitor.py used a bare `self._event = ev` into a single slot. With no client
polling, the second dart overwrote the first, so even a rig
that later got asked had nothing to give. Depth alone is not the fix: `_event`,
`last_peak` (the bounce signal) and `_flight` are assigned together and were consumed
separately, so a queue of bare frame sets scores dart #2 against dart #1's flight
frames — a bounce misread with nothing in the log to show for it.
"""
import pytest


@pytest.fixture
def monitor_stub():
    from trainer.monitor import CameraMonitor
    m = CameraMonitor({})          # init only: no devices, no threads
    return m


def test_two_settled_throws_both_survive(monitor_stub):
    monitor_stub._emit({"f": 1}, flight={"fl": 1}, peak=100.0)
    monitor_stub._emit({"f": 2}, flight={"fl": 2}, peak=200.0)
    a = monitor_stub.poll_event()
    b = monitor_stub.poll_event()
    assert a == {"f": 1} and b == {"f": 2}
    assert monitor_stub.poll_event() is None


def test_each_throw_keeps_its_own_flight_and_peak(monitor_stub):
    """The desync that would silently misread a bounce."""
    monitor_stub._emit({"f": 1}, flight={"fl": 1}, peak=100.0)
    monitor_stub._emit({"f": 2}, flight={"fl": 2}, peak=999.0)
    a_frames = monitor_stub.poll_event()
    assert a_frames == {"f": 1}
    assert monitor_stub.last_peak == 100.0
    assert monitor_stub._flight == {"fl": 1}
    b_frames = monitor_stub.poll_event()
    assert b_frames == {"f": 2}
    assert monitor_stub.last_peak == 999.0
    assert monitor_stub._flight == {"fl": 2}


def test_queue_is_bounded_and_says_so_when_it_drops(monitor_stub):
    for i in range(12):
        monitor_stub._emit({"f": i}, flight=None, peak=1.0)
    got = []
    while True:
        e = monitor_stub.poll_event()
        if e is None:
            break
        got.append(e["f"])
    assert len(got) == 8, got
    assert got[0] == 4, "drop-oldest: the newest 8 survive"
    assert monitor_stub.dropped_events == 4


def test_suppress_flushes_the_queue(monitor_stub):
    """suppress() callers (takeout, new visit, /game/new) all mean 'a hand is in the
    way'. Anything parked before the hand arrived is not trustworthy."""
    monitor_stub._emit({"f": 1}, flight=None, peak=1.0)
    monitor_stub._emit({"f": 2}, flight=None, peak=1.0)
    monitor_stub.suppress(2.0)
    assert monitor_stub.poll_event() is None


def test_poll_event_bundle_returns_whole_bundle(monitor_stub):
    monitor_stub._emit({"f": 1}, flight={"fl": 1}, peak=42.0)
    b = monitor_stub.poll_event_bundle()
    assert b == {"frames": {"f": 1}, "flight": {"fl": 1}, "peak": 42.0,
                 "landed_at": None,   # landed_at: speculation correlation key (0.9.8)
                 "motion_at": None}   # motion_at: the dart arriving, for landing -> visible (0.11.94)
