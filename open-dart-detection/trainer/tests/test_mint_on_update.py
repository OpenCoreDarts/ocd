"""On update, once: every plain player in the Players list gets a board-made Player ID.

It runs after the recovery marked `recovered_v1`, is marked `minted_v1` in bindings.json, and is
logged. Their past games stay as written and are theirs through the binding (the resolver maps the
name to the new npub). Left plain, and logged: a placeholder, and a name whose history carries an npub
the recovery could not bind (a name the recovery left ambiguous) — fail closed, never guessed.
"""
import json
import os

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.bindings import Bindings
from trainer.server import create_app
from trainer.stats.store import StatsStore
from trainer.tests.test_guest_roster import _Sub
from trainer.tests.test_identity import other_words, published_phrase
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")


def _npub_of(out, name) -> str:
    ident = identity.load(str(out), name)
    assert ident is not None, name
    return ident.npub


def _words_of(out, name) -> str:
    words = identity.load_words(str(out), name)
    assert words is not None, name
    return words

RIG = "seat-n1"
A = identity.from_mnemonic(published_phrase()).npub
B = identity.from_mnemonic(other_words()).npub


def _board_dir(out, roster_names, history):
    """A board from before this release: players.json rows, stats.db games and darts."""
    out = str(out)
    rows = [{"name": n, "npub": None, "last_seen": 100.0 - i} for i, n in enumerate(roster_names)]
    with open(os.path.join(out, "players.json"), "w") as f:
        json.dump(rows, f)
    s = StatsStore(out)
    for run, player, darts in history:
        s.new_game(run, "count_up", {}, player, RIG, darts[0][0] if darts else 1.0)
        for ts, ctx in darts:
            s.add_throw(run, 1, 1, ts, "S20", 20, "single", 0.0, 100.0, None, "manual", False, False, ctx)
    return out


def _app(out, sub=None):
    return create_app(str(out), capture_fn=_frames, ts_fn=lambda: "1", submitter=sub or _Sub(),
                      telemetry_start=False, rig_id=RIG)


def _elog(c):
    try:
        return [json.loads(line) for line in open(c.app.state.ctx.elog_path).read().splitlines()]
    except OSError:
        return []


def test_every_plain_player_gets_an_id_once_and_keeps_their_games(tmp_path):
    out = _board_dir(tmp_path, ["carla", "cora", "player 1"],
                     [("r1", "carla", [(10.0, {}), (11.0, {})])])
    c = TestClient(_app(out))
    ctx = c.app.state.ctx
    for n in ("carla", "cora"):
        assert ctx.player_state(n) == "key", n
        npub = _npub_of(out, n)
        assert ctx.bindings.npub_of(n) == npub and ctx.bindings.made_here(npub)
        assert identity.load_words(out, n) is not None
    assert identity.load(out, "player 1") is None and ctx.player_state("player 1") == "plain"
    # past games stay as written, and are the new ID's through the binding
    s = StatsStore(out)
    assert [g["player"] for g in s.games()] == ["carla"]
    assert ctx.central_key("carla") == identity.central_key(_npub_of(out, "carla"))
    assert ctx.bindings.done("minted_v1")
    ev = [e for e in _elog(c) if e["type"].startswith("identity_mint")]
    assert {e["player"] for e in ev if e["type"] == "identity_minted"} == {"carla", "cora"}
    assert all(e["why"] == "update" for e in ev if e["type"] == "identity_minted")
    assert [e for e in ev if e["type"] == "identity_mint_skipped"] == [
        {**[e for e in ev if e["type"] == "identity_mint_skipped"][0], "name": "player 1", "reason": "placeholder"}]
    done = [e for e in ev if e["type"] == "identity_mint_done"]
    assert done and done[0]["minted"] == 2 and done[0]["skipped"] == 1


def test_it_runs_once(tmp_path):
    out = _board_dir(tmp_path, ["carla"], [])
    TestClient(_app(out))
    npub = _npub_of(out, "carla")
    # a plain player added behind the board's back (a hand-edited roster) is not minted at the next start
    rows = json.load(open(os.path.join(out, "players.json")))
    rows.append({"name": "zoe", "npub": None, "last_seen": 1.0})
    json.dump(rows, open(os.path.join(out, "players.json"), "w"))
    c = TestClient(_app(out))
    assert _npub_of(out, "carla") == npub
    assert identity.load(out, "zoe") is None
    assert len([e for e in _elog(c) if e["type"] == "identity_mint_done"]) == 1    # the first start's


def test_a_name_the_recovery_left_ambiguous_stays_plain_and_is_logged(tmp_path):
    out = _board_dir(tmp_path, ["bob", "carla"],
                     [("r1", "bob", [(10.0, {"thrower_npub": A})]),
                      ("r2", "bob", [(20.0, {"thrower_npub": B})])])
    c = TestClient(_app(out))
    ctx = c.app.state.ctx
    assert ctx.player_state("bob") == "plain" and identity.load(out, "bob") is None
    assert ctx.player_state("carla") == "key"
    skip = [e for e in _elog(c) if e["type"] == "identity_mint_skipped"]
    assert skip == [{**skip[0], "name": "bob", "reason": "several_ids", "npubs": 2}]


def test_a_name_left_open_stays_plain_when_it_is_played_or_added_again(tmp_path):
    """Fail closed for good, not just at the update: bob's history carries two IDs, so neither the
    next game nor Add makes him a third — and a name only in stats.db (off the Players list) neither."""
    out = _board_dir(tmp_path, ["bob"],
                     [("r1", "bob", [(10.0, {"thrower_npub": A})]),
                      ("r2", "bob", [(20.0, {"thrower_npub": B})]),
                      ("r3", "cid", [(30.0, {"thrower_npub": A})]),
                      ("r4", "cid", [(40.0, {"thrower_npub": B})])])
    c = TestClient(_app(out))
    assert c.post("/game/new", json={"mode": "count_up", "player": "Bob"}).status_code == 200
    c.post("/roster", json={"player": "bob"})
    c.post("/roster", json={"player": "Cid"})
    c.post("/roster/color", json={"player": "cid", "color": "#112233"})
    for n in ("bob", "cid"):
        assert identity.load(out, n) is None and c.app.state.ctx.player_state(n) == "plain", n
    assert set(Bindings(out).open_names()) == {"bob", "cid"}
    skip = [e for e in _elog(c) if e["type"] == "identity_mint_skipped" and e.get("reason") == "left_open"]
    assert skip


def test_the_recovery_runs_first_a_recovered_name_gets_no_new_key(tmp_path):
    out = _board_dir(tmp_path, ["alex"], [("r1", "alex", [(10.0, {"thrower_npub": A})])])
    c = TestClient(_app(out))
    ctx = c.app.state.ctx
    assert ctx.bindings.npub_of("alex") == A and ctx.player_state("alex") == "closed"
    assert identity.load(out, "alex") is None


def test_guests_closed_names_and_keys_are_left_as_they_are(tmp_path):
    out = _board_dir(tmp_path, ["ann"], [])
    rows = json.load(open(os.path.join(out, "players.json")))
    rows.append({"name": "jöhn", "npub": A, "guest": True, "grant_id": "0" * 32, "exp": 1.0, "last_seen": 1.0})
    json.dump(rows, open(os.path.join(out, "players.json"), "w"))
    identity.save(out, "ann", identity.from_mnemonic(
        "abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about"))
    c = TestClient(_app(out))
    ctx = c.app.state.ctx
    assert _npub_of(out, "ann") == A and not ctx.bindings.made_here(A)
    assert identity.load(out, "jöhn") is None


def test_without_the_crypto_libraries_it_waits_unmarked(tmp_path, monkeypatch):
    import trainer.server as server
    out = _board_dir(tmp_path, ["carla"], [])
    monkeypatch.setattr(server, "identity", None)
    TestClient(_app(out))
    assert not Bindings(out).done("minted_v1") and identity.load(out, "carla") is None
    monkeypatch.undo()
    TestClient(_app(out))
    assert identity.load(out, "carla") is not None


def test_a_restored_roster_with_plain_players_gets_their_ids(tmp_path, tmp_path_factory):
    """A plain backup from before this release, imported later: its plain players get IDs too."""
    from trainer import backup
    old = _board_dir(tmp_path_factory.mktemp("old"), ["walt"], [])
    dest = str(tmp_path_factory.mktemp("bk"))
    arc = backup.export_archive(old, dest)
    c = TestClient(_app(_board_dir(tmp_path, ["carla"], [])))
    assert c.post("/backup", json={"dir": dest, "daily": False}).status_code == 200
    r = c.post("/backup/import", json={"name": arc["name"]})
    assert r.status_code == 200, r.text
    ctx = c.app.state.ctx
    assert ctx.player_state("walt") == "key" and ctx.bindings.made_here(ctx.player_npub("walt"))
