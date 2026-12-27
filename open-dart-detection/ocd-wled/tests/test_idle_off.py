"""The strip goes dark after some quiet minutes without a game, and comes back in time.

It must never go dark under an open game, and it must be lit again before the board photographs
itself for the next one: the light changes what the cameras see."""
import json

import pytest

from ocd_wled import main as m
from ocd_wled.config import Config, from_env
from ocd_wled.idle_off import IdleOff
from ocd_wled.state_machine import GREEN, LedStateMachine
from ocd_wled.zones import OFF, ZoneRenderer
from tests.spy import SpyCtl

CFG = Config()
IDLE = ZoneRenderer(CFG).idle()


class Timer:
    made: list["Timer"] = []

    def __init__(self, interval, function):
        self.interval, self.function = interval, function
        self.cancelled = self.started = False
        Timer.made.append(self)

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True

    def fire(self):
        self.function()          # also when cancelled: a callback that has begun cannot be stopped


@pytest.fixture(autouse=True)
def _no_old_timers():
    Timer.made = []


def _sm(playing=False, minutes=10.0):
    """A state machine whose board answers `playing` (True / False / None = it cannot tell)."""
    ctl = SpyCtl()
    says = {"playing": playing}
    idle = IdleOff(ctl, minutes, lambda: says["playing"], timer_factory=Timer)
    return LedStateMachine(CFG, ctl, idle_off=idle), ctl, says


def _ev(type_, **data):
    return {"id": 1, "v": 1, "type": type_, "ts": 0, "data": data}


def _running():
    return [t for t in Timer.made if t.started and not t.cancelled]


def _after_a_game(**kw):
    sm, ctl, says = _sm(**kw)
    sm.handle(_ev("game_start"))
    sm.handle(_ev("game_over", winner="Ann"))
    return sm, ctl, says


def test_the_strip_goes_dark_ten_minutes_after_the_game():
    sm, ctl, _ = _after_a_game()
    assert ctl.calls[-1] == ("steady", IDLE)
    assert [t.interval for t in _running()] == [600.0]
    _running()[0].fire()
    assert ctl.calls[-1] == ("steady", OFF)


def test_an_abandoned_game_goes_dark_too():
    sm, ctl, _ = _sm()
    sm.handle(_ev("game_start"))
    sm.handle(_ev("game_abandon", reason="end"))
    _running()[0].fire()
    assert ctl.calls[-1] == ("steady", OFF)


def test_the_next_game_stops_the_countdown():
    sm, ctl, _ = _after_a_game()
    late = _running()[0]
    sm.handle(_ev("game_start"))
    assert _running() == []
    late.fire()                                  # it had begun just before the game did
    assert ctl.calls[-1] == ("steady", ZoneRenderer(CFG).status(GREEN))


def test_a_dart_stops_the_countdown():
    """After a reconnect in the middle of a game there was no game_start to see."""
    sm, ctl, _ = _after_a_game()
    sm.handle(_ev("dart_landed", outcome="scored", run_id="r", throw_in_visit=1))
    assert _running() == []


@pytest.mark.parametrize("answer", [True, None])
def test_a_board_that_plays_or_cannot_say_keeps_its_light(answer):
    sm, ctl, says = _after_a_game(playing=answer)
    before = list(ctl.calls)
    _running()[-1].fire()
    assert ctl.calls == before
    says["playing"] = False                      # asked again after another quiet while
    Timer.made[-1].fire()
    assert ctl.calls[-1] == ("steady", OFF)


def test_a_game_that_starts_while_the_board_is_asked_keeps_its_light():
    ctl = SpyCtl()
    box: dict = {}

    def ask():
        box["sm"].handle(_ev("board_wake"))      # the board wakes between the question and the answer
        return False
    idle = IdleOff(ctl, 10.0, ask, timer_factory=Timer)
    box["sm"] = sm = LedStateMachine(CFG, ctl, idle_off=idle)
    sm.handle(_ev("game_start"))
    sm.handle(_ev("game_over"))
    _running()[0].fire()
    assert ("steady", OFF) not in ctl.calls


def test_a_wake_lights_the_dark_strip_before_the_game_starts():
    sm, ctl, _ = _after_a_game()
    _running()[0].fire()
    n = len(Timer.made)
    sm.handle(_ev("board_wake", **{"for": "game_new"}))
    assert ctl.calls[-1] == ("steady", IDLE)
    assert len(Timer.made) == n + 1 and Timer.made[-1].started, "and it counts down again"


def test_a_wake_during_a_game_changes_nothing():
    sm, ctl, _ = _sm()
    sm.handle(_ev("game_start"))
    before = list(ctl.calls)
    sm.handle(_ev("board_wake", **{"for": "detect"}))
    assert ctl.calls == before and _running() == []


def test_an_old_wake_from_a_replay_lights_nothing():
    sm, ctl, _ = _after_a_game()
    _running()[0].fire()
    before = list(ctl.calls)
    sm.handle(_ev("board_wake"), stale=True)
    assert ctl.calls == before


def test_zero_minutes_keeps_the_light_on():
    _after_a_game(minutes=0)
    assert Timer.made == []


# --- the connection to the board -------------------------------------------------------------

def test_connecting_to_an_idle_board_counts_down_without_lighting_the_strip():
    """An update restarts the board at night: a strip that is dark stays dark. One that an
    earlier start left on goes dark after the same quiet while."""
    sm, ctl, _ = _sm()
    sm.on_connect(False)
    assert ctl.calls == []
    _running()[0].fire()
    assert ctl.calls == [("steady", OFF)]


def test_connecting_in_the_middle_of_a_game_knows_that_it_runs():
    sm, ctl, _ = _sm()
    sm.on_connect(True)
    assert _running() == []
    sm.handle(_ev("board_wake"))
    assert ctl.calls == [], "a running game's light is not replaced by the resting one"
    sm.handle(_ev("takeout"))
    assert ctl.calls == [("steady", ZoneRenderer(CFG).status(GREEN))]


def test_a_lost_connection_stops_the_countdown():
    """The board may be off by now, and another program may be using the strip."""
    sm, ctl, _ = _after_a_game()
    sm.on_disconnect()
    assert _running() == []
    before = list(ctl.calls)
    sm.stop()
    assert ctl.calls == before


def test_switching_the_board_off_between_games_darkens_the_strip():
    sm, ctl, _ = _after_a_game()
    sm.stop()
    assert ctl.calls[-1] == ("steady", OFF)
    assert _running() == []


def test_switching_the_board_off_during_a_game_leaves_the_light():
    """The game goes on after the restart, and a changed light would cost its next dart."""
    sm, ctl, _ = _sm()
    sm.handle(_ev("game_start"))
    before = list(ctl.calls)
    sm.stop()
    assert ctl.calls == before


# --- what the board answers ------------------------------------------------------------------

@pytest.mark.parametrize("status,playing", [
    ({"board_wake": True, "state": None}, False),
    ({"board_wake": True, "state": {"x": 1}, "is_over": True}, False),
    ({"board_wake": True, "state": {"x": 1}, "is_over": False}, True),
    ({"board_wake": True, "state": {"x": 1}}, True),
    ({"board_wake": True, "state": None, "online": {"bound": True}}, True),
    ({"board_wake": True, "state": None, "online": {"bound": False}}, False),
    ({"board_wake": True, "state": {"x": 1}, "is_over": True, "held": [{}]}, True),
    ({"state": None}, None),                     # this board would not bring the light back
    ([], None),
])
def test_what_the_board_answers(status, playing):
    assert m.playing(CFG, get_fn=lambda url: status) is playing


def test_a_board_that_does_not_answer_cannot_say():
    def down(url):
        raise OSError("refused")

    def garbage(url):
        return json.loads("<html>")
    assert m.playing(CFG, get_fn=down) is None
    assert m.playing(CFG, get_fn=garbage) is None


def test_the_question_goes_to_the_board():
    asked = []
    m.playing(Config(trainer_url="http://192.0.2.7:8788"), get_fn=lambda url: asked.append(url))
    assert asked == ["http://192.0.2.7:8788/status"]


# --- the setting -----------------------------------------------------------------------------

def test_the_minutes_are_a_setting():
    assert from_env({}).idle_off_min == 10.0
    assert from_env({"IDLE_OFF_MIN": "15"}).idle_off_min == 15.0
    assert from_env({"IDLE_OFF_MIN": "0"}).idle_off_min == 0.0
    assert from_env({"IDLE_OFF_MIN": ""}).idle_off_min == 10.0


def test_less_than_a_minute_counts_as_one():
    """The board repeats its wake at most every 30 seconds."""
    assert from_env({"IDLE_OFF_MIN": "0.2"}).idle_off_min == 1.0


@pytest.mark.parametrize("bad", ["soon", "-5", "nan", "inf"])
def test_a_bad_setting_is_a_clear_error(bad):
    with pytest.raises(SystemExit, match="IDLE_OFF_MIN"):
        from_env({"IDLE_OFF_MIN": bad})
