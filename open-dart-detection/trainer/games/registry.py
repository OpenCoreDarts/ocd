"""Game registry: mode string -> GameMode. Adding a game is one line here; make_game is
GAMES[mode].init(config) for every mode (only the legacy cricket_noscore alias is special)."""
from __future__ import annotations

from trainer.games.around_the_clock import AroundTheClock, AroundTheWorld
from trainer.games.base import Game, GameMode
from trainer.games.beat_score import BeatTheScore
from trainer.games.bermuda import Bermuda
from trainer.games.bobs_27 import Bobs27
from trainer.games.bulloff import BullOff
from trainer.games.checkout import Checkout
from trainer.games.finishing50 import Finishing50
from trainer.games.checkout_routes import CheckoutRoutes
from trainer.games.count_up import CountUp
from trainer.games.cricket import Cricket
from trainer.games.golf import Golf
from trainer.games.gotcha import Gotcha
from trainer.games.pin_sniper import PinSniper
from trainer.games.party501 import Party501
from trainer.games.group_builder import GroupBuilder
from trainer.games.high_score_3 import HighScore3
from trainer.games.jdc import JDC
from trainer.games.killer import Killer
from trainer.games.killer_claim import KillerClaim
from trainer.games.match501 import Match501Mode, match501_legs_to_win
from trainer.games.scram import Scram
from trainer.games.shanghai import Shanghai
from trainer.games.tictactoe import TicTacToe
from trainer.games.treble_test import TrebleTest, TrebleUntil
from trainer.games.x01 import X01

# Shared-state party modes — own cross-seat state; never wrap in MultiPlayer.
# Golf is deliberately NOT here: 2–4p Golf must go through MultiPlayer.
# PinSniper IS here: batched 1-dart rounds share one game object across seats.
SHARED_STATE_PARTY_MODES = frozenset({
    Gotcha.name, Killer.name, TicTacToe.name, PinSniper.name, BeatTheScore.name, Scram.name,
    Party501.name,
})
# Modes that write stats.db but never competitive highscores.json / central boards. Party 501 is
# not one of them: each player plays an x01 of their own, so a checkout counts where the same
# rules count in a normal 501.
NO_BOARD_MODES = (SHARED_STATE_PARTY_MODES | frozenset({Golf.name})) - frozenset({Party501.name})
# Modes with no 4-seat cap: Party 501 accepts any number of players (2+).
UNLIMITED_PLAYER_MODES = frozenset({Party501.name})
# Backward-compat alias: callers that mean "don't wrap MultiPlayer" use this.
PARTY_MODES = SHARED_STATE_PARTY_MODES

# Segment replay (score tokens) cannot see board millimetres. GroupBuilder and
# PinSniper score a position. bulloff_nearest and bulloff_closest are not modes:
# they are BullOff's config["mode"] (games/bulloff.py), and both compare
# millimetres (tie_mm, BullOff._closest). Only the official bull-off (zones)
# stays replayable. A missing config mode is the engine default, bulloff_official.
NON_REPLAYABLE_MODES = frozenset({GroupBuilder.name, PinSniper.name})


def is_replayable(mode: str, config: dict | None = None) -> bool:
    """False when a finished game of this mode cannot be replayed from score tokens alone."""
    if mode in NON_REPLAYABLE_MODES:
        return False
    if mode == BullOff.name:
        return (config or {}).get("mode", "bulloff_official") == "bulloff_official"
    return True


# Re-export for callers that import from registry (ABI choke point lives at make_game).
__all__ = ["GAMES", "make_game", "modes", "match501_legs_to_win",
           "SHARED_STATE_PARTY_MODES", "NO_BOARD_MODES", "PARTY_MODES", "honours_start_seat",
           "NON_REPLAYABLE_MODES", "is_replayable", "UNLIMITED_PLAYER_MODES"]

GAMES: dict[str, GameMode] = {
    CountUp.name: CountUp,
    AroundTheClock.name: AroundTheClock,
    Bobs27.name: Bobs27,
    Shanghai.name: Shanghai,
    X01.name: X01,
    HighScore3.name: HighScore3,
    TrebleTest.name: TrebleTest,
    TrebleUntil.name: TrebleUntil,                 # own board: darts, lower better (v18)
    GroupBuilder.name: GroupBuilder,
    JDC.name: JDC,
    Checkout.name: Checkout,
    Finishing50.name: Finishing50,               # checkout ladder; own board (v24)
    Match501Mode.name: Match501Mode,            # builds the legged MultiPlayer (ranked Elo)
    AroundTheWorld.name: AroundTheWorld,
    CheckoutRoutes.name: CheckoutRoutes,
    Bermuda.name: Bermuda,
    Cricket.name: Cricket,                       # variants via config.variant + tag variant:*
    BullOff.name: BullOff,                       # starter phase, never a pickable mode
    KillerClaim.name: KillerClaim,               # Killer weak-hand claim opening phase
    Gotcha.name: Gotcha,                         # party — Play shelf only
    Killer.name: Killer,
    TicTacToe.name: TicTacToe,
    Golf.name: Golf,                             # party — MultiPlayer for 2–4p; NO_BOARD only
    PinSniper.name: PinSniper,                   # party — shared-state batched mm showdown
    BeatTheScore.name: BeatTheScore,             # party — lives, beat the last visit
    Scram.name: Scram,                           # party — Blocker vs Scorer, 2p / 2v2
    Party501.name: Party501,                     # party — unlimited-player 501, optional skip
}


def make_game(mode: str, config: dict | None = None) -> Game:
    # Legacy alias (brief dual-mode ship) — folds into one mode + variant tag.
    if mode == "cricket_noscore":
        cfg = dict(config or {})
        cfg["variant"] = "noscore"
        return Cricket.init(cfg)
    if mode not in GAMES:
        raise KeyError("unknown game mode: %r (have %s)" % (mode, sorted(GAMES)))
    return GAMES[mode].init(config or {})


def honours_start_seat(mode: str) -> bool:
    """Can ONE unranked game of this mode start at a chosen seat (`leg_starter` in its config)?

    Who throws first is a setup choice. Cricket and every mode the pipeline wraps in
    MultiPlayer (x01, Golf, the drills) start where they are told. Not: the shared-state party
    modes (their own turn code, not adapted), match501 (its own legged starter rules), and the
    opening phases. The setup screen offers the choice for exactly these
    (setup_schema.ts OWN_TURN_ORDER is the UI's side of the same list)."""
    if mode == "cricket_noscore":                      # legacy alias of cricket
        return True
    g = GAMES.get(mode)
    return (g is not None and mode not in SHARED_STATE_PARTY_MODES and mode != "match501"
            and not getattr(g, "is_opening_phase", False))


def modes() -> list[str]:
    # Opening phases (bulloff, killer_claim, …) are never tiles on the mode picker / GET /games.
    return [m for m in GAMES if not getattr(GAMES[m], "is_opening_phase", False)]


def pickable_modes() -> list[str]:
    """The mode-picker catalog: exactly what GET /games returns, and exactly what the
    relayed board.games RPC returns. One list so the hosted picker cannot drift from the
    LAN one, and so the opening-phase belt-and-braces filter lives in a single place."""
    return [m for m in modes() if not getattr(GAMES[m], "is_opening_phase", False)]
