"""THE thrower indicator holds until the PULL — enforced over the whole registry.

`cur` rotates on the third dart, because that is when the turn logically passes. But the
darts are still standing in the board at that moment: nobody has pulled anything, and the
player is still looking at their own visit. Flipping the highlight there reads as the board
losing track of whose turn it is.

MultiPlayer learned this and grew `display_current` / `_last_thrower`.
Cricket is deliberately NOT wrapped in MultiPlayer (it owns shared marks across players),
so it never inherited the fix — and the identical report came back: "cricket
has the same problem that constantly plagues us: the player-indicator switches before
pulling the darts, right after scoring dart 3."

"Constantly plagues us" is the reason this file is a registry sweep and not a cricket test.
A mode either plugs into the convention or
fails here by name — nobody re-discovers it per game mode again.

The convention, for any game that can seat more than one player:
  * `display_current` / `display_current_player` say who to SHOW at the oche
  * they hold on the thrower through a full-but-unpulled visit
  * `new_visit()` — the PULL, and ONLY the pull — releases them
  * `commit_visit_end()` (the ✓ Confirm button, darts still in the board) must NOT
"""
from typing import Any

import pytest

from trainer.games.base import Throw
from trainer.games.registry import GAMES, make_game
from trainer.games.multiplayer import MultiPlayer

PLAYERS = ["ann", "bob"]

# A dart that scores something in every mode without ending anything. S1 is deliberately
# boring: no checkout, no close, no Shanghai, no bust.
DART = Throw("S1", 1, "single", 0.0, 100.0)

# Modes that are single-player by construction — no indicator to get wrong.
_SOLO_ONLY = {"bulloff"}      # 2 players, but ONE dart each: it has no 3-dart visit


# Killer and its weak-hand claim need three or four players (Play v2, 0.11.78); every other mode
# is seated with two.
_SEATS = {"killer": PLAYERS + ["cat"], "killer_claim": PLAYERS + ["cat"]}


def _multi(mode):
    """Build `mode` seating its players the way pipeline._build_game does."""
    players = _SEATS.get(mode, PLAYERS)
    cfg = {"players": list(players), "legs": 2, "start": 501}
    if mode == "match501":
        return make_game(mode, cfg)
    if mode in ("cricket", "cricket_noscore"):
        return make_game(mode, cfg)
    return MultiPlayer.init_from(mode, list(players), cfg)


def _shown(g):
    """Who the UI is told to highlight."""
    st = g.state()
    if "display_current_player" in st:
        return st["display_current_player"]
    return st.get("current_player")


MODES = sorted(m for m in GAMES if m not in _SOLO_ONLY)


@pytest.mark.parametrize("mode", MODES)
def test_the_indicator_holds_on_the_thrower_through_a_full_unpulled_visit(mode):
    g = _multi(mode)
    thrower = _shown(g)
    assert thrower in _SEATS.get(mode, PLAYERS), "%s: nobody at the oche to begin with" % mode
    for i in range(3):
        if g.is_over:
            pytest.skip("%s ended inside the first visit" % mode)
        g.apply_throw(DART)
    if g.is_over:
        pytest.skip("%s ended inside the first visit" % mode)
    assert _shown(g) == thrower, (
        "%s flipped the indicator on dart 3 — the darts are still in the board" % mode)


@pytest.mark.parametrize("mode", MODES)
def test_the_pull_releases_the_indicator(mode):
    g = _multi(mode)
    thrower = _shown(g)
    for _ in range(3):
        if g.is_over:
            pytest.skip("%s ended inside the first visit" % mode)
        g.apply_throw(DART)
    if g.is_over:
        pytest.skip("%s ended inside the first visit" % mode)
    g.new_visit()
    assert _shown(g) != thrower, (
        "%s never passed the indicator on the pull — it would stick forever" % mode)


@pytest.mark.parametrize("mode", MODES)
def test_confirm_is_not_a_pull(mode):
    """commit_visit_end fires at the ✓ Confirm button with the darts still standing.
    Clearing the hold there is the same bug wearing a different hat."""
    g = _multi(mode)
    if not hasattr(g, "commit_visit_end"):
        pytest.skip("%s has no commit_visit_end" % mode)
    thrower = _shown(g)
    for _ in range(3):
        if g.is_over:
            pytest.skip("%s ended inside the first visit" % mode)
        g.apply_throw(DART)
    if g.is_over:
        pytest.skip("%s ended inside the first visit" % mode)
    g.commit_visit_end()
    assert _shown(g) == thrower, (
        "%s released the indicator at Confirm — nothing has been pulled yet" % mode)


def test_cricket_specifically_since_it_is_not_wrapped_in_multiplayer(tmp_path):
    """The report, verbatim: three darts scored, nothing pulled."""
    g: Any = make_game("cricket", {"players": list(PLAYERS)})
    for _ in range(3):
        g.apply_throw(Throw("S20", 20, "single", 0.0, 100.0))
    s = g.state()
    assert s["current"] == 1, "the TURN has passed (logic is right)"
    assert s["display_current"] == 0, "but ann's darts are still in the board"
    assert s["display_current_player"] == "ann"
    g.new_visit()
    assert g.state()["display_current_player"] == "bob"
