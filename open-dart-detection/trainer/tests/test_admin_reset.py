"""`sudo ocd-core admin-reset` on the Pi."""
import json
import os

import pytest
from fastapi.testclient import TestClient

from trainer import admin_reset, identity
from trainer.server import create_app
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

A = "/api/admin/v1"


def _app(out):
    return create_app(str(out), capture_fn=_frames, ts_fn=lambda: "1", submitter=_ClaimSub(),
                      telemetry_start=False, rig_id="seat-n1")


def _approve(c, r):
    if r.status_code == 409 and r.json().get("code") == "resident_approval":
        b = r.json()
        r = c.post("/identity/approve", json={"pending_id": b["pending_id"], "approver": b["residents"][0]["npub"]})
    assert r.status_code == 200, r.text
    return r


@pytest.fixture
def board(tmp_path):
    """tester owns the board with a PIN; tester2 is an admin with one too."""
    c = TestClient(_app(tmp_path))
    _approve(c, c.post("/identity/new", json={"player": "tester"}))
    _approve(c, c.post("/identity/new", json={"player": "tester2"}))
    owner, second = _npub_of(tmp_path, "tester"), _npub_of(tmp_path, "tester2")
    c.post(A + "/pin", json={"npub": owner, "pin": "2580"})
    h = {"X-OCD-Admin": c.post(A + "/unlock", json={"npub": owner, "pin": "2580"}).json()["token"]}
    c.post(A + "/admins/add", json={"npub": second}, headers=h)
    c.post(A + "/pin", json={"npub": second, "pin": "13579"}, headers=h)
    return c, owner, second, tmp_path


def _snapshot(out):
    return sorted((str(p.relative_to(out)), p.stat().st_size, p.stat().st_mtime_ns)
                  for p in out.rglob("*") if p.is_file())


def _run(out, *args, capsys):
    code = admin_reset.main(["--out-dir", str(out), "--rig-id", "seat-n1", *args])
    return code, capsys.readouterr().out


def test_show_names_owner_admins_and_who_has_a_pin_never_a_hash(board, capsys):
    _c, _owner, _second, out = board
    before = (out / "admins.json").read_text()
    snap = _snapshot(out)
    code, text = _run(out, "--show", capsys=capsys)
    assert _snapshot(out) == snap                       # --show writes nothing anywhere
    assert code == 0
    assert "Owner: tester" in text
    assert "tester2" in text and "PIN set" in text
    salt = json.loads(before)["admins"][0]["pin"]["salt"]
    for secret in (salt, "scrypt", "hash"):
        assert secret not in text
    assert (out / "admins.json").read_text() == before
    assert not (out / admin_reset.adm.RESET_MARKER).exists()


def test_show_on_a_folder_from_before_v1_dry_runs_the_owner_rule(tmp_path, capsys):
    c = TestClient(_app(tmp_path))
    _approve(c, c.post("/identity/new", json={"player": "tester"}))
    os.unlink(tmp_path / "admins.json")
    snap = _snapshot(tmp_path)
    code, text = _run(tmp_path, "--show", capsys=capsys)
    assert _snapshot(tmp_path) == snap
    assert code == 0
    assert "No admins.json yet" in text and "would pick tester" in text
    assert not (tmp_path / "admins.json").exists()


def test_show_with_nobody_living_here(tmp_path, capsys):
    TestClient(_app(tmp_path))
    os.unlink(tmp_path / "admins.json")
    code, text = _run(tmp_path, "--show", capsys=capsys)
    assert code == 0 and "no owner" in text.lower()
    assert not (tmp_path / "admins.json").exists()


def test_clear_pins_opens_the_board_and_the_trainer_sees_it(board, capsys):
    c, _owner, _second, out = board
    code, _text = _run(out, "--clear-pins", capsys=capsys)
    assert code == 0
    s = c.get(A + "/state").json()                    # the running trainer, no restart
    assert s["protected"] is False and len(s["admins"]) == 2
    assert {"id": "reset", "text": "Admins were reset on the Pi."} in s["lines"]
    c.post(A + "/dismiss", json={"what": "reset"})
    assert all(x["id"] != "reset" for x in c.get(A + "/state").json()["lines"])


def test_owner_by_name_or_npub(board, capsys):
    c, _owner, second, out = board
    assert _run(out, "--owner", "tester2", capsys=capsys)[0] == 0
    s = c.get(A + "/state").json()
    assert s["owner"]["npub"] == second and s["owner"]["how"] == "admin_reset"
    assert _run(out, "--owner", _npub_of(out, "tester"), capsys=capsys)[0] == 0
    assert c.get(A + "/state").json()["owner"]["npub"] == _npub_of(out, "tester")
    code, text = _run(out, "--owner", "nobody", capsys=capsys)
    assert code == 2 and "No player" in text


def test_clear_removes_owner_and_admins(board, capsys):
    c, _owner, _second, out = board
    assert _run(out, "--clear", capsys=capsys)[0] == 0
    s = c.get(A + "/state").json()
    assert s["owner"] is None and s["admins"] == [] and s["protected"] is False
    # an open board with no owner: the next Player ID added is the owner
    _approve(c, c.post("/identity/new", json={"player": "tester3"}))
    assert c.get(A + "/state").json()["owner"]["npub"] == _npub_of(out, "tester3")


def test_one_action_at_a_time(tmp_path, capsys):
    with pytest.raises(SystemExit):
        admin_reset.main(["--out-dir", str(tmp_path), "--show", "--clear"])


def test_rig_id_auto_resolves_to_the_stored_board_id(tmp_path):
    """`--rig-id auto` is the default install's placeholder, not the board's id."""
    (tmp_path / ".rig-id-restored").write_text("seat-n1\n")
    assert admin_reset._rig_id(str(tmp_path), "auto") == "seat-n1"
    assert admin_reset._rig_id(str(tmp_path), "rig") == "seat-n1"
    assert admin_reset._rig_id(str(tmp_path), "autodarts-pi") == "seat-n1"
    assert admin_reset._rig_id(str(tmp_path), "") == "seat-n1"


def test_show_lists_a_household_resident_when_rig_id_is_auto(tmp_path, capsys):
    """A household pass counts only on its venue: resolving `auto` is what lets --show see it."""
    from trainer.tests.test_household import _member, _resident

    (tmp_path / ".rig-id-restored").write_text("seat-n1\n")
    c = TestClient(_app(tmp_path))
    _resident(c, "Alex")
    _member(c, "Bea")
    for path in (tmp_path / "identities").glob("*.nsec"):
        path.unlink()
    os.unlink(tmp_path / "admins.json")
    code = admin_reset.main(["--out-dir", str(tmp_path), "--rig-id", "auto", "--show"])
    text = capsys.readouterr().out
    assert code == 0
    assert "Bea" in text
    assert "would pick Bea" in text
