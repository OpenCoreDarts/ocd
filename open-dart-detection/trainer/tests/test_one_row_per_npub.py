"""One npub = one visible player row (one name per npub; a rename keeps that row).
Renew requires that exact npub.

An npub's old names (a rename's aliases, trainer.bindings) are history labels only: never a row in
the Players list, setup or Play, never offered Renew; their games stay filed under the current name
and the old name stays reserved, so a new player typing it is refused in plain words. A board that
already shows two rows for one npub collapses them at start. Renew opens a guest code for that row's
npub only: another Player ID scanning it is refused (`wrong_person`)."""
import json

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.server import create_app
from trainer.stats.store import StatsStore
from trainer.tests.test_guest_endpoints import _parent, phone
from trainer.tests.test_guest_roster import _Sub, guest
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")
RIG = "seat-n1"


def _board(tmp_path):
    return TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                                 submitter=_Sub(), telemetry_start=False, rig_id=RIG))


def _ctx(c):
    return c.app.state.ctx


def _names(c):
    return [r["name"] for r in c.get("/roster").json()["players"]]


def _elog(c):
    try:
        return [json.loads(line) for line in open(_ctx(c).elog_path).read().splitlines()]
    except OSError:
        return []


def _renamed_guest(c):
    """A guest "tester" (seed visitor), renamed "tester2", pass ended — and the
    board still holds a row under the old name, as a board's players.json did."""
    assert guest(c, name="tester").status_code == 200
    assert c.post("/identity/rename", json={"player": "tester", "new_name": "tester2"}).status_code == 200
    (g,) = c.get("/guest/list").json()["guests"]
    assert c.post("/guest/end", json={"grant_id": g["grant_id"]}).status_code == 200
    _ctx(c).roster.remember("tester")            # the stale row under the old name
    assert _ctx(c).player_state("tester2") == "closed"


# ── one row per npub ─────────────────────────────────────────────────────────────────────────

def test_an_old_name_is_never_a_row_in_the_players_list(tmp_path):
    c = _board(tmp_path)
    c.post("/identity/new", json={"player": "Alex"})
    assert c.post("/identity/rename", json={"player": "Alex", "new_name": "Max"}).status_code == 200
    _ctx(c).roster.remember("alex")             # an old row the board kept after a rename
    assert _names(c) == ["Max"]
    # every route that answers with the list answers the same list
    r = c.post("/roster/color", json={"player": "Max", "color": "#00aa00"})
    assert [p["name"] for p in r.json()["players"]] == ["Max"]


def test_a_closed_npub_has_one_row_and_its_old_name_is_not_offered(tmp_path):
    c = _board(tmp_path)
    _renamed_guest(c)
    rows = c.get("/roster").json()["players"]
    assert [r["name"] for r in rows] == ["tester2"]
    assert rows[0]["closed"] is True and rows[0]["locked"] is True     # the one row: closed, Renew


def test_a_new_player_typing_an_old_name_is_refused_in_plain_words(tmp_path):
    c = _board(tmp_path)
    c.post("/identity/new", json={"player": "Alex"})
    c.post("/identity/rename", json={"player": "Alex", "new_name": "Max"})
    r = c.post("/roster", json={"player": "Alex"})
    assert r.status_code == 409 and r.json()["code"] == "name_bound"
    assert r.json()["detail"] == "That name belongs to Max's history — pick another name."
    g = c.post("/game/new", json={"mode": "count_up", "player": "Alex", "config": {}})
    assert g.status_code == 409 and g.json()["code"] == "needs_id"
    assert "belongs to Max's history" in g.json()["detail"]
    assert "alex" not in _names(c)


def test_the_old_names_games_stay_with_the_current_row(tmp_path):
    s = StatsStore(str(tmp_path))
    s.new_game("old-1", "count_up", {}, "alex", RIG, 1000.0)
    s.add_throw("old-1", 1, 1, 1000.0, "S20", 20, "single", 0.0, 100.0, None, "manual", False, False, {})
    s.finish_game(run_id="old-1", ended_ts=1001.0, metric=30.0, metric_kind="higher_better", summary={})
    c = _board(tmp_path)
    c.post("/identity/new", json={"player": "Alex"})
    c.post("/identity/rename", json={"player": "Alex", "new_name": "Max"})
    assert _names(c) == ["Max"]
    recent = c.get("/home/recent", params={"player": "Max"}).json()["recent"]
    assert [g["mode"] for g in recent] == ["count_up"]


def _two_rows_on_disk(out, rows):
    """A board from before this change: `tester2` is the npub's current name, `tester` its old one,
    and players.json holds `rows`."""
    npub = _parent().npub
    (out / "bindings.json").write_text(json.dumps({"v": 1, "names": {
        "tester2": {"npub": npub, "name": "tester2", "since": 200.0, "how": "rename", "alias_of": None},
        "tester": {"npub": npub, "name": "tester", "since": 100.0, "how": "guest", "alias_of": "tester2"}}}))
    (out / "players.json").write_text(json.dumps(rows))
    return npub


def test_on_update_two_rows_of_one_npub_collapse_to_the_current_one(tmp_path):
    _two_rows_on_disk(tmp_path, [{"name": "tester", "npub": None, "last_seen": 300.0, "color": "#123456"},
                                 {"name": "tester2", "npub": None, "last_seen": 200.0}])
    c = _board(tmp_path)
    assert _names(c) == ["tester2"]
    ev = [e for e in _elog(c) if e["type"] == "binding_names_collapsed"]
    assert ev and ev[0]["current"] == "tester2" and ev[0]["hidden"] == ["tester"]
    # nothing is thrown away: the old row stays in the file, only hidden
    assert {r["name"] for r in json.loads((tmp_path / "players.json").read_text())} == {"tester", "tester2"}


def test_on_update_an_old_names_only_row_moves_to_the_current_name(tmp_path):
    _two_rows_on_disk(tmp_path, [{"name": "tester", "npub": None, "last_seen": 300.0, "color": "#123456"}])
    c = _board(tmp_path)
    rows = c.get("/roster").json()["players"]
    assert [r["name"] for r in rows] == ["tester2"] and rows[0]["color"] == "#123456"
    ev = [e for e in _elog(c) if e["type"] == "binding_names_collapsed"]
    assert ev and ev[0]["moved"] == "tester"


def test_freeing_the_one_row_never_brings_an_old_name_back_as_a_player(tmp_path):
    c = _board(tmp_path)
    npub = c.post("/identity/new", json={"player": "Alex"}).json()["npub"]
    c.post("/identity/rename", json={"player": "Alex", "new_name": "Max"})
    _ctx(c).roster.remember("alex")
    assert c.post("/identity/forget", json={"player": "Max"}).status_code == 200
    assert _names(c) == ["Max"]
    r = c.post("/identity/free", json={"player": "Max"})
    assert r.status_code == 200, r.text
    b = _ctx(c).bindings
    assert b.npub_of("max") != npub                                     # the row's name is free
    assert b.npub_of("alex") == npub                  # the old name stays that ID's: nobody inherits it
    assert "alex" not in _names(c)                  # ...and does not come back as a player row
    assert c.post("/roster", json={"player": "Alex"}).status_code == 409


def test_an_old_name_cannot_be_freed_on_its_own(tmp_path):
    c = _board(tmp_path)
    c.post("/identity/new", json={"player": "Alex"})
    c.post("/identity/rename", json={"player": "Alex", "new_name": "Max"})
    c.post("/identity/forget", json={"player": "Max"})
    r = c.post("/identity/free", json={"player": "Alex"})
    assert r.status_code == 409 and r.json()["code"] == "not_closed"


# ── Renew is exact ───────────────────────────────────────────────────────────────────────────

def _renew(c, name):
    r = c.post("/guest/open", json={"for": name})
    assert r.status_code == 200, r.text
    o = r.json()
    return o, c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()


def test_renew_takes_the_rows_own_npub_and_plays_as_its_name(tmp_path):
    c = _board(tmp_path)
    _renamed_guest(c)
    o, ch = _renew(c, "tester2")
    r = c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch, name="phone")})
    assert r.status_code == 200, r.text
    assert c.get("/guest/pending").json()["name"] == "tester2"
    g = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"]})
    assert g.status_code == 200 and g.json()["display"] == "tester2"
    assert _ctx(c).player_state("tester2") == "guest" and _names(c) == ["tester2"]


def test_renew_refuses_a_different_player_id(tmp_path):
    c = _board(tmp_path)
    _renamed_guest(c)
    o, ch = _renew(c, "tester2")
    other = phone(ch, name="Bart", parent=_parent("someone-else"))
    r = c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": other})
    assert r.status_code == 422 and r.json()["code"] == "wrong_person"
    # the board says it in words, and the slot still waits for the right phone
    p = c.get("/guest/pending").json()
    assert p["state"] == "waiting" and p["refused"] == "wrong_person" and p["for_name"] == "tester2"
    assert any(e["type"] == "guest_refused" and e.get("reason") == "wrong_person" for e in _elog(c))
    # the right phone still gets in on the same code
    ok = c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch, name="phone")})
    assert ok.status_code == 200


def test_renew_refusal_on_the_phones_web_page_names_the_player(tmp_path):
    from urllib.parse import quote
    c = _board(tmp_path)
    _renamed_guest(c)
    o, ch = _renew(c, "tester2")
    other = phone(ch, name="Bart", parent=_parent("someone-else"))
    r = c.get("/g/%s/r/%s" % (o["nonce"], quote(json.dumps(other), safe="")), follow_redirects=True)
    assert "This code is for tester2 — ask for a new code." in r.text


def test_renew_on_a_board_scanned_reply_is_refused_too(tmp_path):
    from trainer import guest_pass as gp
    c = _board(tmp_path)
    _renamed_guest(c)
    o, ch = _renew(c, "tester2")
    evt = phone(ch, name="Bart", parent=_parent("someone-else"))
    tags = {t[0]: t[1] for t in evt["tags"]}
    answer = {"pubkey": evt["pubkey"], "created_at": evt["created_at"], "exp": int(tags["expiration"]),
              "name": tags["name"], "sig": evt["sig"]}
    assert gp.KIND_PASS == evt["kind"]
    r = c.post("/guest/answer-text", json={"nonce": o["nonce"], "text": json.dumps(answer)})
    assert r.status_code == 422 and r.json()["code"] == "wrong_person"


def test_a_plain_guest_code_stays_open_to_any_player_id(tmp_path):
    c = _board(tmp_path)
    _renamed_guest(c)
    r = c.post("/guest/open", json={})
    o = r.json()
    ch = c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()
    other = phone(ch, name="Bart", parent=_parent("someone-else"))
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": other}).status_code == 200
    assert c.get("/guest/pending").json()["name"] == "Bart"


def test_renew_for_a_name_with_no_id_is_a_plain_code(tmp_path):
    c = _board(tmp_path)
    o, ch = _renew(c, "Nobody")
    other = phone(ch, name="Bart", parent=_parent("someone-else"))
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": other}).status_code == 200


def test_renew_renews_the_same_row_and_reads_no_typed_name(tmp_path):
    c = _board(tmp_path)
    _renamed_guest(c)
    c.post("/roster/color", json={"player": "tester2", "color": "#123456"})
    r = c.post("/guest/open", json={"for": "tester2"})
    assert r.json()["renew"] == "tester2"                 # the screen says whose pass it renews
    o = r.json()
    ch = c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch, name="phone")})
    assert c.get("/guest/pending").json()["for_name"] == "tester2"
    g = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"], "display_name": "Other"})
    assert g.status_code == 200 and g.json()["display"] == "tester2"
    rows = c.get("/roster").json()["players"]
    assert [x["name"] for x in rows] == ["tester2"] and rows[0]["color"] == "#123456"   # same row
    assert rows[0]["locked"] is False


def test_a_plain_guest_code_says_no_renew(tmp_path):
    c = _board(tmp_path)
    assert c.post("/guest/open", json={}).json()["renew"] is None


def test_the_field_shape_an_old_name_with_its_own_ended_pass(tmp_path):
    """"tester" played on a pass that ended; the same ID came back (as "tester"),
    was renamed "tester2", and that pass ended too. "tester" still has its own ended pass record."""
    c = _board(tmp_path)
    assert guest(c, name="tester").status_code == 200
    (g1,) = c.get("/guest/list").json()["guests"]
    c.post("/guest/end", json={"grant_id": g1["grant_id"]})
    assert guest(c, name="tester").status_code == 200            # back under its bound name
    assert c.post("/identity/rename", json={"player": "tester", "new_name": "tester2"}).status_code == 200
    for g in c.get("/guest/list").json()["guests"]:
        c.post("/guest/end", json={"grant_id": g["grant_id"]})
    assert _names(c) == ["tester2"]
    r = c.post("/game/new", json={"mode": "count_up", "player": "tester", "config": {}})
    assert r.status_code == 409 and "belongs to tester2's history" in r.json()["detail"]
    o = c.post("/guest/open", json={"for": "tester2"}).json()
    assert o["renew"] == "tester2"


def test_renew_on_a_closed_row_without_a_binding_is_still_exact(tmp_path):
    """Fail closed: a closed guest row whose binding is missing (a conflict at rebuild, an old pass
    record) still names its Player ID in its pass record — Renew never falls back to an open code."""
    c = _board(tmp_path)
    assert guest(c, name="Jöhn").status_code == 200
    (g,) = c.get("/guest/list").json()["guests"]
    c.post("/guest/end", json={"grant_id": g["grant_id"]})
    b = _ctx(c).bindings
    with b._lock:
        b._names.pop("jöhn")
        b._save()
    assert b.npub_of("Jöhn") is None
    r = c.post("/guest/open", json={"for": "Jöhn"})
    assert r.json()["renew"] == "Jöhn"
    o = r.json()
    ch = c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()
    other = phone(ch, name="Bart", parent=_parent("someone-else"))
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": other}).json()["code"] == "wrong_person"
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch, name="x")}).status_code == 200
    done = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"], "display_name": "Other"})
    assert done.status_code == 200, done.text
    assert done.json()["display"] == "Jöhn"
