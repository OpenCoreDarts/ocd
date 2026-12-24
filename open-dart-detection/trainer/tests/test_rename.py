"""Renaming is an alias, not a migration. A player with an ID on the board and live proof (a key here, or a live guest or
household pass) can change their board name. stats.db keeps its rows as written; ONE resolver (name <->
npub <-> old names, trainer.bindings) files the old name's history under the new one — the result's
history, the Stats and Home lists, the local leaderboard's key map — and the old name stays reserved for
that npub. Uploads already queued keep the name they were played under; later ones carry the new name
and when it took effect."""
import json

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.central_client import Submitter
from trainer.outbox import Outbox
from trainer.server import create_app
from trainer.stats.store import StatsStore
from trainer.tests.test_guest_endpoints import _parent
from trainer.tests.test_guest_roster import _Sub, guest
from trainer.tests.test_identity_endpoints import _frames
from trainer.tests.test_identity_keyed_uploads import _Client

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")
RIG = "seat-n1"


def _board(tmp_path, sub=None):
    return TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                                 submitter=sub or _Sub(), telemetry_start=False, rig_id=RIG))


def _ctx(c):
    return c.app.state.ctx


def _rename(c, player, new):
    return c.post("/identity/rename", json={"player": player, "new_name": new})


def _old_game(out, player, run="old-1", metric=30.0):
    s = StatsStore(str(out))
    s.new_game(run, "count_up", {}, player, RIG, 1000.0)
    s.add_throw(run, 1, 1, 1000.0, "S20", 20, "single", 0.0, 100.0, None, "manual", False, False, {})
    s.finish_game(run_id=run, ended_ts=1001.0, metric=metric, metric_kind="higher_better", summary={})


def test_a_key_holder_renames_and_the_old_name_stays_theirs(tmp_path):
    c = _board(tmp_path)
    npub = c.post("/identity/new", json={"player": "Alex"}).json()["npub"]
    c.post("/roster/color", json={"player": "Alex", "color": "#aa0000"})
    r = _rename(c, "Alex", "Max")
    assert r.status_code == 200, r.text
    assert r.json() == {"player": "Max", "npub": npub}
    held = identity.load(str(tmp_path), "Max")
    assert held is not None and held.npub == npub and identity.load(str(tmp_path), "Alex") is None
    b = _ctx(c).bindings
    assert b.name_of(npub) == "max" and b.canonical("alex") == "max"
    assert _ctx(c).player_state("Max") == "key" and _ctx(c).player_state("Alex") == "closed"
    rows = {r["name"]: r for r in c.get("/roster").json()["players"]}
    assert rows["Max"]["color"] == "#aa0000"                          # the row's settings move with it
    assert c.post("/roster", json={"player": "Alex"}).json()["code"] == "name_bound"


def test_the_old_names_history_comes_along_and_stats_db_is_untouched(tmp_path):
    _old_game(tmp_path, "alex")
    c = _board(tmp_path)
    c.post("/identity/new", json={"player": "Alex"})
    assert _rename(c, "Alex", "Max").status_code == 200
    assert [g["player"] for g in StatsStore(str(tmp_path)).games()] == ["alex"]   # as written
    recent = c.get("/home/recent", params={"player": "Max"}).json()["recent"]
    assert [g["mode"] for g in recent] == ["count_up"]
    sp = c.get("/stats/player", params={"player": "Max", "mode": "count_up"}).json()
    assert sp["window"]["current"] == 1


def test_a_guest_renames_on_the_board_and_still_uploads_their_signed_name(tmp_path):
    client = _Client()
    sub = Submitter(client, Outbox(str(tmp_path)), auto_flush=False)
    c = _board(tmp_path, sub)
    assert guest(c, name="Jöhn").status_code == 200
    r = _rename(c, "Jöhn", "Jöri")
    assert r.status_code == 200, r.text
    (g,) = c.get("/guest/list").json()["guests"]
    assert g["display"] == "Jöri" and g["name"] == "Jöhn"              # the signed name stays as signed
    assert _ctx(c).player_state("Jöri") == "guest"
    c.post("/game/new", json={"mode": "count_up", "player": "Jöri", "config": {}})
    _ctx(c).post_board({"player": "Jöri", "game_mode": "count_up", "metric": 5.0, "rig_id": RIG})
    sub.flush()
    (hs,) = [p for k, p in client.sent if k == "highscore"]
    assert hs["player"] == "Jöhn" and hs["player_npub"] == _parent().npub


def test_a_key_holders_upload_carries_the_new_name_and_when_it_took_effect(tmp_path):
    client = _Client()
    sub = Submitter(client, Outbox(str(tmp_path)), auto_flush=False)
    c = _board(tmp_path, sub)
    c.post("/identity/new", json={"player": "Alex"})
    c.post("/game/new", json={"mode": "count_up", "player": "Alex", "config": {}})
    _ctx(c).post_board({"player": "Alex", "game_mode": "count_up", "metric": 5.0, "rig_id": RIG})
    st = c.app.state.test_hooks["st"]
    st.game = None
    assert _rename(c, "Alex", "Max").status_code == 200
    c.post("/game/new", json={"mode": "count_up", "player": "Max", "config": {}})
    _ctx(c).post_board({"player": "Max", "game_mode": "count_up", "metric": 6.0, "rig_id": RIG})
    sub.flush()
    a, b = [p for k, p in client.sent if k == "highscore"]
    assert a["player"] == "Alex" and b["player"] == "Max"             # a queued upload keeps its name
    assert b["name_ts"] >= a["name_ts"] and b["player_npub"] == a["player_npub"]


def test_rename_needs_live_proof_and_a_free_name(tmp_path):
    c = _board(tmp_path)
    c.post("/identity/new", json={"player": "Alex"})
    c.post("/roster", json={"player": "Carla"})                        # a board-made ID
    assert _rename(c, "Player 1", "Carlotta").json()["code"] == "needs_id"   # a placeholder has none
    assert _rename(c, "Alex", "Carla").json()["code"] == "name_in_use"
    assert _rename(c, "Alex", "x").json()["code"] == "bad_name"
    assert c.post("/identity/forget", json={"player": "Alex"}).status_code == 200
    assert _rename(c, "Alex", "Max").json()["code"] == "needs_id"   # closed: no live proof here


def test_rename_waits_for_the_game_to_end(tmp_path):
    c = _board(tmp_path)
    c.post("/identity/new", json={"player": "Alex"})
    c.post("/game/new", json={"mode": "count_up", "player": "Alex", "config": {}})
    r = _rename(c, "Alex", "Max")
    assert r.status_code == 409 and r.json()["code"] == "in_game"


def test_back_to_an_old_name_of_ones_own_is_allowed(tmp_path):
    c = _board(tmp_path)
    c.post("/identity/new", json={"player": "Alex"})
    assert _rename(c, "Alex", "Max").status_code == 200
    assert _rename(c, "Max", "Alex").status_code == 200
    assert _ctx(c).bindings.canonical("max") == "alex"


def test_the_leaderboard_names_old_names_by_the_same_key(tmp_path):
    c = _board(tmp_path)
    npub = c.post("/identity/new", json={"player": "Alex"}).json()["npub"]
    _rename(c, "Alex", "Max")
    keys = c.get("/leaderboard", params={"mode": "x01", "scope": "board"}).json()["keys"]
    assert keys["max"] == keys["alex"] == identity.central_key(npub)


def test_the_bindings_file_records_the_rename(tmp_path):
    c = _board(tmp_path)
    c.post("/identity/new", json={"player": "Alex"})
    _rename(c, "Alex", "Max")
    names = json.loads((tmp_path / "bindings.json").read_text())["names"]
    assert names["alex"]["alias_of"] == "max" and names["max"]["alias_of"] is None


def test_a_capitals_only_rename_changes_how_the_name_is_shown_and_nothing_else(tmp_path):
    """A rename that
    only changes capitals is how the name is SHOWN — the Players list, the screen's head, the name an
    upload carries (with a new name_ts) — while the name stays the same name: the same key, the same
    stats rows, the same binding and npub, no alias, nothing reserved or freed."""
    _old_game(tmp_path, "camille")
    c = _board(tmp_path)
    npub = c.post("/identity/new", json={"player": "camille"}).json()["npub"]
    c.post("/roster/color", json={"player": "camille", "color": "#aa0000"})
    b = _ctx(c).bindings
    since = b.since("camille")
    r = _rename(c, "camille", "Camille")
    assert r.status_code == 200, r.text
    assert r.json() == {"player": "Camille", "npub": npub}
    rows = [p for p in c.get("/roster").json()["players"] if p["name"].lower() == "camille"]
    assert len(rows) == 1 and rows[0]["name"] == "Camille" and rows[0]["color"] == "#aa0000"
    ident = identity.load(str(tmp_path), "camille")
    assert ident is not None and ident.npub == npub
    assert b.name_of(npub) == "camille" and b.display_of(npub) == "Camille"
    assert b.canonical("camille") == "camille" and b.names_of(npub) == ["camille"]     # no alias
    assert _ctx(c).player_state("Camille") == "key"
    assert [g["player"] for g in StatsStore(str(tmp_path)).games()] == ["camille"]   # as written
    sp = c.get("/stats/player", params={"player": "Camille", "mode": "count_up"}).json()
    assert sp["window"]["current"] == 1
    rec = _ctx(c).identity_record("camille")
    assert rec["name"] == "Camille" and rec["name_ts"] >= int(since or 0)
    # and back: the stored form again
    assert _rename(c, "Camille", "camille").status_code == 200
    rows = [p for p in c.get("/roster").json()["players"] if p["name"].lower() == "camille"]
    assert len(rows) == 1 and rows[0]["name"] == "camille"


def test_rename_requires_admin_pin_on_pin_board(tmp_path):
    from trainer.tests.test_every_player_an_id import _npub_of

    c = _board(tmp_path)
    assert c.post("/identity/new", json={"player": "Alice"}).status_code == 200
    owner = _npub_of(tmp_path, "Alice")
    assert c.post("/api/admin/v1/pin", json={"npub": owner, "pin": "2580"}).status_code == 200

    r = _rename(c, "Alice", "Eve")
    assert r.status_code == 409 and r.json()["code"] == "admin_pin"
    assert identity.load(str(tmp_path), "Alice") is not None
    assert identity.load(str(tmp_path), "Eve") is None

    rh = c.post("/identity/rename", json={"player": "Alice", "new_name": "Eve"},
                headers={"x-dt-source": "hosted"})
    assert rh.status_code == 403 and rh.json()["code"] == "at_board"

    tok = c.post("/api/admin/v1/unlock", json={"npub": owner, "pin": "2580"}).json()["token"]
    ok = c.post("/identity/rename", json={"player": "Alice", "new_name": "Alicia"},
                headers={"X-OCD-Admin": tok})
    assert ok.status_code == 200 and ok.json()["player"] == "Alicia"
    assert identity.load(str(tmp_path), "Alicia") is not None
    assert identity.load(str(tmp_path), "Alice") is None
