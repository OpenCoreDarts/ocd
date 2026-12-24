"""`turn` — the event that says whose throw is NEXT.

Before it, the bridge could only learn the thrower from events describing a dart that
had already landed, and in batch review the trainer's live game does not advance until
commit — so every dart of a visit carried the FIRST thrower's colour. In a bull-off the
oche changes hands every single dart, so the player colour has to land before the throw.

`turn` carries `player_color` like every other event, so an OLD bridge already picks the
colour up and merely fails to repaint until the next status change. This module pins the
repaint.
"""
from ocd_wled.config import Config
from ocd_wled.state_machine import GREEN, LedStateMachine
from tests.spy import SpyCtl
from ocd_wled.zones import Layout, ZoneRenderer

CFG = Config()
LAYOUT = Layout(segments=2, player=0, status=1)
ORANGE = [255, 82, 0]   # "#ff5200" — 20% is seg bri, not pre-scaled RGB
LIME = [128, 255, 0]    # "#80ff00"


def _sm(layout=LAYOUT):
    ctl = SpyCtl()
    return LedStateMachine(CFG, ctl, ZoneRenderer(CFG, layout)), ctl


def _ev(type_, **data):
    return {"id": 1, "v": 1, "type": type_, "ts": 0, "data": data}


def _player_seg(state):
    return state["seg"][LAYOUT.player]["col"][0]


def test_turn_repaints_the_player_zone_before_the_next_dart():
    sm, ctl = _sm()
    sm.handle(_ev("game_start", player="ann", player_color="#ff5200"))
    assert _player_seg(ctl.calls[-1][1]) == ORANGE

    sm.handle(_ev("turn", player="bob", player_color="#80ff00"))
    kind, state = ctl.calls[-1]
    assert kind == "steady", "a turn is a phase change, not a verdict flash"
    assert _player_seg(state) == LIME, "bob is at the oche — the strip must say so"


def test_turn_outside_a_game_does_not_light_the_board():
    """Nothing is being thrown; a stray turn must not wake the strip up."""
    sm, ctl = _sm()
    sm.handle(_ev("turn", player="bob", player_color="#80ff00"))
    assert not [c for c in ctl.calls if c[0] == "steady"
                and _player_seg(c[1]) == LIME], ctl.calls


def test_a_replayed_turn_still_converges_the_colour():
    """Stale events set PHASE but never flash (contract §Reconnect) — a turn is phase."""
    sm, ctl = _sm()
    sm.handle(_ev("game_start", player="ann", player_color="#ff5200"))
    sm.handle(_ev("turn", player="bob", player_color="#80ff00"), stale=True)
    kind, state = ctl.calls[-1]
    assert kind == "steady" and _player_seg(state) == LIME


def test_turn_keeps_the_status_zone_on_ready_green():
    sm, ctl = _sm()
    sm.handle(_ev("game_start", player="ann", player_color="#ff5200"))
    sm.handle(_ev("turn", player="bob", player_color="#80ff00"))
    state = ctl.calls[-1][1]
    assert state["seg"][LAYOUT.status]["col"][0] == [c // 2 for c in GREEN]


YELLOW_DIM = [255 // 2, 210 // 2, 0]


def test_a_remote_turn_paints_wait_yellow_not_ready_green():
    """Online: `turn` with `remote: true` = the coming throw is on the OTHER board.
    This board waits, and waiting is yellow. The opponent's colour still rides the
    player zone."""
    sm, ctl = _sm()
    sm.handle(_ev("game_start", player="ann", player_color="#ff5200"))
    sm.handle(_ev("turn", player="bob", player_color="#80ff00", remote=True))
    kind, state = ctl.calls[-1]
    assert kind == "steady"
    assert state["seg"][LAYOUT.status]["col"][0] == YELLOW_DIM, state
    assert _player_seg(state) == LIME
    # the turn comes back to this board: ready green again
    sm.handle(_ev("turn", player="ann", player_color="#ff5200", remote=False))
    state = ctl.calls[-1][1]
    assert state["seg"][LAYOUT.status]["col"][0] == [c // 2 for c in GREEN]
