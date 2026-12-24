"""Two-zone rendering: player zone steady, status zone live, rainbow zoned with the
player arc capped, graceful whole-strip degrade of the status payloads without layout
or player color."""
from ocd_wled.config import Config
from ocd_wled.state_machine import GREEN, WHITE, LedStateMachine
from tests.spy import SpyCtl
from ocd_wled.zones import Layout, ZoneRenderer, PLAYER_SEG_BRI

CFG = Config()
LAYOUT = Layout(segments=2, player=0, status=1)
ORANGE = [255, 82, 0]      # "#ff5200" (identity / stored)
LIME = [128, 255, 0]       # "#80ff00"
PLAYER_ORANGE = ORANGE     # true hex; 20% is WLED seg bri, not pre-scaled RGB
PLAYER_LIME = LIME
DIM_GREEN = [0, 127, 0]    # steady status zone at half value
# Verdict flashes are full-bright on the status zone: half was invisible next to the player arc.


def _sm(layout=LAYOUT):
    ctl = SpyCtl()
    return LedStateMachine(CFG, ctl, ZoneRenderer(CFG, layout)), ctl


def _ev(type_, **data):
    return {"id": 1, "v": 1, "type": type_, "ts": 0, "data": data}


def test_steady_is_two_zones_player_plus_status():
    sm, ctl = _sm()
    sm.handle(_ev("game_start", player="ann", player_color="#ff5200"))
    kind, state = ctl.calls[-1]
    assert kind == "steady"
    assert state["seg"] == [{"fx": 0, "col": [PLAYER_ORANGE], "bri": PLAYER_SEG_BRI},
                            {"fx": 0, "col": [DIM_GREEN]}]


def test_verdict_flash_repaints_status_zone_only():
    sm, ctl = _sm()
    sm.handle(_ev("game_start", player="ann", player_color="#ff5200"))
    sm.handle(_ev("dart_landed", outcome="scored", run_id="r", throw_in_visit=1,
                  player="ann", player_color="#ff5200"))
    # steady refresh then flash (player zone must survive the flash revert)
    assert ctl.calls[-2][0] == "steady"
    kind, state = ctl.calls[-1]
    assert kind == "flash"
    assert state["seg"][0]["col"] == [PLAYER_ORANGE]   # player zone: no blink
    assert state["seg"][0]["bri"] == PLAYER_SEG_BRI
    assert state["seg"][1]["col"] == [WHITE]           # good hit = full white flash on status


def test_dart_landed_without_game_start_still_keeps_player_zone():
    """Bridge reconnect mid-session: no game_start, first event is dart_landed.
    Player colour must land in STEADY (not only the 1.5s flash)."""
    sm, ctl = _sm()
    sm.handle(_ev("dart_landed", outcome="scored", run_id="r", throw_in_visit=1,
                  player="ann", player_color="#ff5200"))
    kinds = [k for k, _ in ctl.calls]
    assert kinds == ["steady", "flash"]
    steady = ctl.calls[0][1]
    assert steady["seg"][0]["col"] == [PLAYER_ORANGE]
    assert steady["seg"][1]["col"] == [DIM_GREEN]


def test_visit_full_flips_player_zone_to_next_thrower():
    """match501 early flip: visit_full carries the NEXT thrower."""
    sm, ctl = _sm()
    sm.handle(_ev("game_start", player="ann", player_color="#ff5200"))
    sm.handle(_ev("visit_full", n=3, player="bob", player_color="#80ff00"))
    _, state = ctl.calls[-1]
    assert state["seg"][0]["col"] == [PLAYER_LIME]


def test_takeout_flips_player_zone_in_casual_multiplayer():
    """Casual modes rotate at the takeout/new-visit — its identity is the next thrower."""
    sm, ctl = _sm()
    sm.handle(_ev("game_start", player="ann", player_color="#ff5200"))
    sm.handle(_ev("takeout", reason="settled_empty", player="bob", player_color="#80ff00"))
    _, state = ctl.calls[-1]
    assert state["seg"][0]["col"] == [PLAYER_LIME]
    assert state["seg"][1]["col"] == [DIM_GREEN]       # ready for the next thrower


def test_rainbow_caps_player_segment_at_20_percent():
    sm, ctl = _sm()
    sm.handle(_ev("game_start", player="ann", player_color="#ff5200"))
    sm.handle(_ev("game_over", winner="ann", player="ann", player_color="#ff5200"))
    flash_state = [s for k, s in ctl.calls if k == "flash"][-1]
    assert flash_state["seg"][0] == {"fx": 9, "col": [[255, 0, 0]], "bri": PLAYER_SEG_BRI}
    assert flash_state["seg"][1] == {"fx": 9, "col": [[255, 0, 0]]}
    steady_state = [s for k, s in ctl.calls if k == "steady"][-1]
    assert steady_state["seg"] == [{"on": True, "bri": 255, "fx": 0, "col": [list(CFG.idle_color)]}]


def test_no_player_color_degrades_to_whole_strip():
    """Old trainer (pre-0.9.9): events carry no player_color -> behave exactly as today."""
    sm, ctl = _sm()
    sm.handle(_ev("game_start"))
    _, state = ctl.calls[-1]
    assert state["seg"] == [{"on": True, "bri": 255, "fx": 0, "col": [GREEN]}]


def test_rainbow_stays_zoned_without_player_color():
    """ZoneRenderer's contract: with no thrower colour status() is whole-strip, but the
    win rainbow keeps its zones whenever a layout exists - it shows nothing
    thrower-specific, and the capped player arc keeps a whole-strip full-bright
    rainbow from snapping back and looking like a start-of-leg bounce."""
    zr = ZoneRenderer(CFG, LAYOUT)
    assert zr.player_rgb is None
    assert zr.status(GREEN)["seg"] == [{"on": True, "bri": 255, "fx": 0, "col": [GREEN]}]          # whole strip
    assert zr.rainbow()["seg"] == [{"fx": 9, "col": [[255, 0, 0]], "bri": PLAYER_SEG_BRI},
                                   {"fx": 9, "col": [[255, 0, 0]]}]
    assert ZoneRenderer(CFG, None).rainbow()["seg"] == [{"on": True, "bri": 255, "fx": 9, "col": [[255, 0, 0]]}]


def test_reset_forgets_player_color():
    sm, ctl = _sm()
    sm.handle(_ev("game_start", player="ann", player_color="#ff5200"))
    sm.reset()
    sm.handle(_ev("game_start"))                       # reconnect, color not yet re-seen
    _, state = ctl.calls[-1]
    assert state["seg"] == [{"on": True, "bri": 255, "fx": 0, "col": [GREEN]}]


def test_extra_segments_are_off():
    sm, ctl = _sm(Layout(segments=3, player=0, status=2))
    sm.handle(_ev("game_start", player="ann", player_color="#ff5200"))
    _, state = ctl.calls[-1]
    assert state["seg"] == [{"fx": 0, "col": [PLAYER_ORANGE], "bri": PLAYER_SEG_BRI},
                            {"on": False}, {"fx": 0, "col": [DIM_GREEN]}]
