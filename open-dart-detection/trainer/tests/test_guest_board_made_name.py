"""A guest pass may take a board-made name nobody backed up, the same way a household pass
or the 12 words already can: the board asks whether it is the same person, and "Same person"
sets the board-made key aside. Without that choice the old refusal stays."""
import json
import os

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.stats.store import StatsStore
from trainer.tests.test_every_player_an_id import _npub_of
from trainer.tests.test_one_id_one_name import WORDS, _app, _confirm, _ctx, _guest_arrives
from trainer.tests.test_household import _key

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

RIG = "seat-n1"


@pytest.fixture
def board(tmp_path):
    return TestClient(_app(tmp_path)), tmp_path


def _elog(c):
    try:
        return [json.loads(line) for line in open(_ctx(c).elog_path).read().splitlines()]
    except OSError:
        return []


def _game(out, run, ts, npub, player="Bob", metric=40.0):
    s = StatsStore(str(out))
    cfg = {"player_npubs": {player.lower(): npub}}
    s.new_game(run, "count_up", cfg, player, RIG, ts)
    ctx = {"thrower_npub": npub}
    for k in range(3):
        s.add_throw(run, 1, k + 1, ts + k, "T20", 20, "triple", 0.0, 100.0, None, "manual", False, False, ctx)
    s.finish_game(run_id=run, ended_ts=ts + 5, metric=metric, metric_kind="higher_better", summary={})


def _backup(c, player):
    t = c.post("/identity/backup", json={"player": player}).json()["token"]
    shown = c.post("/identity/backup/show", json={"token": t})
    assert c.post("/identity/backup/done",
                   json={"player": player, "token": t, "screen": shown.json()["screen"]}).status_code == 200


def test_a_guest_under_a_provisional_board_made_name_is_asked_the_same_person(board):
    c, _ = board
    c.post("/roster", json={"player": "Bob"})
    o = _guest_arrives(c, "Bob", _key("visitor-bob"))
    p = c.get("/guest/pending").json()
    assert p["state"] == "arrived" and p["name"] == "Bob"
    assert p["collides"] is False and p["local_name"] is True
    r = _confirm(c, o)
    assert r.status_code == 409 and r.json()["code"] == "name_in_use"


def test_same_person_sets_the_board_made_key_aside_and_binds_the_guest(board):
    c, out = board
    c.post("/roster", json={"player": "Bob"})
    made = _npub_of(out, "Bob")
    _game(out, "old-1", 2000.0, made, metric=90.0)
    guest = _key("visitor-bob")
    o = _guest_arrives(c, "Bob", guest)
    r = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"], "merge": True})
    assert r.status_code == 200, r.text
    assert r.json()["display"] == "Bob"
    ctx = _ctx(c)
    assert ctx.player_state("Bob") == "guest" and ctx.bindings.npub_of("Bob") == guest.npub
    assert identity.load(str(out), "Bob") is None
    kept = [f for f in os.listdir(os.path.join(str(out), "identities", "retired")) if f.endswith(".nsec")]
    assert len(kept) == 1
    retired = identity.load_file(os.path.join(str(out), "identities", "retired", kept[0]))
    assert retired is not None and retired.npub == made
    assert ctx.bindings.is_retired("Bob", made)
    assert any(x["npub"] == made and x["why"] == "same_person" for x in ctx.bindings.retired())
    assert ctx.previous_ids() == {}
    sp = c.get("/stats/player", params={"player": "Bob", "mode": "count_up"}).json()
    assert sp["window"]["current"] == 1
    players = {p["player"] for p in c.get("/stats/board").json()["players"]}
    assert "bob (previous id)" not in players
    kinds = [e.get("type") or e.get("ev") for e in _elog(c)]
    assert "identity_board_key_set_aside" in kinds
    assert "guest_same_person" in kinds
    assert "guest_confirmed" in kinds


def test_a_backed_up_board_made_name_is_still_refused_for_a_guest(board):
    c, _ = board
    c.post("/roster", json={"player": "Bob"})
    _backup(c, "Bob")
    o = _guest_arrives(c, "Bob", _key("visitor-bob"))
    p = c.get("/guest/pending").json()
    assert p["collides"] is True and p.get("local_name") is not True
    r = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"], "merge": True})
    assert r.status_code == 409 and r.json()["code"] == "name_in_use"
    r = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                        "display_name": "Bob G"})
    assert r.status_code == 200 and r.json()["display"] == "Bob G"


def test_a_key_file_name_is_still_refused_for_a_guest_even_with_merge(board):
    c, _ = board
    assert c.post("/identity/import", json={"player": "Alex", "words": WORDS}).status_code == 200
    o = _guest_arrives(c, "Alex", _key("visitor-alex"))
    assert c.get("/guest/pending").json()["collides"] is True
    r = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"], "merge": True})
    assert r.status_code == 409 and r.json()["code"] == "name_in_use"


def test_a_typed_new_name_still_keeps_the_board_made_games_apart(board):
    c, out = board
    c.post("/roster", json={"player": "Bob"})
    made = _npub_of(out, "Bob")
    o = _guest_arrives(c, "Bob", _key("visitor-bob"))
    r = _confirm(c, o, display="Sam")
    assert r.status_code == 200 and r.json()["display"] == "Sam"
    ctx = _ctx(c)
    assert ctx.bindings.npub_of("Bob") == made
    assert identity.load(str(out), "Bob") is not None
    assert ctx.player_state("Sam") == "guest"


def test_on_a_pin_protected_board_same_person_needs_an_admins_pin(tmp_path):
    c = TestClient(_app(tmp_path))
    owner = c.post("/identity/new", json={"player": "Alex"}).json()["npub"]
    assert c.post("/api/admin/v1/pin", json={"npub": owner, "pin": "2580"}).status_code == 200
    tok = {"X-OCD-Admin": c.post("/api/admin/v1/unlock", json={"npub": owner, "pin": "2580"}).json()["token"]}
    assert c.post("/roster", json={"player": "Bob"}, headers=tok).status_code == 200
    o = _guest_arrives(c, "Bob", _key("visitor-bob"))
    r = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"], "merge": True})
    assert r.status_code == 409 and r.json()["code"] == "admin_pin"
    r = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"], "merge": True},
               headers=tok)
    assert r.status_code == 200, r.text
    assert _ctx(c).player_state("Bob") == "guest"


def test_where_someone_lives_same_person_needs_a_residents_tap(board):
    c, _ = board
    alex = c.post("/identity/new", json={"player": "Alex"}).json()["npub"]
    c.post("/roster", json={"player": "Bob"})
    o = _guest_arrives(c, "Bob", _key("visitor-bob"))
    r = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"], "merge": True})
    assert r.status_code == 403 and r.json()["code"] == "not_a_resident"
    r = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                        "merge": True, "approver": alex})
    assert r.status_code == 200, r.text
    assert _ctx(c).player_state("Bob") == "guest"


def test_after_the_pass_ends_the_same_npub_gets_the_name_automatically(board):
    c, _ = board
    c.post("/roster", json={"player": "Bob"})
    guest = _key("visitor-bob")
    o = _guest_arrives(c, "Bob", guest)
    assert c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                           "merge": True}).status_code == 200
    g = next(x for x in c.get("/guest/list").json()["guests"] if x["display"] == "Bob")
    assert c.post("/guest/end", json={"grant_id": g["grant_id"]}).status_code == 200
    ctx = _ctx(c)
    assert ctx.player_state("Bob") == "closed"
    assert ctx.bindings.npub_of("Bob") == guest.npub
    o2 = _guest_arrives(c, "Cat", guest)
    p = c.get("/guest/pending").json()
    assert p["name"] == "Bob" and p["bound"] is True and p["collides"] is False
    r = _confirm(c, o2, display="Someone Else")
    assert r.status_code == 200 and r.json()["display"] == "Bob"
    assert ctx.player_state("Bob") == "guest" and ctx.player_npub("Bob") == guest.npub


def test_the_npub_the_name_was_freed_from_is_not_offered_same_person(board):
    c, _ = board
    c.post("/identity/import", json={"player": "Alex", "words": WORDS})
    assert c.post("/identity/forget", json={"player": "Alex"}).status_code == 200
    assert c.post("/identity/free", json={"player": "Alex"}).status_code == 200
    o = _guest_arrives(c, "Alex", identity.from_mnemonic(WORDS))
    p = c.get("/guest/pending").json()
    assert p["collides"] is True and p.get("local_name") is not True
    r = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"], "merge": True})
    assert r.status_code == 409 and r.json()["code"] == "name_in_use"


def test_a_guest_whose_npub_already_has_a_bound_name_gets_that_name_first(board):
    c, _ = board
    guest = _key("visitor-bob")
    o = _guest_arrives(c, "Bob", guest)
    assert _confirm(c, o).status_code == 200
    g = next(x for x in c.get("/guest/list").json()["guests"] if x["display"] == "Bob")
    c.post("/guest/end", json={"grant_id": g["grant_id"]})
    c.post("/roster", json={"player": "Cat"})
    _guest_arrives(c, "Cat", guest)
    p = c.get("/guest/pending").json()
    assert p["name"] == "Bob" and p["bound"] is True and p["collides"] is False
    assert p.get("local_name") is not True
