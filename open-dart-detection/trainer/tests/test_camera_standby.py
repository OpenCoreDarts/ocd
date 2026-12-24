"""When the cameras may sleep — the pure rule."""
from trainer.camera_standby import CameraStandby


class _Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _sb(minutes=15, lease_s=30):
    clk = _Clock()
    return CameraStandby(minutes, lease_s, clock=clk), clk


def test_idle_sleeps_exactly_at_the_minute_not_one_tick_before():
    sb, clk = _sb(15)
    clk.t += 15 * 60 - 0.5
    assert sb.tick(None) is False
    clk.t += 0.5
    assert sb.tick(None) is True


def test_zero_minutes_never_sleeps():
    sb, clk = _sb(0)
    clk.t += 10 * 3600
    assert sb.tick(None) is False and sb.sleep_in_s() is None and not sb.enabled


def test_a_game_a_held_visit_a_calibration_or_an_online_seat_never_sleep():
    for busy in ("game", "held", "calibrating", "online"):
        sb, clk = _sb(15)
        for _ in range(100):
            clk.t += 60
            assert sb.tick(busy) is False, busy


def test_the_timer_starts_when_the_game_ends_not_when_it_started():
    sb, clk = _sb(15)
    clk.t += 3600
    assert sb.tick("game") is False          # an hour of play
    clk.t += 14 * 60
    assert sb.tick(None) is False            # 14 minutes after the end
    clk.t += 60
    assert sb.tick(None) is True


def test_every_wake_trigger_resets_the_timer():
    sb, clk = _sb(15)
    clk.t += 14 * 60
    sb.touch("wake_button")
    clk.t += 14 * 60
    assert sb.tick(None) is False
    assert sb.sleep_in_s() == 60.0


def test_a_lease_holds_only_while_it_is_renewed():
    sb, clk = _sb(1, lease_s=30)
    clk.t += 50
    sb.lease("cameras_pane")
    clk.t += 20                              # 70 s idle, but the pane asked 20 s ago
    assert sb.tick(None) is False
    clk.t += 31                              # tab closed: 31 s since its last request
    assert sb.live_leases() == []
    clk.t += 60
    assert sb.tick(None) is True


def test_a_requested_sleep_is_refused_only_by_real_work_never_by_a_lease():
    sb, _ = _sb(0)
    sb.lease("motion_jpg")
    assert sb.refuse_sleep(None) is None
    assert sb.refuse_sleep("game") == "game"
    sb.drop_leases()
    assert sb.live_leases() == []
