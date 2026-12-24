"""Board-signed pass ends (kind 1703) and a phone's own 1703 on the LAN.

Each row the board signs produces one verified 1703, queued after results
already on disk. A play-only pass produces none. Kind 27235 still ends a pass.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from trainer import board_residents, guest_pass as gp, identity, ocd_verify, pass_end, rig_key
from trainer.outbox import Outbox
from trainer.server import create_app
from trainer.tests.test_guest_endpoints import _frames, _parent
from trainer.tests.test_household import _end_event, _key, _open_household
from trainer.tests.test_identity_endpoints import _CentralStub

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

RIG = "seat-n1"
NOW = 1_800_000_000


@pytest.fixture
def board(tmp_path):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=_CentralStub(),
                     telemetry_start=False, rig_id=RIG)
    return TestClient(app), tmp_path


def _ctx(c):
    return c.app.state.ctx


def _signed(parent, ch, *, consent, name, hours=3, now=None, permanent=False):
    stamp = int(now if now is not None else time.time())
    exp = None if permanent else stamp + hours * 3600
    content = ("ocd-consent:v1:" + ch["rig_pk"]) if consent else ""
    evt = {"kind": gp.KIND_PASS, "created_at": stamp - 5, "content": content,
           "tags": gp.build_tags(ch["grant_id"], ch["guest_pk"], ch["rig_id"], exp, name, ch["nonce"])}
    return identity.sign_event(parent, evt)


def _guest(c, *, consent, name, seed, now=None):
    o = c.post("/guest/open").json()
    ch = c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()
    parent = _parent(seed)
    evt = _signed(parent, ch, consent=consent, name=name, now=now)
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": evt}).status_code == 200
    r = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                        "display_name": name})
    assert r.status_code == 200, r.text
    return r.json(), parent, evt


def _home(c, *, name="Bea", seed="member", consent=True):
    _ = c.post("/identity/new", json={"player": "Alex"}).json()["npub"]
    return _approve_home(c, name=name, seed=seed, consent=consent)


def _approve_home(c, *, name, seed, consent):
    o, ch = _open_household(c)
    parent = _key(seed)
    evt = _signed(parent, ch, consent=consent, name=name, permanent=True)
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": evt}).status_code == 200
    approver = c.get("/guest/pending").json()["residents"][0]["npub"]
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                                  "approver": approver})
    assert r.status_code == 200, r.text
    view = r.json()
    view["nonce"] = o["nonce"]
    view["host_key"] = o["host_key"]
    return view, parent, evt


def _end_home(c, grant):
    return c.post("/guest/end", json={"grant_id": grant["grant_id"], "nonce": grant["nonce"],
                                      "host_key": grant["host_key"]})


def _jobs(ctx, kind=None):
    box = pass_end.outbox_of(ctx)
    out = []
    for path in box.pending():
        job = box.load(path)
        job["_file"] = path.name
        if kind is None or job.get("kind") == kind:
            out.append(job)
    return out


def _ledger(ctx, kind):
    rows = ctx.stats._db.execute(
        "SELECT event_json FROM signed_events WHERE kind=? ORDER BY created_at, event_id",
        (kind,),
    ).fetchall()
    return [json.loads(r[0]) for r in rows]


def _resident_event(out, npub):
    path = out / "residents" / board_residents.resident_name(npub)
    return json.loads(path.read_text(encoding="utf-8"))["event"]


def _one_board_end(ctx, pass_evt, *, after=None):
    matched = [j for j in _jobs(ctx, pass_end.JOB_END)
               if j["payload"]["end"]["tags"][0][1] == pass_evt["id"]]
    assert len(matched) == 1
    ev = matched[0]["payload"]["end"]
    assert set(matched[0]["payload"]) == {"end"}
    assert not matched[0]["_file"].startswith("0000")
    view = ocd_verify.check_pass_end(ev, pass_evt)
    assert view.by == "board" and view.pass_id == pass_evt["id"]
    live = rig_key.load(ctx.out_dir)
    assert live is not None and ev["content"] == "" and ev["pubkey"] == live.pubkey
    assert ev["tags"] == [["e", pass_evt["id"]], ["venue", RIG]]
    assert sum(1 for row in _ledger(ctx, 1703) if row["id"] == ev["id"]) == 1
    if after is not None:
        assert matched[0]["_file"] > after
    return ev


def test_the_host_removing_a_consent_guest_signs_one_end_after_results(board):
    c, _ = board
    g, _parent_key, evt = _guest(c, consent=True, name="Ada", seed="ada")
    ctx = _ctx(c)
    earlier = pass_end.outbox_of(ctx).enqueue("highscore", {"player": "Ada"}).name
    assert c.post("/guest/end", json={"grant_id": g["grant_id"]}).status_code == 200
    _one_board_end(ctx, evt, after=earlier)
    assert len(_ledger(ctx, 1703)) == 1
    assert not ctx.player_signed_in("Ada")


def test_a_play_only_guest_the_host_removes_signs_nothing(board):
    c, _ = board
    g, _, _evt = _guest(c, consent=False, name="Cam", seed="cam")
    ctx = _ctx(c)
    assert c.post("/guest/end", json={"grant_id": g["grant_id"]}).status_code == 200
    assert _jobs(ctx, pass_end.JOB_END) == [] and _ledger(ctx, 1703) == []
    assert not _ctx(c).player_signed_in("Cam")


def test_a_resident_removing_a_home_pass_signs_one_end(board):
    c, _ = board
    g, _, evt = _home(c)
    ctx = _ctx(c)
    assert _ledger(ctx, 1703) == []
    assert _end_home(c, g).status_code == 200
    _one_board_end(ctx, evt)
    assert len(_ledger(ctx, 1703)) == 1


def test_an_expired_consent_pass_signs_nothing(board):
    c, _ = board
    g, _, evt = _guest(c, consent=True, name="Ada", seed="ada")
    ctx = _ctx(c)
    exp = int(next(t[1] for t in evt["tags"] if t[0] == "expiration"))
    assert ctx.guests.end(g["grant_id"], float(exp + 5)) is not None
    assert _ledger(ctx, 1703) == [] and _jobs(ctx, pass_end.JOB_END) == []


def test_a_silent_resident_renewal_signs_nothing(board):
    c, out = board
    npub = c.post("/identity/new", json={"player": "Ada"}).json()["npub"]
    assert c.post("/guest/open").status_code == 200
    ctx = _ctx(c)
    first = _resident_event(out, npub)
    assert _ledger(ctx, 1703) == []
    exp = int(next(t[1] for t in first["tags"] if t[0] == "expiration"))
    assert board_residents.ensure(
        str(out), RIG, exp - 30 * 86400 + 1, name_of=lambda _n, _s: "Ada") == [npub]
    renewed = _resident_event(out, npub)
    assert renewed["id"] != first["id"]
    assert _ledger(ctx, 1703) == [] and _jobs(ctx, pass_end.JOB_END) == []


def test_an_old_app_ending_a_consent_pass_makes_the_board_sign(board):
    c, _ = board
    g, parent, evt = _guest(c, consent=True, name="Ada", seed="ada")
    ctx = _ctx(c)
    # ONE event, posted twice: a second _end_event() call stamps its own created_at, and across a
    # second boundary that is a different event (CI, 0.12.0), not a replay.
    end = _end_event(parent, g["grant_id"])
    r = c.post("/api/guest/v1/end", json={"event": end})
    assert r.status_code == 200, r.text
    _one_board_end(ctx, evt)
    assert len(_ledger(ctx, 1703)) == 1
    again = c.post("/api/guest/v1/end", json={"event": end})
    assert again.status_code == 409 and again.json()["code"] == "replayed"
    assert len(_ledger(ctx, 1703)) == 1


def test_an_old_app_ending_a_play_only_pass_signs_no_1703(board):
    c, _ = board
    g, parent, _evt = _guest(c, consent=False, name="Cam", seed="cam")
    good = _end_event(parent, g["grant_id"])
    assert c.post("/api/guest/v1/end", json={"event": good}).status_code == 200
    ctx = _ctx(c)
    assert _ledger(ctx, 1703) == [] and _jobs(ctx, pass_end.JOB_END) == []
    assert not ctx.player_signed_in("Cam")
    replay = c.post("/api/guest/v1/end", json={"event": good})
    assert replay.status_code == 409 and replay.json()["code"] == "replayed"


def test_a_player_1703_is_taken_once_inside_120_seconds(board, monkeypatch):
    monkeypatch.setattr("trainer.routes.guest.time.time", lambda: float(NOW))
    c, _ = board
    g, parent, evt = _guest(c, consent=True, name="Ada", seed="ada", now=NOW - 395)
    ctx = _ctx(c)

    def post(created, who=parent):
        body = {"kind": 1703, "created_at": created, "content": "",
                "tags": [["e", evt["id"]], ["venue", RIG]]}
        return c.post("/api/guest/v1/end", json={"event": identity.sign_event(who, body)})

    wrong = post(NOW - 30, _parent("other"))
    assert wrong.status_code == 403 and wrong.json()["code"] == "wrong_signer"
    late = post(NOW - 121)
    assert late.status_code == 422 and late.json()["code"] == "stale"
    ahead = post(NOW + 121)
    assert ahead.status_code == 422 and ahead.json()["code"] == "stale"
    assert _ledger(ctx, 1703) == []
    ok = post(NOW - 120)
    assert ok.status_code == 200, ok.text
    (ev,) = _ledger(ctx, 1703)
    view = ocd_verify.check_pass_end(ev, evt)
    assert view.by == "player" and ev["pubkey"] == parent.pubkey_xonly.hex()
    (job,) = _jobs(ctx, pass_end.JOB_END)
    assert job["payload"]["end"]["id"] == ev["id"]
    assert not ctx.player_signed_in("Ada")
    assert post(NOW - 120).status_code == 409
    other = post(NOW - 60)
    assert other.status_code == 409 and other.json()["code"] == "replayed"
    assert len(_ledger(ctx, 1703)) == 1


def test_same_person_ends_the_replaced_resident_pass(board):
    c, out = board
    c.post("/identity/new", json={"player": "Alex"})
    c.post("/roster", json={"player": "Bea"})
    made_id = identity.load(str(out), "Bea")
    assert made_id is not None
    made = made_id.npub
    o, ch = _open_household(c)
    old = _resident_event(out, made)
    bea = _key("bea-own")
    assert c.post("/api/guest/v1/accept",
                  json={"nonce": o["nonce"], "event": _signed(bea, ch, consent=True, name="Bea",
                                                               permanent=True)}).status_code == 200
    alex = c.get("/guest/pending").json()["residents"][0]["npub"]
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                                  "approver": alex, "merge": True})
    assert r.status_code == 200, r.text
    ctx = _ctx(c)
    (ev,) = _ledger(ctx, 1703)
    view = ocd_verify.check_pass_end(ev, old)
    assert view.by == "board" and view.pass_id == old["id"]
    assert _jobs(ctx, pass_end.JOB_END)[0]["payload"]["end"]["id"] == ev["id"]


def test_free_this_name_ends_the_resident_pass(board):
    c, out = board
    npub = c.post("/identity/new", json={"player": "Ada"}).json()["npub"]
    assert c.post("/guest/open").status_code == 200
    old = _resident_event(out, npub)
    assert identity.forget(str(out), "Ada")
    ctx = _ctx(c)
    assert _ledger(ctx, 1703) == []
    r = c.post("/identity/free", json={"player": "Ada"})
    assert r.status_code == 200, r.text
    (ev,) = _ledger(ctx, 1703)
    assert ocd_verify.check_pass_end(ev, old).by == "board"
    assert len(_jobs(ctx, pass_end.JOB_END)) == 1


def test_forgetting_a_resident_key_ends_its_pass(board):
    c, out = board
    npub = c.post("/identity/new", json={"player": "Ada"}).json()["npub"]
    assert c.post("/guest/open").status_code == 200
    old = _resident_event(out, npub)
    r = c.post("/identity/forget", json={"player": "Ada"})
    assert r.status_code == 200, r.text
    ctx = _ctx(c)
    (ev,) = _ledger(ctx, 1703)
    assert ocd_verify.check_pass_end(ev, old).pass_id == old["id"]
    assert len(_jobs(ctx, pass_end.JOB_END)) == 1


def test_renew_ends_the_resident_pass_it_replaces(board):
    c, out = board
    npub = c.post("/identity/new", json={"player": "Ada"}).json()["npub"]
    assert c.post("/guest/open").status_code == 200
    who = identity.load(str(out), "Ada")
    old = _resident_event(out, npub)
    assert identity.forget(str(out), "Ada")
    ctx = _ctx(c)
    assert _ledger(ctx, 1703) == []
    o = c.post("/guest/open", json={"for": "Ada"})
    assert o.status_code == 200, o.text
    opened = o.json()
    ch = c.get("/api/guest/v1/challenge/%s" % opened["nonce"]).json()
    evt = _signed(who, ch, consent=True, name="Ada")
    assert c.post("/api/guest/v1/accept", json={"nonce": opened["nonce"], "event": evt}).status_code == 200
    r = c.post("/guest/confirm", json={"nonce": opened["nonce"], "host_key": opened["host_key"]})
    assert r.status_code == 200, r.text
    (ev,) = _ledger(ctx, 1703)
    assert ocd_verify.check_pass_end(ev, old).pass_id == old["id"]
    assert ev["tags"][0][1] != evt["id"]
    assert ctx.player_signed_in("Ada")
    assert len(_jobs(ctx, pass_end.JOB_END)) == 1


OTHER = "ab" * 32


def _arm(monkeypatch):
    """Record every kind-1703 ``RigKey.sign`` and still sign it."""
    real = rig_key.RigKey.sign
    seen = []

    def wrap(self, kind, tags, content, created_at):
        if kind == 1703:
            seen.append(tags)
        return real(self, kind, tags, content, created_at)

    monkeypatch.setattr(rig_key.RigKey, "sign", wrap)
    return seen


def _ids(seen):
    return [tags[0][1] for tags in seen]


def _live(ctx):
    key = rig_key.load(ctx.out_dir)
    assert key is not None
    return key


def _phone_pass(parent, key_pub, *, content, venue, created, exp):
    tags = gp.build_tags("12" * 16, "34" * 32, venue, exp, "Ada", "56" * 16)
    return identity.sign_event(parent, {
        "kind": gp.KIND_PASS, "created_at": created, "content": content, "tags": tags,
    })


def _set_content(out, grant_id, content, *, home=False):
    folder = "household" if home else "guests"
    path = out / folder / ("%s.json" % grant_id)
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["event"]["content"] = content
    path.write_text(json.dumps(rec), encoding="utf-8")


def _plant(out, npub, events):
    path = out / "residents" / board_residents.resident_name(npub)
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["earlier"] = events
    path.write_text(json.dumps(rec), encoding="utf-8")


def _foreign(pass_id, content):
    """A pass-shaped dict this K must not end. Not a signed event."""
    return {
        "id": pass_id, "pubkey": "cc" * 32, "created_at": 10, "kind": gp.KIND_PASS,
        "content": content, "tags": [["venue", RIG]], "sig": "11" * 64,
    }


def _player_end(parent, pass_id, created, *, content="", tags=None):
    body = {"kind": 1703, "created_at": created, "content": content,
            "tags": [["e", pass_id], ["venue", RIG]] if tags is None else tags}
    return identity.sign_event(parent, body)


def _hello(c):
    assert c.get("/api/control/v1/hello").status_code == 200
    return _ctx(c)


def test_attach_without_a_guest_store_does_nothing():
    ctx = SimpleNamespace()
    pass_end.attach(ctx)
    assert not hasattr(ctx, "on_pass_ended")


def test_outbox_of_uses_the_submitters_outbox(board, tmp_path):
    ctx = _ctx(board[0])
    box = Outbox(str(tmp_path / "foreign"))
    ctx.submitter.outbox = box
    assert pass_end.outbox_of(ctx) is box


def test_board_end_ignores_a_non_dict_and_a_missing_key(board):
    c, out = board
    ctx = _hello(c)
    assert pass_end.board_end(ctx, None, time.time()) is None
    assert pass_end.board_end(ctx, ["nope"], time.time()) is None
    key = _live(ctx)
    now = int(time.time())
    good = _phone_pass(
        _parent("k"), key.pubkey, content="ocd-consent:v1:" + key.pubkey,
        venue=RIG, created=now - 5, exp=now + 3600)
    os.replace(out / ".rig-key", out / ".rig-key-held")
    assert pass_end.board_end(ctx, good, now) is None
    assert _ledger(ctx, 1703) == []


def test_board_end_signs_neither_a_play_only_pass_nor_another_key(board, monkeypatch):
    c, _ = board
    ctx = _hello(c)
    key = _live(ctx)
    seen = _arm(monkeypatch)
    now = int(time.time())
    parent = _parent("direct")
    play = _phone_pass(parent, key.pubkey, content="", venue=RIG, created=now - 5, exp=now + 3600)
    other = _phone_pass(
        parent, key.pubkey, content="ocd-consent:v1:" + OTHER,
        venue=RIG, created=now - 5, exp=now + 3600)
    assert pass_end.board_end(ctx, play, now) is None
    assert pass_end.board_end(ctx, other, now) is None
    assert seen == [] and _ledger(ctx, 1703) == []


def test_board_end_refuses_another_venues_pass(board):
    c, _ = board
    ctx = _hello(c)
    key = _live(ctx)
    now = int(time.time())
    evt = _phone_pass(
        _parent("v"), key.pubkey, content="ocd-consent:v1:" + key.pubkey,
        venue="other-rig", created=now - 5, exp=now + 3600)
    assert pass_end.board_end(ctx, evt, now) is None
    assert _ledger(ctx, 1703) == []


def test_board_end_refuses_a_pass_id_that_is_not_64_hex(board, monkeypatch):
    c, _ = board
    ctx = _hello(c)
    key = _live(ctx)
    seen = _arm(monkeypatch)
    now = int(time.time())
    evt = dict(_phone_pass(
        _parent("id"), key.pubkey, content="ocd-consent:v1:" + key.pubkey,
        venue=RIG, created=now - 5, exp=now + 3600))
    evt["id"] = "abc"
    assert pass_end.board_end(ctx, evt, now) is None
    evt["id"] = 12
    assert pass_end.board_end(ctx, evt, now) is None
    assert seen == []


def test_a_pass_whose_tags_are_not_a_list_is_not_ended(board):
    c, _ = board
    ctx = _hello(c)
    key = _live(ctx)
    now = int(time.time())
    evt = dict(_phone_pass(
        _parent("tags"), key.pubkey, content="ocd-consent:v1:" + key.pubkey,
        venue=RIG, created=now - 5, exp=now + 3600))
    evt["tags"] = None
    assert pass_end.board_end(ctx, evt, now) is None
    assert pass_end._tag(None, "venue") is None
    assert _ledger(ctx, 1703) == []


def test_the_end_time_follows_a_pass_signed_later_than_now(board):
    assert pass_end._created({"created_at": 50}) == 50
    assert pass_end._created({"created_at": -5}) == 0
    assert pass_end._created({"created_at": "50"}) == 0
    assert pass_end._created({}) == 0
    c, _ = board
    ctx = _hello(c)
    key = _live(ctx)
    created = 1_700_000_100
    evt = _phone_pass(
        _parent("later"), key.pubkey, content="ocd-consent:v1:" + key.pubkey,
        venue=RIG, created=created, exp=created + 1000)
    got = pass_end.board_end(ctx, evt, float(created - 100))
    assert got is not None
    assert got["created_at"] == created


def test_a_pubkey_that_is_not_64_hex_is_not_an_npub():
    assert pass_end._npub_of({"pubkey": "ab" * 16}) is None
    assert pass_end._npub_of({}) is None


def test_a_retirement_tag_that_is_not_a_key_names_nothing():
    assert pass_end._named_key({"tags": [["p", "ab"]]}) is None
    assert pass_end._named_key({"tags": [["venue", RIG]]}) is None
    assert pass_end._named_key({}) is None


def test_removing_a_guest_signs_nothing_for_play_only_or_another_key(board, monkeypatch):
    c, out = board
    seen = _arm(monkeypatch)
    play, _, _evt = _guest(c, consent=False, name="Cam", seed="cam")
    other, _, _evt = _guest(c, consent=True, name="Dee", seed="dee")
    _set_content(out, other["grant_id"], "ocd-consent:v1:" + OTHER)
    assert c.post("/guest/end", json={"grant_id": play["grant_id"]}).status_code == 200
    assert c.post("/guest/end", json={"grant_id": other["grant_id"]}).status_code == 200
    assert seen == [] and _ledger(_ctx(c), 1703) == []


def test_removing_a_home_pass_signs_nothing_for_play_only_or_another_key(board, monkeypatch):
    c, out = board
    seen = _arm(monkeypatch)
    play, _, _evt = _home(c, name="Bea", seed="bea", consent=False)
    assert _end_home(c, play).status_code == 200
    other, _, _evt = _approve_home(c, name="Cara", seed="cara", consent=True)
    _set_content(out, other["grant_id"], "ocd-consent:v1:" + OTHER, home=True)
    assert _end_home(c, other).status_code == 200
    assert seen == [] and _ledger(_ctx(c), 1703) == []


def test_an_old_app_signs_nothing_for_play_only_or_another_key(board, monkeypatch):
    c, out = board
    seen = _arm(monkeypatch)
    play, play_key, _evt = _guest(c, consent=False, name="Cam", seed="cam")
    ended = _end_event(play_key, play["grant_id"])
    assert c.post("/api/guest/v1/end", json={"event": ended}).status_code == 200
    other, other_key, _evt = _guest(c, consent=True, name="Dee", seed="dee")
    _set_content(out, other["grant_id"], "ocd-consent:v1:" + OTHER)
    ended = _end_event(other_key, other["grant_id"])
    assert c.post("/api/guest/v1/end", json={"event": ended}).status_code == 200
    assert seen == [] and _ledger(_ctx(c), 1703) == []


def _resident_ready(c, out, player):
    npub = c.post("/identity/new", json={"player": player}).json()["npub"]
    assert c.post("/guest/open").status_code == 200
    old = _resident_event(out, npub)
    _plant(out, npub, [
        _foreign("aa" * 32, ""),
        _foreign("bb" * 32, "ocd-consent:v1:" + OTHER),
    ])
    return npub, old


def test_same_person_ends_only_the_resident_pass(board, monkeypatch):
    c, out = board
    c.post("/identity/new", json={"player": "Alex"})
    c.post("/roster", json={"player": "Bea"})
    made_id = identity.load(str(out), "Bea")
    assert made_id is not None
    o, ch = _open_household(c)
    old = _resident_event(out, made_id.npub)
    _plant(out, made_id.npub, [
        _foreign("aa" * 32, ""),
        _foreign("bb" * 32, "ocd-consent:v1:" + OTHER),
    ])
    seen = _arm(monkeypatch)
    bea = _key("bea-own")
    assert c.post("/api/guest/v1/accept", json={
        "nonce": o["nonce"],
        "event": _signed(bea, ch, consent=True, name="Bea", permanent=True),
    }).status_code == 200
    alex = c.get("/guest/pending").json()["residents"][0]["npub"]
    r = c.post("/guest/household/approve", json={
        "nonce": o["nonce"], "host_key": o["host_key"], "approver": alex, "merge": True})
    assert r.status_code == 200, r.text
    assert _ids(seen) == [old["id"]]


def test_free_this_name_ends_only_the_resident_pass(board, monkeypatch):
    c, out = board
    npub, old = _resident_ready(c, out, "Ada")
    assert identity.forget(str(out), "Ada")
    seen = _arm(monkeypatch)
    r = c.post("/identity/free", json={"player": "Ada"})
    assert r.status_code == 200, r.text
    assert _ids(seen) == [old["id"]]


def test_forgetting_a_key_ends_only_the_resident_pass(board, monkeypatch):
    c, out = board
    _npub, old = _resident_ready(c, out, "Ada")
    seen = _arm(monkeypatch)
    r = c.post("/identity/forget", json={"player": "Ada"})
    assert r.status_code == 200, r.text
    assert _ids(seen) == [old["id"]]


def test_renew_ends_only_the_resident_pass_it_replaces(board, monkeypatch):
    c, out = board
    npub, old = _resident_ready(c, out, "Ada")
    who = identity.load(str(out), "Ada")
    assert who is not None
    assert identity.forget(str(out), "Ada")
    seen = _arm(monkeypatch)
    o = c.post("/guest/open", json={"for": "Ada"})
    assert o.status_code == 200, o.text
    opened = o.json()
    ch = c.get("/api/guest/v1/challenge/%s" % opened["nonce"]).json()
    evt = _signed(who, ch, consent=True, name="Ada")
    assert c.post("/api/guest/v1/accept",
                  json={"nonce": opened["nonce"], "event": evt}).status_code == 200
    r = c.post("/guest/confirm", json={"nonce": opened["nonce"], "host_key": opened["host_key"]})
    assert r.status_code == 200, r.text
    assert _ids(seen) == [old["id"]]


def test_a_key_that_is_still_held_ends_nothing(board):
    c, out = board
    npub = c.post("/identity/new", json={"player": "Ada"}).json()["npub"]
    assert c.post("/guest/open").status_code == 200
    ctx = _ctx(c)
    assert pass_end.end_if_key_gone(ctx, npub, time.time()) == []
    src = Path(identity.key_path(str(out), "Ada"))
    kept = src.with_name("ada-kept.nsec")
    kept.write_bytes(src.read_bytes())
    os.chmod(kept, 0o600)
    assert identity.forget(str(out), "Ada")
    assert pass_end.end_if_key_gone(ctx, npub, time.time()) == []
    assert _ledger(ctx, 1703) == []


def test_end_for_an_empty_name_signs_nothing(board, monkeypatch):
    c, out = board
    g, _parent_key, _evt = _guest(c, consent=True, name="Ada", seed="ada")
    path = out / "guests" / ("%s.json" % g["grant_id"])
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["event"].pop("pubkey")
    path.write_text(json.dumps(rec), encoding="utf-8")
    ctx = _ctx(c)
    seen = _arm(monkeypatch)
    assert pass_end.end_for_npub(ctx, None, time.time()) == []
    assert pass_end.end_for_npub(ctx, "", time.time()) == []
    assert seen == []


def test_a_player_end_without_the_guest_store_is_refused(board):
    c, _ = board
    ctx = _ctx(c)
    evt = _player_end(_parent("ada"), "ab" * 32, int(time.time()))
    bare = SimpleNamespace(guests=None, stats=ctx.stats, out_dir=ctx.out_dir, rig_id=RIG)
    with pytest.raises(pass_end.PassEndError) as caught:
        pass_end.accept_player_end(bare, evt, time.time())
    assert caught.value.code == "bad_event"
    with pytest.raises(pass_end.PassEndError) as caught:
        pass_end.accept_player_end(ctx, ["nope"], time.time())
    assert caught.value.code == "bad_event"


def test_a_player_end_with_content_is_refused(board):
    c, _ = board
    evt = _player_end(_parent("ada"), "ab" * 32, int(time.time()), content="no")
    with pytest.raises(pass_end.PassEndError) as caught:
        pass_end.accept_player_end(_ctx(c), evt, time.time())
    assert caught.value.code == "bad_event"


def test_a_player_end_without_a_pass_tag_is_refused(board):
    c, _ = board
    evt = _player_end(_parent("ada"), "ab" * 32, int(time.time()), tags=[["venue", RIG]])
    with pytest.raises(pass_end.PassEndError) as caught:
        pass_end.accept_player_end(_ctx(c), evt, time.time())
    assert caught.value.code == "bad_event"


def test_a_player_end_for_an_unknown_pass_is_refused(board):
    c, _ = board
    evt = _player_end(_parent("ada"), "ab" * 32, int(time.time()))
    with pytest.raises(pass_end.PassEndError) as caught:
        pass_end.accept_player_end(_ctx(c), evt, time.time())
    assert caught.value.code == "unknown_pass"


def test_a_player_end_whose_stored_pass_is_not_a_dict_is_refused(board, monkeypatch):
    c, _ = board
    _g, parent, evt = _guest(c, consent=True, name="Ada", seed="ada")
    ctx = _ctx(c)
    monkeypatch.setattr(ctx.guests, "event", lambda _grant: "nope")
    end = _player_end(parent, evt["id"], int(time.time()))
    with pytest.raises(pass_end.PassEndError) as caught:
        pass_end.accept_player_end(ctx, end, time.time())
    assert caught.value.code == "unknown_pass"
    assert ctx.player_signed_in("Ada")


def test_a_player_end_without_a_stats_store_is_refused(board):
    c, _ = board
    _g, parent, evt = _guest(c, consent=True, name="Ada", seed="ada")
    ctx = _ctx(c)
    ctx.stats = None
    end = _player_end(parent, evt["id"], int(time.time()))
    with pytest.raises(pass_end.PassEndError) as caught:
        pass_end.accept_player_end(ctx, end, time.time())
    assert caught.value.code == "bad_event"
    assert ctx.player_signed_in("Ada")


def test_a_remembered_end_id_is_not_queued_or_used(board):
    c, _ = board
    _g, parent, evt = _guest(c, consent=True, name="Ada", seed="ada")
    ctx = _ctx(c)
    now = time.time()
    end = _player_end(parent, evt["id"], int(now))
    assert ctx.guests.remember_end(end["id"], now) is False
    with pytest.raises(pass_end.PassEndError) as caught:
        pass_end.accept_player_end(ctx, end, now)
    assert caught.value.code == "replayed"
    assert ctx.player_signed_in("Ada")
    assert _jobs(ctx, pass_end.JOB_END) == []


def test_an_unstored_insert_is_not_queued_or_used(board, monkeypatch):
    c, _ = board
    _g, parent, evt = _guest(c, consent=True, name="Ada", seed="ada")
    ctx = _ctx(c)
    monkeypatch.setattr(ctx.stats, "add_signed_event", lambda *args, **kwargs: False)
    end = _player_end(parent, evt["id"], int(time.time()))
    with pytest.raises(pass_end.PassEndError) as caught:
        pass_end.accept_player_end(ctx, end, time.time())
    assert caught.value.code == "replayed"
    assert ctx.player_signed_in("Ada")
    assert _jobs(ctx, pass_end.JOB_END) == []


def test_the_same_end_is_queued_once(board):
    c, _ = board
    ctx = _ctx(c)
    ev = {"id": "ab" * 32, "kind": 1703}
    pass_end._queue(ctx, pass_end.JOB_END, "end", ev)
    pass_end._queue(ctx, pass_end.JOB_END, "end", ev)
    jobs = _jobs(ctx, pass_end.JOB_END)
    assert len(jobs) == 1
    assert jobs[0]["payload"]["end"]["id"] == ev["id"]


def test_resident_events_without_a_directory_are_empty():
    assert pass_end._resident_events(SimpleNamespace(out_dir=None), None) == []


def test_board_end_without_a_ledger_signs_nothing(board):
    c, _ = board
    ctx = _hello(c)
    key = _live(ctx)
    now = int(time.time())
    evt = _phone_pass(
        _parent("ledger"), key.pubkey, content="ocd-consent:v1:" + key.pubkey,
        venue=RIG, created=now - 5, exp=now + 3600)
    ctx.stats = SimpleNamespace()
    assert pass_end.board_end(ctx, evt, now) is None


def test_board_end_without_a_directory_is_refused():
    ctx = SimpleNamespace(out_dir=None, rig_id=RIG)
    with pytest.raises(pass_end.PassEndError) as caught:
        pass_end.board_end(ctx, {"content": ""}, time.time())
    assert caught.value.code == "no_key"
