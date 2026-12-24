"""A damaged admins.json must not open the board.

The file exists and cannot be read, is not JSON, is not an object, or has no
admins list: the board treats itself as protected until the reset on the Pi.
A missing file is still an open board that has never been settled.
"""
import json
import os

import pytest
from fastapi.testclient import TestClient

from trainer import admin_reset, identity
from trainer.admins import Admins
from trainer.server import create_app
from trainer.tests.damaged_admins import DAMAGED_TEXT
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

A = "/api/admin/v1"
PIN = "2580"
SENTENCE = "The admins file is damaged. On the Pi run: sudo ocd-core admin-reset --clear"


def _app(out):
    return create_app(str(out), capture_fn=_frames, ts_fn=lambda: "1", submitter=_ClaimSub(),
                      telemetry_start=False, rig_id="seat-n1")


def _write_damaged(out, text):
    (out / "admins.json").write_text(text)


def _events(c):
    path = c.app.state.ctx.elog_path
    if not os.path.exists(path):
        return []
    return [json.loads(line) for line in open(path) if line.strip()]


@pytest.fixture
def open_then_damage(tmp_path):
    """A board that started, then its admins file was damaged."""
    c = TestClient(_app(tmp_path))
    assert c.post("/identity/new", json={"player": "tester"}).status_code == 200
    return c, tmp_path


@pytest.mark.parametrize("label,text", DAMAGED_TEXT)
def test_each_damaged_shape_protects_the_board(tmp_path, label, text):
    _write_damaged(tmp_path, text)
    store = Admins(str(tmp_path))
    assert store.damaged() is True, label
    assert store.protected() is True, label
    assert store.check_pin("npub1anything", PIN)[0] != "ok"


def test_an_unreadable_file_is_damaged(tmp_path):
    (tmp_path / "admins.json").mkdir()
    store = Admins(str(tmp_path))
    assert store.damaged() is True
    assert store.protected() is True


def test_a_missing_file_is_an_open_never_settled_board(tmp_path):
    store = Admins(str(tmp_path))
    assert store.exists() is False
    assert store.damaged() is False
    assert store.protected() is False


def test_a_symlink_loop_is_a_damaged_store(tmp_path):
    path = tmp_path / "admins.json"
    path.symlink_to(path)
    store = Admins(str(tmp_path))
    assert store.damaged() is True
    assert store.protected() is True
    assert store.exists() is True


def test_a_stat_permission_error_is_a_damaged_store(tmp_path, monkeypatch):
    (tmp_path / "admins.json").write_text("{}")
    real = os.stat

    def boom(path, *a, **k):
        if str(path).endswith("admins.json"):
            raise PermissionError("denied")
        return real(path, *a, **k)

    monkeypatch.setattr(os, "stat", boom)
    store = Admins(str(tmp_path))
    assert store.damaged() is True
    assert store.protected() is True


def test_an_unreadable_store_recovers_when_the_file_can_be_read_again(tmp_path, monkeypatch):
    body = {"v": 1, "owner": None, "admins": []}
    (tmp_path / "admins.json").write_text(json.dumps(body))
    real = os.stat
    blocked = {"on": True}

    def maybe(path, *a, **k):
        if blocked["on"] and str(path).endswith("admins.json"):
            raise PermissionError("denied")
        return real(path, *a, **k)

    monkeypatch.setattr(os, "stat", maybe)
    store = Admins(str(tmp_path))
    assert store.damaged() is True
    blocked["on"] = False
    assert store.damaged() is False
    assert store.protected() is False


def test_a_damaged_unreadable_store_is_not_replaced(tmp_path, monkeypatch):
    path = tmp_path / "admins.json"
    path.write_text('{"v": 1, "owner": null, "admins": []}')
    before = path.read_text()
    real = os.stat

    def boom(p, *a, **k):
        if str(p).endswith("admins.json"):
            raise PermissionError("denied")
        return real(p, *a, **k)

    monkeypatch.setattr(os, "stat", boom)
    store = Admins(str(tmp_path))
    from trainer.admins import DamagedStore
    with pytest.raises(DamagedStore):
        store.write_initial(None, None, None)
    monkeypatch.setattr(os, "stat", real)
    assert path.read_text() == before


def test_a_wrong_pin_try_does_not_count_toward_the_lockout(tmp_path):
    _write_damaged(tmp_path, "{not json")
    store = Admins(str(tmp_path))
    for _ in range(6):
        result, _wait = store.check_pin("npub1anything", "0000")
        assert result != "wait"
        assert result != "ok"
    fails = tmp_path / "admins.fails.json"
    assert not fails.exists() or json.loads(fails.read_text()) == {}


def test_a_gated_route_refuses_with_the_damaged_code(open_then_damage):
    c, out = open_then_damage
    _write_damaged(out, "{not json")
    r = c.post("/calibrate", json={})
    assert r.status_code == 409, r.text
    body = r.json()
    assert body["code"] == "admin_store_damaged"
    assert body["detail"] == SENTENCE


def test_unlock_claim_and_power_refuse_a_damaged_store(open_then_damage):
    c, out = open_then_damage
    owner = _npub_of(out, "tester")
    _write_damaged(out, "{not json")
    for path, body in (
        (A + "/unlock", {"npub": owner, "pin": PIN}),
        (A + "/claim", {"npub": owner}),
    ):
        r = c.post(path, json=body)
        assert r.status_code == 409, (path, r.text)
        assert r.json()["code"] == "admin_store_damaged", (path, r.json())
        assert r.json()["detail"] == SENTENCE
    local = TestClient(c.app, client=("127.0.0.1", 50000))
    for path, body in (
        (A + "/power-check", {}),
        (A + "/power-pin", {"pin": PIN}),
    ):
        r = local.post(path, json=body)
        assert r.status_code == 409, (path, r.text)
        assert r.json()["code"] == "admin_store_damaged", (path, r.json())
        assert r.json()["detail"] == SENTENCE


def test_the_admin_state_route_reports_the_damage(open_then_damage):
    c, out = open_then_damage
    _write_damaged(out, "[]")
    s = c.get(A + "/state").json()
    assert s["damaged"] is True
    assert s["protected"] is True
    assert s["damaged_detail"] == SENTENCE


def test_the_board_still_plays(open_then_damage):
    c, out = open_then_damage
    before = (out / "admins.json").read_text()
    _write_damaged(out, "{not json")
    r = c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})
    assert r.status_code == 200, r.text
    assert (out / "admins.json").read_text() == "{not json"
    assert before != "{not json"


def test_the_trainer_does_not_rewrite_the_damaged_file(open_then_damage):
    c, out = open_then_damage
    owner = _npub_of(out, "tester")
    _write_damaged(out, '{"v": 1}')
    snap = (out / "admins.json").read_text()
    # settle already ran; a later write (PIN, dismiss, lock, copy) must leave the bytes
    assert c.post(A + "/pin", json={"npub": owner, "pin": PIN}).status_code == 409
    assert c.post(A + "/dismiss", json={"what": "pin"}).json().get("code") == "admin_store_damaged"
    assert c.post(A + "/lock_on_play", json={"on": True}).json().get("code") == "admin_store_damaged"
    assert c.post(A + "/copy/from", json={"address": "192.168.0.10:8788", "code": "ABCDEFGHJKMN"}).json().get("code") == "admin_store_damaged"
    assert (out / "admins.json").read_text() == snap


def test_starting_on_a_damaged_file_does_not_settle_over_it(tmp_path):
    _write_damaged(tmp_path, "{not json")
    c = TestClient(_app(tmp_path))
    assert c.get("/status").status_code == 200
    assert (tmp_path / "admins.json").read_text() == "{not json"
    events = [e for e in _events(c) if e.get("type") == "admin_store_damaged"]
    assert len(events) == 1
    blob = json.dumps(events[0])
    assert "{not json" not in blob
    assert "admins.json" not in blob or "content" not in blob


def test_reset_show_says_the_file_is_damaged(tmp_path, capsys):
    _write_damaged(tmp_path, "{not json")
    code = admin_reset.main(["--out-dir", str(tmp_path), "--rig-id", "seat-n1", "--show"])
    text = capsys.readouterr().out
    assert code == 0
    assert "damaged" in text.lower()
    assert (tmp_path / "admins.json").read_text() == "{not json"


def test_reset_clear_writes_a_fresh_open_store(tmp_path, capsys):
    _write_damaged(tmp_path, "{not json")
    code = admin_reset.main(["--out-dir", str(tmp_path), "--rig-id", "seat-n1", "--clear"])
    assert code == 0
    body = json.loads((tmp_path / "admins.json").read_text())
    assert body["admins"] == []
    assert body["owner"] is None
    store = Admins(str(tmp_path))
    assert store.damaged() is False
    assert store.protected() is False


def test_reset_clear_pins_and_owner_refuse_a_damaged_file(tmp_path, capsys):
    _write_damaged(tmp_path, "[]")
    for args in (["--clear-pins"], ["--owner", "tester"]):
        code = admin_reset.main(["--out-dir", str(tmp_path), "--rig-id", "seat-n1", *args])
        text = capsys.readouterr().out
        assert code != 0
        assert "damaged" in text.lower()
        assert "--clear" in text
        assert (tmp_path / "admins.json").read_text() == "[]"


def test_the_running_trainer_picks_up_the_cleared_file(open_then_damage):
    c, out = open_then_damage
    _write_damaged(out, "{not json")
    assert c.post("/calibrate", json={}).json()["code"] == "admin_store_damaged"
    admin_reset.main(["--out-dir", str(out), "--rig-id", "seat-n1", "--clear"])
    r = c.post("/visit/new", json={})
    assert r.status_code != 409 or r.json().get("code") != "admin_store_damaged"
    s = c.get(A + "/state").json()
    assert s.get("damaged") is not True
    assert s["protected"] is False
