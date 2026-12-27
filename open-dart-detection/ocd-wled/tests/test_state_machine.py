"""LedStateMachine: orange = no game, green = ready, yellow = visit full (wait for pull),
verdict flash white = good hit / red = miss/bounce/bust, rainbow = win. The white motion
/ yellow landed cues are gone: they changed board illumination inside the measurement
window. Stale events update phase but never flash."""
from ocd_wled.config import Config
from ocd_wled.state_machine import GREEN, RED, WHITE, YELLOW, LedStateMachine
from tests.spy import SpyCtl
from ocd_wled.zones import ZoneRenderer

CFG = Config()


def _sm():
    ctl = SpyCtl(with_revert=True)     # calls: ("steady"|"flash", state, revert_s|None)
    return LedStateMachine(CFG, ctl), ctl


def _ev(type_, **data):
    return {"id": 1, "v": 1, "type": type_, "ts": 0, "data": data}


def _color(state):
    return state["seg"][0]["col"][0]


def test_full_visit_sequence_matches_the_phase_colours():
    """game start -> green; verdict flash; visit full -> yellow steady; pulled -> green.
    The mid-settle motion/impact cues are gone: they changed the board's illumination
    inside the measurement window. Realtime feedback is the verdict flash."""
    sm, ctl = _sm()
    sm.handle(_ev("game_start", mode="count_up"))
    sm.handle(_ev("motion_start", peak=500))
    sm.handle(_ev("impact", peak=500, settled_s=0.45))
    sm.handle(_ev("dart_landed", outcome="scored", run_id="r", throw_in_visit=1))
    sm.handle(_ev("visit_full", n=3))
    sm.handle(_ev("takeout", reason="settled_empty"))
    kinds = [(k, _color(s)) for k, s, _ in ctl.calls]
    # dart_landed refreshes zoned steady before the flash (reconnect-safe player zone)
    assert kinds == [("steady", GREEN),
                     ("steady", GREEN), ("flash", WHITE),
                     ("steady", YELLOW), ("steady", GREEN)]


def test_verdict_colors():
    sm, ctl = _sm()
    sm.handle(_ev("game_start"))
    for data, col in (({"outcome": "hit_target"}, WHITE),
                      ({"outcome": "scored"}, WHITE),            # X01-style: no target
                      ({"outcome": "scored", "hit": False}, RED),  # wrong target segment (batch)
                      ({"outcome": "scored", "target": 5}, RED),   # wrong target segment (direct)
                      ({"outcome": "scored", "on_track": True, "target": 32}, WHITE),  # checkout setup
                      ({"outcome": "scored", "hit": True, "target": 32}, WHITE),  # explicit target hit
                      ({"outcome": "hit_target", "hit": True, "target": 50}, WHITE),
                      ({"outcome": "hit_target", "hit": True}, WHITE),
                      ({"outcome": "miss"}, RED),
                      ({"outcome": "bounce"}, RED),
                      ({"outcome": "bust"}, RED)):
        ctl.calls.clear()
        sm.handle(_ev("dart_landed", run_id="r", throw_in_visit=1, **data))
        assert ctl.calls == [("steady", ZoneRenderer(CFG).status(GREEN), None),
                             ("flash", ZoneRenderer(CFG).status(col), 1.5)], data


def test_motion_and_impact_light_nothing():
    """Mid-settle cues stay off: they changed illumination inside the vision
    measurement window. motion/impact must emit NOTHING, in or out of a game."""
    sm, ctl = _sm()
    sm.handle(_ev("motion_start", peak=500))
    sm.handle(_ev("impact", peak=500))
    assert ctl.calls == []
    sm.handle(_ev("game_start"))
    ctl.calls.clear()
    sm.handle(_ev("motion_start", peak=500))
    sm.handle(_ev("impact", peak=500, settled_s=0.45))
    assert ctl.calls == []


def test_throw_confirming_landed_is_silent_correction_flashes():
    sm, ctl = _sm()
    sm.handle(_ev("game_start"))
    sm.handle(_ev("dart_landed", outcome="scored", run_id="r", throw_in_visit=1))
    ctl.calls.clear()
    sm.handle(_ev("throw", outcome="scored", run_id="r", throw_in_visit=1))
    assert ctl.calls == []                          # exact confirmation
    sm.handle(_ev("throw", outcome="bust", run_id="r", throw_in_visit=1))
    assert ctl.calls == [("steady", ZoneRenderer(CFG).status(GREEN), None),
                         ("flash", ZoneRenderer(CFG).status(RED), 1.5)]


def test_lifecycle_bust_event_is_silent():
    sm, ctl = _sm()
    sm.handle(_ev("game_start"))
    ctl.calls.clear()
    sm.handle(_ev("bust", **{"from": 381}))
    assert ctl.calls == []


def test_game_over_celebrates_then_goes_idle():
    sm, ctl = _sm()
    sm.handle(_ev("game_start"))
    ctl.calls.clear()
    sm.handle(_ev("game_over", winner="sam"))
    assert ctl.calls[0][0] == "flash" and ctl.calls[0][2] == CFG.celebrate_s
    assert ctl.calls[1] == ("steady", ZoneRenderer(CFG).idle(), None)
    # game over ended the game: motion cues are gated off again
    ctl.calls.clear()
    sm.handle(_ev("motion_start", peak=9))
    assert ctl.calls == []


def test_leg_complete_celebrates_then_ready_for_next_leg():
    sm, ctl = _sm()
    sm.handle(_ev("game_start"))
    ctl.calls.clear()
    sm.handle(_ev("leg_complete", winner="sam", leg=1))
    assert ctl.calls[0][0] == "flash"
    assert ctl.calls[1] == ("steady", ZoneRenderer(CFG).status(GREEN), None)


def test_stale_events_update_phase_but_never_flash():
    """Reconnect replay: steady color converges, no light show."""
    sm, ctl = _sm()
    sm.handle(_ev("game_start"), stale=True)
    sm.handle(_ev("dart_landed", outcome="scored", run_id="r", throw_in_visit=1),
              stale=True)
    sm.handle(_ev("visit_full", n=3), stale=True)
    assert [(k, _color(s)) for k, s, _ in ctl.calls] == \
        [("steady", GREEN), ("steady", YELLOW)]
    # ...and the stale dart_landed still feeds throw dedup:
    ctl.calls.clear()
    sm.handle(_ev("throw", outcome="scored", run_id="r", throw_in_visit=1))
    assert ctl.calls == []


def test_stale_celebration_is_steady_only():
    sm, ctl = _sm()
    sm.handle(_ev("game_over", winner="x"), stale=True)
    assert ctl.calls == [("steady", ZoneRenderer(CFG).idle(), None)]


def test_reset_goes_idle_and_clears_dedup():
    sm, ctl = _sm()
    sm.handle(_ev("game_start"))
    sm.handle(_ev("dart_landed", outcome="scored", run_id="r", throw_in_visit=1))
    sm.reset()
    assert ctl.calls[-1] == ("steady", ZoneRenderer(CFG).idle(), None)
    assert sm.landed == {} and sm._in_game is False


def test_unknown_types_ignored():
    sm, ctl = _sm()
    sm.handle(_ev("game_start"))
    ctl.calls.clear()
    for t in ("round_complete", "target_change", "halved", "something_from_v2"):
        sm.handle(_ev(t))
    assert ctl.calls == []


# -- online start: zoned before the first dart ----

def _zoned_sm():
    from ocd_wled.zones import Layout
    sm, ctl = _sm()
    sm.zr.set_layout(Layout(4, 0, 2))
    sm.zr.set_player([0, 0, 255])
    return sm, ctl


def test_an_online_start_on_the_waiting_board_is_zoned_yellow_at_once():
    """An online match used to start with no `game_start` at all: the strip stayed whole-ring
    idle orange until this board's first dart, then snapped to zones — under the board's
    freshly photographed empty picture."""
    sm, ctl = _zoned_sm()
    sm.handle(_ev("game_start", mode="bulloff", remote=True))
    assert sm._in_game is True
    state = ctl.calls[-1][1]
    assert len(state["seg"]) == 4, "zoned, not the whole strip"
    assert state["seg"][2]["col"][0] == [c // 2 for c in YELLOW]


def test_an_online_start_on_the_throwing_board_is_zoned_green_before_any_dart():
    sm, ctl = _zoned_sm()
    sm.handle(_ev("game_start", mode="bulloff"))
    sm.handle(_ev("turn", remote=False))
    state = ctl.calls[-1][1]
    assert len(state["seg"]) == 4 and state["seg"][2]["col"][0] == [c // 2 for c in GREEN]
    assert not [k for k, _s, _r in ctl.calls if k == "flash"], "no dart has landed"


def test_idle_after_zoned_play_says_on_and_full_brightness_for_the_one_segment():
    """The shim keeps a segment's `on` and `bri` until told otherwise. After zoned play
    segment 0 may be the 20 % player arc or a dark arc; idle must not inherit either."""
    zr = ZoneRenderer(CFG)
    seg = zr.idle()["seg"]
    assert len(seg) == 1 and seg[0]["on"] is True and seg[0]["bri"] == 255


def test_the_pull_that_wins_the_game_leaves_the_strip_idle():
    """The pull commits the winning dart, so the trainer publishes game_over and THEN
    takeout. An unguarded takeout would repaint the in-game look over idle and leave the
    strip that way until the next game."""
    sm, ctl = _sm()
    sm.handle(_ev("game_start", mode="match501"))
    sm.handle(_ev("visit_full", n=3))
    sm.handle(_ev("game_over", mode="match501"))
    idle = ctl.calls[-1]
    assert idle[0] == "steady" and idle[1] == sm.zr.idle()
    sm.handle(_ev("takeout", reason="takeout"))
    assert ctl.calls[-1] is idle, "a takeout after game over paints nothing"


def test_a_pull_after_a_leg_still_goes_green_for_the_next_leg():
    sm, ctl = _sm()
    sm.handle(_ev("game_start", mode="match501"))
    sm.handle(_ev("leg_complete", mode="match501"))
    sm.handle(_ev("takeout", reason="takeout"))
    kind, state, _ = ctl.calls[-1]
    assert kind == "steady" and _color(state) == GREEN


def test_takeout_preempts_verdict_flash_but_keeps_leg_celebration():
    """End-to-end with real LedController: a review-edited throw flashing at commit must not
    delay the next player's color past the trainer's suppress window, whereas a leg-win
    rainbow must keep running until its timer expires."""
    from ocd_wled.controller import LedController
    from tests.test_controller import FakeTimer
    from ocd_wled.zones import Layout

    FakeTimer.instances = []
    posts = []
    ctl = LedController("http://localhost", post_fn=posts.append, timer_factory=FakeTimer)
    sm = LedStateMachine(CFG, ctl, ZoneRenderer(CFG, Layout(2, 0, 1)))
    sm.handle(_ev("game_start", player="leftie", player_color="#8000ff"))
    sm.handle(_ev("dart_landed", outcome="miss", run_id="r-p1", throw_in_visit=1,
                  player="leftie", player_color="#8000ff"))
    # Review corrected miss -> scored: commit emits a genuine correction flash
    sm.handle(_ev("throw", outcome="scored", run_id="r-p1", throw_in_visit=1,
                  player="leftie", player_color="#8000ff"))
    verdict_timer = FakeTimer.instances[-1]
    posts.clear()

    # Takeout arrives 30 ms later with next player sam (orange): must apply immediately
    sm.handle(_ev("takeout", reason="takeout", player="sam", player_color="#ff5200"))
    assert verdict_timer.cancelled is True
    assert len(posts) == 1
    assert posts[-1]["seg"][0]["col"] == [[255, 82, 0]]   # orange immediately, not deferred

    # Leg win rainbow at commit + takeout 30 ms later: rainbow must NOT be cancelled
    sm.handle(_ev("leg_complete", mode="match501", winner="sam", leg=1))
    rainbow_timer = FakeTimer.instances[-1]
    posts.clear()
    sm.handle(_ev("takeout", reason="takeout", player="leftie", player_color="#8000ff"))
    assert rainbow_timer.cancelled is False
    assert posts == []
    rainbow_timer.fire()
    assert len(posts) == 1 and posts[-1]["seg"][0]["col"] == [[128, 0, 255]]


def test_a_place_that_is_taken_leaves_the_light_alone_while_the_others_play_on():
    """The next player may already be throwing: a changing light would change the cameras' picture."""
    sm, ctl = _sm()
    sm.handle(_ev("game_start", mode="party501"))
    ctl.calls.clear()
    sm.handle(_ev("place_decided", mode="party501", place=1, players=["ann"]))
    assert ctl.calls == []
    sm.handle(_ev("game_over", mode="party501", winner="ann"))
    assert ctl.calls[0][0] == "flash" and ctl.calls[0][2] == CFG.celebrate_s
