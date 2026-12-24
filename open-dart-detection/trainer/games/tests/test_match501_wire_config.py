"""Wire/journal config for match501.

``legs_to_win`` is the authoritative first-to-N key on the wire. The silent trap is:
passing wire JSON into a path that only reads ``legs`` defaults to 3, so a first-to-2
match becomes first-to-3. Golden fixture must fail under that bug.
"""
from trainer.games.multiplayer import MultiPlayer
from trainer.games.registry import make_game, match501_legs_to_win


def _mp(config):
    g = make_game("match501", config)
    assert isinstance(g, MultiPlayer)
    return g


def test_match501_legs_to_win_prefers_wire_key():
    assert match501_legs_to_win({"legs_to_win": 2}) == 2
    assert match501_legs_to_win({"legs": 5}) == 5
    assert match501_legs_to_win({"legs_to_win": 2, "legs": 5}) == 2  # wire wins
    assert match501_legs_to_win({}) == 3
    assert match501_legs_to_win(None) == 3


def test_make_game_first_to_2_via_legs_to_win_not_default_3():
    """Golden: wire first-to-2 must not silently become first-to-3."""
    g = _mp({
        "players": ["ann", "bob"],
        "legs_to_win": 2,
        "start": 501,
        "double_out": True,
    })
    assert g.legs_to_win == 2, (
        "first-to-2 wire config became first-to-%s — legs_to_win not read at make_game choke point"
        % g.legs_to_win)


def test_make_game_legacy_legs_key_still_works():
    g = _mp({"players": ["ann", "bob"], "legs": 4})
    assert g.legs_to_win == 4


def test_make_game_wire_key_beats_legacy_when_both_set():
    g = _mp({
        "players": ["ann", "bob"],
        "legs_to_win": 2,
        "legs": 3,
    })
    assert g.legs_to_win == 2


def test_the_registry_entry_and_make_game_build_the_same_game():
    """One construction path: GAMES["match501"].init used to build a two-player facade and drop
    `ranked`, while make_game special-cased the mode into a ranked MultiPlayer."""
    from trainer.games.registry import GAMES
    cfg = {"players": ["A", "B"], "legs_to_win": 2, "ranked": True, "leg_starter": 1}
    a, b = GAMES["match501"].init(dict(cfg)), make_game("match501", dict(cfg))
    assert isinstance(a, MultiPlayer) and isinstance(b, MultiPlayer)
    assert type(a) is type(b)
    assert a.ranked is True and b.ranked is True
    assert a.state() == b.state()
