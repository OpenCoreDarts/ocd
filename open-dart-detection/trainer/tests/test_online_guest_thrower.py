"""A local guest's online dart is stored under that guest, never the board owner's npub.

A multi-seat bind tells the score path whose dart this is (`commit_thrower_npub`). "" is a
guest: the row keeps `current_player` and omits `thrower_npub`. None (one seat, or a port
without the method) keeps today's `play_npub` lookup.
"""
import json

import pytest

from trainer import identity
from trainer.stats.store import StatsStore
from trainer.tests.test_guest_roster import _parent, board, guest  # noqa: F401 — board fixture

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")


class _LivePort:
    """Enough of a match port for /throw to finish. game_view reads public_status."""

    def live(self):
        return True

    def allows_scoring(self):
        return True

    def public_status(self):
        return {"bound": True}

    def on_throw(self, *_args, **_kwargs):
        return None

    def on_state_changed(self):
        return None


class _ThrowerPort(_LivePort):
    """A live match port whose only interesting answer is who threw."""

    def __init__(self, forced):
        self.forced = forced

    def commit_thrower_npub(self):
        return self.forced


class _PortWithoutThrower(_LivePort):
    """Live, and scoring, with no commit_thrower_npub — today's one-seat port."""


def _throw(c, point=None):
    body = {"confirmed_mm": point or {"x": 0.0, "y": 100.0}}
    thrown = c.post("/throw", json=body)
    assert thrown.status_code == 200, thrown.text
    return thrown


def _last_throw(out):
    store = StatsStore(str(out))
    game = store.games()[-1]
    rows = store.throws(game["run_id"])
    assert rows, "the commit wrote no throws row"
    return game, rows[-1]


def test_a_local_guests_dart_is_not_the_owners(board):
    """Guest seat: current player Max, forced "". The row is Max's and has no npub.

    Max is also the board owner, so play_npub("Max") is the owner's key. Filing the dart
    through that lookup would store the owner's npub under the guest's name.
    """
    c, out, _sub = board
    made = c.post("/identity/new", json={"player": "Max"})
    assert made.status_code == 200, made.text
    owner = made.json()["npub"]
    started = c.post("/game/new", json={
        "mode": "match501", "player": "Max",
        "config": {"players": ["Max", "Bob"], "legs": 1, "starter_mode": "off"},
    })
    assert started.status_code == 200, started.text
    ctx = c.app.state.ctx
    assert ctx.st.game.current_player == "Max"
    assert ctx.play_npub("Max") == owner
    ctx.match_port = _ThrowerPort("")
    _throw(c)
    game, row = _last_throw(out)
    assert game["player"] == "Max"
    assert row["context"].get("thrower") == "Max"
    assert "thrower_npub" not in row["context"]
    assert owner not in json.dumps(row)


def test_a_port_that_returns_none_still_stores_play_npub(board):
    """One seat: commit_thrower_npub is None, so the dart keeps the roster npub."""
    c, out, _sub = board
    guest(c)
    started = c.post("/game/new", json={"mode": "count_up", "player": "Jöhn", "config": {}})
    assert started.status_code == 200, started.text
    ctx = c.app.state.ctx
    expected = ctx.play_npub("Jöhn")
    assert expected == _parent().npub
    ctx.match_port = _ThrowerPort(None)
    _throw(c)
    _game, row = _last_throw(out)
    assert row["context"]["thrower_npub"] == expected


def test_a_port_without_the_method_still_stores_play_npub(board):
    """An older port has no commit_thrower_npub. The dart is filed as it is today."""
    c, out, _sub = board
    guest(c)
    started = c.post("/game/new", json={"mode": "count_up", "player": "Jöhn", "config": {}})
    assert started.status_code == 200, started.text
    ctx = c.app.state.ctx
    expected = ctx.play_npub("Jöhn")
    ctx.match_port = _PortWithoutThrower()
    _throw(c)
    _game, row = _last_throw(out)
    assert row["context"]["thrower_npub"] == expected


def test_a_host_seat_on_the_same_board_stores_that_seats_npub(board):
    """The host's dart takes commit_thrower_npub, not a name lookup of the same spelling."""
    c, out, _sub = board
    guest(c)
    started = c.post("/game/new", json={"mode": "count_up", "player": "Jöhn", "config": {}})
    assert started.status_code == 200, started.text
    ctx = c.app.state.ctx
    looked_up = ctx.play_npub("Jöhn")
    host = "npub1annhost"
    assert host != looked_up
    ctx.match_port = _ThrowerPort(host)
    _throw(c)
    _game, row = _last_throw(out)
    assert row["context"]["thrower_npub"] == host
    assert looked_up not in json.dumps(row["context"])
