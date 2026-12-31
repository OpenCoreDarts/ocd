"""resolve(): roster pick wins; else a deterministic slot default from the shared palette
(its first 6 are the shared player presets). Never None."""
from trainer.colors import PALETTE, resolve
from trainer.roster import Roster


def test_palette_matches_the_shim_presets():
    assert PALETTE[:6] == ("#ff5200", "#80ff00", "#00ffff", "#ff0000", "#8000ff", "#ffffff")


def test_ten_players_have_ten_colours():
    players = ["p%d" % i for i in range(10)]
    assert len({resolve(None, p, players) for p in players}) == 10


def test_picked_color_wins(tmp_path):
    r = Roster(str(tmp_path))
    r.set_color("ann", "#123abc")
    assert resolve(r, "Ann", ["Ann", "Bob"]) == "#123abc"     # normalized lookup


def test_slot_default_by_position(tmp_path):
    r = Roster(str(tmp_path))
    assert resolve(r, "Ann", ["Ann", "Bob"]) == PALETTE[0]
    assert resolve(r, "Bob", ["Ann", "Bob"]) == PALETTE[1]


def test_the_eleventh_player_shares_the_first_colour():
    players = ["p%d" % i for i in range(11)]
    assert resolve(None, "p10", players) == PALETTE[0]


def test_degenerate_inputs_never_none():
    assert resolve(None, "Zed", ["Ann"]) == PALETTE[0]        # not in the list -> slot 0
    assert resolve(None, None, None) == PALETTE[0]
