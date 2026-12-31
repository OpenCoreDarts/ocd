"""✓ Confirm ends a short visit in some games and leaves it open in others. The page asks before it
does (lib/short_visit.ts), from a list of its own: the list is held against the games here."""
import re
from pathlib import Path

import pytest

from trainer.games import registry
from trainer.games.base import Throw

UI = Path(__file__).resolve().parents[1] / "ui/src/lib/short_visit.ts"
ASKS = set(re.findall(r"'(\w+)'", UI.read_text().split("ENDS_AT_CONFIRM = [")[1].split("]")[0]))
ONE_DART = Throw("S1", 1, "single", 0.0, 0.0)


def _game(mode, players):
    try:
        return registry.make_game(mode, {"players": players})
    except (TypeError, ValueError):
        return None


@pytest.mark.parametrize("mode", registry.modes())
def test_the_page_asks_in_exactly_the_games_that_end_a_short_visit_at_confirm(mode):
    seats = next((p for n in (2, 3, 4) if hasattr(g := _game(mode, p := ["ann", "bob", "cat", "dan"][:n]), "apply_throw")
                  and len(g.state().get("players") or []) == n), None)
    if seats is None:
        assert mode not in ASKS
        return
    g = _game(mode, seats)
    g.apply_throw(ONE_DART)
    st = g.state()
    before = st["current"]                  # after the dart: Closest to the Pin has one a visit
    if hasattr(g, "commit_visit_end"):
        g.commit_visit_end()
    ends = g.state()["current"] != before and not st.get("opening_phase")
    assert ends == (st["game"] in ASKS or isinstance(st.get("legs_to_win"), int)), st["game"]


def test_killer_moves_the_turn_on_itself_when_somebody_takes_their_own_last_life():
    g = registry.make_game("killer", {"players": ["ann", "bob", "cat"], "lives": 1, "numbers": [20, 1, 5]})
    d20 = Throw("D20", 20, "double", 0.0, 0.0)
    g.apply_throw(d20)
    assert g.state()["current"] == 0
    g.apply_throw(d20)
    assert g.state()["current"] == 1        # the page sees this in the preview and asks nothing
