"""LED state machine:

    orange  no active game (config idle_color)
    dark    no active game for some minutes (idle_off.py), until `board_wake` or a game
    green   ready to throw (game started / darts pulled / next leg)
    yellow  visit full, waiting for pull (`visit_full`); online, the opponent's throw
            (`turn` with `remote: true`)
    flash   verdict: white = on the board, red = miss/bounce/bust
    rainbow leg/game won

Player-facing twin (status bar + edge glow): trainer/ui/src/matchview/phase.ts.
Same colour language, different input (envelope phase vs /events). Do not
generate both from one JSON.

The mid-settle motion/impact cues (white/yellow) were removed: they changed the
board's illumination inside the vision pipeline's measurement windows — takeouts
read a constant pixel count against the anchor with them on, and read 0 with a
static strip. Do not bring them back without the trainer-side re-anchoring on
LED transitions.

Verdict flashes key strictly on outcome and event type, NEVER score strings.
Throw dedup: silence only when a throw confirms the exact prior dart_landed
outcome; any correction flashes. Stale (replayed) events update PHASE but never
flash — no light show after a reconnect.

Two-zone rendering: when a layout + player_color are known, status colors ride
the status zone and the player zone holds the thrower's color. Without either,
status payloads stay whole-strip (byte-identical to pre-zones); the win rainbow
stays zoned whenever a layout exists (ZoneRenderer.rainbow)."""
from typing import Any, Optional

from ocd_wled.config import Config
from ocd_wled.controller import LedSink
from ocd_wled.idle_off import IdleOff
from ocd_wled.zones import OFF, Layout, ZoneRenderer, hex_to_rgb

GREEN = [0, 255, 0]
RED = [255, 0, 0]
YELLOW = [255, 210, 0]
# Verdict flash for a GOOD hit — must NOT be green: ready-state is already green, so a
# green flash is invisible. White is only used AFTER settle (dart_landed / throw), never
# mid-measurement, so it does not re-poison the empty-anchor the way the old motion/impact
# white cue did.
WHITE = [255, 255, 255]

_MAX_LANDED = 8                 # (run_id, throw_in_visit) -> outcome, bounded

_BAD = ("miss", "bounce", "bust")


def _verdict_color(d: dict) -> list[int]:
    """Flash color for a settled dart. Red = miss/bounce/bust/wrong segment; white = good
    hit (NOT green — ready-phase is already green, so green-on-green reads as dead strip).

    Red cases:
    - outcome miss/bounce/bust
    - the game's own per-dart verdict says the dart was not a hit (hit=False)
    - on the board but a discrete target existed and the game sent no hit
      (scored + target set). Games that send no hit keep this rule.

    on_track=True is a checkout dart that kept a finish open (or finished);
    it is white even when target is a remaining NUMBER. An explicit hit=True
    is a good dart in games where hit means the target was hit. X01-style
    scored (no target anywhere) is a good hit → white."""
    if d.get("outcome") in _BAD:
        return RED
    if d.get("hit") is False:
        return RED
    if d.get("on_track") is True:
        return WHITE
    if d.get("hit") is True:
        return WHITE
    if d.get("outcome") == "scored" and d.get("target") is not None:
        return RED
    return WHITE


def remember_landed(landed_outcomes: dict, ev: dict) -> None:
    """Track what dart_landed flashed, so a throw that merely CONFIRMS it stays
    silent (batch commit replays 3 throws at once) while a throw that CORRECTS it
    (bust, review correction) flashes. Bounded — this is dedup state, not history."""
    if ev.get("type") != "dart_landed":
        return
    d = ev.get("data", {})
    landed_outcomes[(d.get("run_id"), d.get("throw_in_visit"))] = d.get("outcome")
    while len(landed_outcomes) > _MAX_LANDED:
        landed_outcomes.pop(next(iter(landed_outcomes)))


class LedStateMachine:
    """Consumes bus envelopes, drives a LedController (set_steady/flash)."""

    def __init__(self, cfg: Config, ctl: LedSink, zr: Optional[ZoneRenderer] = None,
                 idle_off: Optional[IdleOff] = None):
        self.cfg, self.ctl = cfg, ctl
        self.zr = zr or ZoneRenderer(cfg)
        self.landed: dict[tuple, Any] = {}
        self.idle_off = idle_off
        self._in_game = False
        # Known to be without a game, from an event or from the board's own answer. Not the
        # opposite of _in_game: right after a start neither is known.
        self._resting = False

    def _play(self) -> None:
        self._in_game, self._resting = True, False
        if self.idle_off is not None:
            self.idle_off.cancel()

    def _rest(self) -> None:
        self._in_game, self._resting = False, True
        if self.idle_off is not None:
            self.idle_off.arm()

    # --- the connection to the board ---
    def on_connect(self, playing: Optional[bool]) -> None:
        """What the board says about itself; None = it cannot tell. Paints nothing: a board that
        an update restarts at night must not light the room."""
        if playing:
            self._play()
        elif playing is False:
            self._rest()

    def on_disconnect(self) -> None:
        """The board may be off, and another program may be using the strip by now."""
        self._resting = False
        if self.idle_off is not None:
            self.idle_off.cancel()

    def stop(self) -> None:
        """This program ends with the board software. Between games the strip goes dark with it.
        An open game keeps its light: it may go on after a restart, and a changed light would be a
        changed picture of the board."""
        resting = self._resting
        self.on_disconnect()
        if resting:
            self.ctl.set_steady(OFF)

    def set_layout(self, layout: Optional[Layout]) -> None:
        """The strip's zone layout (refreshed on every reconnect)."""
        self.zr.set_layout(layout)

    def reset(self) -> None:
        """bus_reset: drop assumptions, resync from live (contract §Reconnect)."""
        self.landed.clear()
        self.zr.set_player(None)
        self.ctl.set_steady(self.zr.idle())
        self._rest()

    def handle(self, ev: dict, stale: bool = False) -> None:
        d = ev.get("data", {})
        remember_landed(self.landed, ev)

        pc = hex_to_rgb(d.get("player_color"))
        if pc is not None:
            self.zr.set_player(pc)

        t = ev.get("type")
        on = self._PHASES.get(t)
        if on is None and not stale:
            on = self._MOMENTS.get(t)
        if on is not None:
            on(self, d, stale)
        # bust/round_complete/target_change/halved/unknown v2 types: silent

    # --- phase changes: applied even for stale/replayed events, so a
    # reconnecting bridge converges to the right steady color. ---
    def _on_game_start(self, d: dict, stale: bool) -> None:
        # `remote` (online): the opening throw is on the OTHER board, so this one waits —
        # yellow at once, never a green moment first. Absent for local games.
        self._play()
        self.ctl.set_steady(self.zr.status(YELLOW if d.get("remote") else GREEN))

    def _on_turn(self, d: dict, stale: bool) -> None:
        # The oche changed hands. set_player() above already took the colour; this is
        # the repaint — without it the strip only catches up at the next status change,
        # i.e. one dart late. Ready-to-throw green, because that is what a turn IS —
        # unless the throw is the OTHER board's (online, `remote`): then this board waits,
        # and waiting is yellow, like a full visit waiting for its pull.
        # Guarded on _in_game so a replayed turn cannot wake an idle board.
        if self._in_game:
            self.ctl.set_steady(self.zr.status(YELLOW if d.get("remote") else GREEN))

    def _on_takeout(self, d: dict, stale: bool) -> None:
        # Guarded on _in_game like a turn. The pull that commits the WINNING dart publishes
        # game_over first and `takeout` after it (pipeline/takeout.py publishes last, once the
        # new visit has begun), so an unguarded takeout repainted the in-game zones over the
        # idle look: half the ring at half green, the player arc at 20 %, until the next game.
        # A leg that ends mid-match keeps _in_game, so the next leg still goes green here.
        # `preempt=True` cuts any leftover verdict flash from the just-pulled visit so the
        # next player's color lands inside the trainer's post-pull suppress window instead
        # of reverting into a phantom dart 1 (celebration rainbows keep `hold=True`).
        if self._in_game:
            self.ctl.set_steady(self.zr.status(GREEN), preempt=True)

    def _on_visit_full(self, d: dict, stale: bool) -> None:
        self.ctl.set_steady(self.zr.status(YELLOW))

    def _on_leg_complete(self, d: dict, stale: bool) -> None:
        if not stale:
            self.ctl.flash(self.zr.rainbow(), self.cfg.celebrate_s, hold=True)
        self.ctl.set_steady(self.zr.status(GREEN))          # next leg: ready

    def _on_game_over(self, d: dict, stale: bool) -> None:
        if not stale:
            self.ctl.flash(self.zr.rainbow(), self.cfg.celebrate_s, hold=True)
        self.ctl.set_steady(self.zr.idle())
        self._rest()

    def _on_game_abandon(self, d: dict, stale: bool) -> None:
        self.ctl.set_steady(self.zr.idle())
        self._rest()

    # --- moments: never replayed after the fact (handle() skips them when stale) ---
    def _on_board_wake(self, d: dict, stale: bool) -> None:
        # The board is about to photograph itself. A dark strip has to be lit before that
        # picture: the new game compares it with the empty board of the last one.
        if self._resting:
            self.ctl.set_steady(self.zr.idle())
            self._rest()

    def _on_dart_landed(self, d: dict, stale: bool) -> None:
        # Full-bright status flash (dim=False): half-value was invisible next to the
        # player zone.
        #
        # Also refresh zoned STEADY before the flash. After a bridge reconnect mid-session
        # (PartOf=ocd-core), live-tail misses game_start → player_rgb/steady never
        # painted the player zone, so the colour only appeared for the 1.5s flash and
        # vanished on revert.
        self._play()
        self.ctl.set_steady(self.zr.status(GREEN))
        self.ctl.flash(self.zr.status(_verdict_color(d), dim=False), self.cfg.flash_s)

    def _on_throw(self, d: dict, stale: bool) -> None:
        key = (d.get("run_id"), d.get("throw_in_visit"))
        if self.landed.get(key) == d.get("outcome"):
            return                                  # exact confirmation: silent
        self._play()
        self.ctl.set_steady(self.zr.status(GREEN))
        self.ctl.flash(self.zr.status(_verdict_color(d), dim=False), self.cfg.flash_s)

    _PHASES = {"game_start": _on_game_start, "turn": _on_turn, "takeout": _on_takeout,
               "visit_full": _on_visit_full, "leg_complete": _on_leg_complete,
               "game_over": _on_game_over, "game_abandon": _on_game_abandon}
    _MOMENTS = {"dart_landed": _on_dart_landed, "throw": _on_throw, "board_wake": _on_board_wake}
