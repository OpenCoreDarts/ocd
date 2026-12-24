"""LedController: fire-and-forget posts; ONE revert timer restarted per flash;
set_steady applies now UNLESS a flash is pending — then the revert lands on the
new steady (verdict flash for dart 3 vs visit_full race). Timers injected."""
from ocd_wled.controller import LedController


class FakeTimer:
    instances = []

    def __init__(self, interval, function, args=()):
        self.interval, self.function, self.args = interval, function, args
        self.cancelled = self.started = False
        FakeTimer.instances.append(self)

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True

    def fire(self):
        if not self.cancelled:
            self.function(*self.args)


def _ctl(posts):
    FakeTimer.instances = []
    return LedController("http://localhost", post_fn=posts.append,
                         timer_factory=FakeTimer)


GREEN = {"seg": [{"fx": 0, "col": [[0, 255, 0]]}]}
YELLOW = {"seg": [{"fx": 0, "col": [[255, 210, 0]]}]}
FLASH = {"seg": [{"fx": 0, "col": [[255, 0, 0]]}]}


def test_flash_posts_then_reverts_to_steady_on_timer():
    posts = []
    ctl = _ctl(posts)
    ctl.set_steady(GREEN)
    ctl.flash(FLASH, 1.5)
    assert posts == [GREEN, FLASH]
    FakeTimer.instances[-1].fire()
    assert posts == [GREEN, FLASH, GREEN]


def test_steady_change_during_flash_defers_to_revert():
    """visit_full arriving during dart 3's verdict flash must not clobber the
    flash — the revert lands on the NEW steady instead."""
    posts = []
    ctl = _ctl(posts)
    ctl.set_steady(GREEN)
    ctl.flash(FLASH, 1.5)
    ctl.set_steady(YELLOW)
    assert posts == [GREEN, FLASH], "steady change must not interrupt the flash"
    FakeTimer.instances[-1].fire()
    assert posts[-1] == YELLOW


def test_second_flash_cancels_first_revert():
    posts = []
    ctl = _ctl(posts)
    ctl.set_steady(GREEN)
    ctl.flash(FLASH, 1.5)
    first = FakeTimer.instances[-1]
    ctl.flash(FLASH, 1.5)
    assert first.cancelled
    first.fire()
    assert posts.count(GREEN) == 1          # only the initial steady apply


def test_set_steady_applies_immediately_when_no_flash_pending():
    posts = []
    ctl = _ctl(posts)
    ctl.set_steady(GREEN)
    assert posts == [GREEN]
    assert FakeTimer.instances == []


def test_cancel_all_stops_pending_revert_and_keeps_silence():
    posts = []
    ctl = _ctl(posts)
    ctl.set_steady(GREEN)
    ctl.flash(FLASH, 5.0)
    ctl.cancel_all()
    assert FakeTimer.instances[-1].cancelled
    assert posts[-1] == FLASH               # no re-apply on cancel (disconnect path)


def test_post_failure_is_swallowed():
    def boom(state):
        raise OSError("wled down")
    ctl = LedController("http://localhost", post_fn=boom, timer_factory=FakeTimer)
    ctl.set_steady(GREEN)
    ctl.flash(FLASH, 1.0)                   # must not raise


def test_a_superseded_revert_that_already_started_does_nothing():
    """Timer.cancel() cannot stop a callback that is already running. Dart 1's revert can be
    mid-flight when dart 2 flashes; it used to clear dart 2's timer and repaint the steady,
    cutting dart 2's flash short."""
    posts = []
    ctl = _ctl(posts)
    ctl.set_steady(GREEN)
    ctl.flash(FLASH, 1.5)                        # dart 1
    old = FakeTimer.instances[-1]
    ctl.flash(YELLOW, 1.5)                       # dart 2 supersedes it
    n = len(posts)
    old.function(*old.args)                      # dart 1's callback runs anyway (the race)
    assert len(posts) == n, "a stale revert must not repaint over the newer flash"
    FakeTimer.instances[-1].fire()               # dart 2's own revert still lands
    assert posts[-1] == GREEN


def test_cancel_all_also_disarms_a_revert_already_in_flight():
    posts = []
    ctl = _ctl(posts)
    ctl.set_steady(GREEN)
    ctl.flash(FLASH, 1.5)
    t = FakeTimer.instances[-1]
    ctl.cancel_all()                             # SSE dropped: no leftover repaint
    n = len(posts)
    t.function(*t.args)
    assert len(posts) == n


def test_apply_swallows_network_errors_only():
    import http.client
    import urllib.error
    for err in (urllib.error.URLError("refused"), TimeoutError("slow"),
                http.client.RemoteDisconnected("gone")):
        def post(state, err=err):
            raise err
        LedController("http://localhost", post_fn=post, timer_factory=FakeTimer).apply(GREEN)

    def bug(state):
        raise TypeError("not JSON serializable")
    import pytest
    with pytest.raises(TypeError):
        LedController("http://localhost", post_fn=bug, timer_factory=FakeTimer).apply(GREEN)


def test_preempt_cancels_verdict_flash_and_applies_steady_immediately():
    """Takeout passes `preempt=True` so a leftover verdict flash from the just-pulled visit
    cannot hold the next player's color change past the trainer's post-pull suppress window."""
    posts = []
    ctl = _ctl(posts)
    ctl.set_steady(GREEN)
    ctl.flash(FLASH, 1.5)
    t = FakeTimer.instances[-1]
    ctl.set_steady(YELLOW, preempt=True)
    assert t.cancelled is True
    assert posts == [GREEN, FLASH, YELLOW]
    t.function(*t.args)                          # racing callback after cancel is a no-op
    assert posts == [GREEN, FLASH, YELLOW]


def test_preempt_never_interrupts_held_celebration_flash():
    posts = []
    ctl = _ctl(posts)
    ctl.set_steady(GREEN)
    ctl.flash(FLASH, 2.5, hold=True)
    t = FakeTimer.instances[-1]
    ctl.set_steady(YELLOW, preempt=True)
    assert t.cancelled is False
    assert posts == [GREEN, FLASH], "celebration rainbow must finish before steady applies"
    t.fire()
    assert posts == [GREEN, FLASH, YELLOW]
