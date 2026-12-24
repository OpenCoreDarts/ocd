"""An opponent who is not in this board's roster must never get the color a local player
picked. A local player had already chosen orange, and the opponent sat in seat 0 whose default is orange."""
from trainer.colors import PALETTE, resolve, slot_defaults


class _Roster:
    def __init__(self, colors):
        self._c = {k.lower(): v for k, v in colors.items()}

    def color(self, name):
        return self._c.get((name or "").strip().lower())


def test_unpicked_players_keep_their_slot_default_when_nothing_collides():
    assert slot_defaults(_Roster({}), ["a", "b", "c"]) == list(PALETTE[:3])
    assert resolve(_Roster({}), "b", ["a", "b"]) == PALETTE[1]
    assert resolve(None, "solo", ["solo"]) == PALETTE[0]


def test_a_slot_default_steps_past_a_color_another_player_picked():
    r = _Roster({"ann": "#ff5200"})                       # orange = seat 0's default
    assert slot_defaults(r, ["cat", "ann"]) == ["#80ff00", "#ff5200"]
    assert resolve(r, "cat", ["cat", "ann"]) == "#80ff00"
    assert resolve(r, "ann", ["cat", "ann"]) == "#ff5200"
    # the other seating never collided and is unchanged
    assert slot_defaults(r, ["ann", "cat"]) == ["#ff5200", "#80ff00"]


def test_a_picked_color_is_compared_without_case_and_two_defaults_never_meet():
    r = _Roster({"b": "#80FF00"})
    assert slot_defaults(r, ["a", "b", "c"]) == ["#ff5200", "#80FF00", "#00ffff"]
    r = _Roster({"c": "#ff5200"})                         # seat 0 steps to lime, seat 1 to cyan
    assert slot_defaults(r, ["a", "b", "c"]) == ["#80ff00", "#00ffff", "#ff5200"]


def test_a_name_outside_the_game_gets_the_first_color_as_before():
    assert resolve(_Roster({}), "ghost", ["a", "b"]) == PALETTE[0]
    assert resolve(_Roster({}), "ghost", []) == PALETTE[0]


# ── the online match's colours, and one rule on board and tablet ────────────────
import json  # noqa: E402
from pathlib import Path  # noqa: E402

CASES = json.loads((Path(__file__).parent / "fixtures" / "game_colors_cases.json").read_text())


def test_the_shared_cases_hold_on_the_board():
    """The same table lib/game_colors.test.ts runs against gameColorsFrom: LEDs and cards agree."""
    assert list(CASES["palette"]) == list(PALETTE)
    for c in CASES["cases"]:
        assert slot_defaults(_Roster(c["picked"]), c["players"], c["remote"]) == c["want"], c["why"]


def test_resolve_takes_the_deduplicated_colour():
    r = _Roster({"ann": "#ff5200"})
    players, remote = ["ann", "cat"], ["#ff5200", "#ff5200"]
    assert resolve(r, "cat", players, remote) == "#80ff00"
    assert resolve(r, "ann", players, remote) == "#ff5200"
    two = _Roster({"a": "#ff5200", "b": "#ff5200"})
    assert resolve(two, "b", ["a", "b"]) == "#80ff00"          # was #ff5200 for both before 4.1
