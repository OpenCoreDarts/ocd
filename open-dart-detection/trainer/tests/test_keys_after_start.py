"""A Player ID is made only once a game start succeeds.

A typed name's key used to be made at the top of /game/new, before the route's 400 checks: a refused start
left a key, its words, a binding and a roster row behind for a game that never happened. Now the key is
made by the start itself (Pipeline.start_game, after the board is ready and before the game's row records
who played), and ranked counts a name that will get an ID there as signed in, as it did before. The same
for a tournament match: a refused start mints nobody; a started one mints both entrants.
"""
import json
import os

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.server import create_app
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

RIG = "seat-n1"
WORDS = ("abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon "
         "abandon about")


@pytest.fixture
def board(tmp_path):
    sub = _ClaimSub()
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=sub,
                              telemetry_start=False, rig_id=RIG))
    return c, tmp_path, sub


def _elog(c):
    try:
        return [json.loads(x) for x in open(c.app.state.ctx.elog_path).read().splitlines()]
    except OSError:
        return []


def _nothing_left_for(c, out, *names):
    ctx = c.app.state.ctx
    roster = {p["name"].lower() for p in c.get("/roster").json()["players"]}
    for n in names:
        assert identity.load(str(out), n) is None, n
        assert not os.path.exists(identity.words_path(str(out), n)), n
        assert ctx.bindings.npub_of(n) is None, n
        assert n.lower() not in roster, n
    assert not [e for e in _elog(c) if e["type"] == "identity_minted"]


REFUSED = [
    # x01: a start that is not 170/301/501/701
    {"mode": "x01", "player": "Cora", "config": {"players": ["Cora", "Eve"], "start": 123}},
    # stats_off that does not match the players
    {"mode": "x01", "player": "Cora", "config": {"players": ["Cora", "Eve"], "stats_off": [True]}},
    # teams in a ranked match
    {"mode": "match501", "player": "Cora", "config": {"players": ["Cora", "Eve", "Finn", "Gail"],
                                                       "teams": [["Cora", "Eve"], ["Finn", "Gail"]],
                                                       "ranked": True}},
    # Pressure outside its three drills
    {"mode": "count_up", "player": "Cora", "config": {"players": ["Cora"], "pressure": True}},
    # a ranked match with Stats off
    {"mode": "match501", "player": "Cora", "config": {"players": ["Cora", "Eve"], "ranked": True,
                                                       "stats_off": [True, False]}},
    # a game the board cannot build
    {"mode": "no_such_game", "player": "Cora", "config": {"players": ["Cora", "Eve"]}},
]


@pytest.mark.parametrize("body", REFUSED, ids=["x01_start", "stats_off", "ranked_teams", "pressure",
                                               "ranked_stats_off", "unknown_mode"])
def test_a_refused_start_leaves_no_keys_and_no_roster_rows(board, body):
    c, out, sub = board
    r = c.post("/game/new", json=body)
    assert r.status_code == 400, r.text
    _nothing_left_for(c, out, *[p for p in body["config"]["players"]])
    assert sub.claims == []


def test_a_started_game_still_makes_the_typed_names_ids(board):
    c, out, sub = board
    r = c.post("/game/new", json={"mode": "x01", "player": "Cora", "config": {"players": ["Cora", "Eve"],
                                                                              "start": 301}})
    assert r.status_code == 200, r.text
    assert identity.load(str(out), "Cora") is not None and identity.load(str(out), "Eve") is not None
    assert sorted(sub.claims) == ["cora", "eve"]


def test_a_ranked_match_of_two_new_names_is_ranked_and_both_get_ids(board):
    """Ranked needs both players signed in: a name that gets its ID at the start counts."""
    c, out, _ = board
    r = c.post("/game/new", json={"mode": "match501", "player": "Cora",
                                  "config": {"players": ["Cora", "Eve"], "ranked": True, "legs": 2}})
    assert r.status_code == 200, r.text
    ctx = c.app.state.ctx
    assert ctx.st.config.get("ranked") is True
    assert ctx.play_npub("Cora") == _npub_of(str(out), "Cora")
    assert ctx.play_npub("Eve") == _npub_of(str(out), "Eve")


def test_a_ranked_match_with_a_closed_name_is_still_refused_and_mints_nobody(board):
    c, out, _ = board
    c.post("/identity/import", json={"player": "Alex", "words": WORDS})
    c.post("/identity/forget", json={"player": "Alex"})
    r = c.post("/game/new", json={"mode": "match501", "player": "Cora",
                                  "config": {"players": ["Cora", "Alex"], "ranked": True}})
    assert r.status_code == 409 and r.json()["code"] == "needs_id"
    _nothing_left_for(c, out, "Cora")


# ── a tournament match ─────────────────────────────────────────────────────────────────────────

def _cup(c, names=("Ann", "Bert"), ranked=True):
    tid = c.post("/tournament/new", json={"name": "cup", "format": "single_elim", "legs_to_win": 2,
                                          "ranked": ranked}).json()["tournament_id"]
    ids = [c.post("/tournament/%s/entrant" % tid, json={"name": n}).json()["entrant_id"] for n in names]
    assert c.post("/tournament/%s/draw" % tid, json={"order": ids}).status_code == 200
    return tid


def test_adding_tournament_entrants_mints_nobody_yet(board):
    c, out, _ = board
    _cup(c)
    _nothing_left_for(c, out, "Ann", "Bert")


def test_a_started_tournament_match_mints_both_entrants_and_stays_ranked(board):
    c, out, sub = board
    tid = _cup(c)
    r = c.post("/tournament/%s/match/start" % tid, json={})
    assert r.status_code == 200, r.text
    ctx = c.app.state.ctx
    a, b = identity.load(str(out), "Ann"), identity.load(str(out), "Bert")
    assert a is not None and b is not None
    assert ctx.tournaments.live()["ranked"] is True          # new names count as signed in
    (cfg,), = ctx.stats._db.execute("SELECT config FROM games ORDER BY rowid DESC LIMIT 1").fetchall()
    assert json.loads(cfg)["player_npubs"] == {"ann": a.npub, "bert": b.npub}
    assert sorted(e["why"] for e in _elog(c) if e["type"] == "identity_minted") == ["game", "game"]


def test_a_refused_tournament_start_mints_nobody(board):
    """A start the runner refuses (an entrant whose name is closed) leaves the other entrant plain."""
    c, out, _ = board
    c.post("/identity/import", json={"player": "Alex", "words": WORDS})
    tid = _cup(c, names=("Ann", "Alex"))
    c.post("/identity/forget", json={"player": "Alex"})
    r = c.post("/tournament/%s/match/start" % tid, json={})
    assert r.status_code in (400, 409), r.text
    _nothing_left_for(c, out, "Ann")


def test_a_tournament_start_the_board_cannot_build_mints_nobody(board, monkeypatch):
    c, out, _ = board
    tid = _cup(c)
    pipe = c.app.state.pipe

    def boom(*a, **k):
        raise ValueError("cannot build")
    monkeypatch.setattr(pipe, "build_game", boom)
    r = c.post("/tournament/%s/match/start" % tid, json={})
    assert r.status_code in (400, 409), r.text
    _nothing_left_for(c, out, "Ann", "Bert")


# ── fail closed: ranked counted an ID the start then did not make ─────────────────────────────

def _no_mint(monkeypatch):
    from trainer import board_ids
    monkeypatch.setattr(board_ids, "ensure", lambda ctx, names, why: [])


def test_a_ranked_match_whose_ids_were_not_made_is_played_friendly(board, monkeypatch):
    c, out, _ = board
    _no_mint(monkeypatch)
    r = c.post("/game/new", json={"mode": "match501", "player": "Cora",
                                  "config": {"players": ["Cora", "Eve"], "ranked": True, "legs": 2}})
    assert r.status_code == 200, r.text
    st = c.app.state.ctx.st
    cfg = st.pending_match["config"] if st.pending_match else st.config
    assert cfg.get("ranked") is False
    assert not getattr(st.game, "ranked", False)                       # no Elo from this match
    assert "ranked_degraded" in [e["type"] for e in _elog(c)]


def test_a_ranked_tournament_match_whose_ids_were_not_made_is_journalled_friendly(board, monkeypatch):
    from pathlib import Path
    from trainer.tournament.journal import Journal
    c, out, _ = board
    tid = _cup(c)
    _no_mint(monkeypatch)
    assert c.post("/tournament/%s/match/start" % tid, json={}).status_code == 200
    assert c.app.state.ctx.tournaments.live()["ranked"] is False
    started = [e for e in Journal(Path(out) / "tournaments" / ("%s.jsonl" % tid)).events
               if e.get("type") == "match_started"]
    assert started and started[-1]["ranked"] is False
