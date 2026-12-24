"""Offline PIN checks do constant work, count per device, and share the trainer's fails file."""
import json

from ocd_dartswitch import switch
from trainer import admins as adm
from trainer.tests.stored_pin import holds_pin

PIN_A = "2580"
PIN_B = "864209"
WRONG = "1357"
DEV_A = "192.168.1.10"
DEV_B = "192.168.1.11"


def _two(tmp_path):
    store = adm.Admins(str(tmp_path))
    store.write_initial("npub1owner", "Owner", "first_id")
    store.set_pin("npub1owner", PIN_A)
    store.add_admin("npub1second", "Two", None)
    store.set_pin("npub1second", PIN_B)
    return str(tmp_path / adm.FILE)


def test_offline_verify_count_is_the_same_for_wrong_first_and_last(tmp_path, monkeypatch):
    path = _two(tmp_path)
    calls = {"n": 0}
    real = switch._verify_scrypt

    def counted(pin, verifier):
        calls["n"] += 1
        return real(pin, verifier)

    monkeypatch.setattr(switch, "_verify_scrypt", counted)
    calls["n"] = 0
    assert switch._check_pin_offline(path, WRONG, device=DEV_A)[0] == "wrong"
    n_wrong = calls["n"]
    calls["n"] = 0
    assert switch._check_pin_offline(path, PIN_A, device=DEV_A)[0] == "ok"
    n_first = calls["n"]
    calls["n"] = 0
    assert switch._check_pin_offline(path, PIN_B, device=DEV_A)[0] == "ok"
    n_last = calls["n"]
    assert n_wrong == n_first == n_last == 2


def test_offline_locked_out_does_no_verify(tmp_path, monkeypatch):
    path = _two(tmp_path)
    t = 2000.0
    for _ in range(5):
        switch._check_pin_offline(path, WRONG, now=t, device=DEV_A)
    calls = {"n": 0}
    real = switch._verify_scrypt

    def counted(pin, verifier):
        calls["n"] += 1
        return real(pin, verifier)

    monkeypatch.setattr(switch, "_verify_scrypt", counted)
    verdict, wait = switch._check_pin_offline(path, WRONG, now=t, device=DEV_A)
    assert verdict == "wait" and wait > 0
    assert calls["n"] == 0


def test_offline_device_a_does_not_lock_device_b(tmp_path):
    path = _two(tmp_path)
    t = 3000.0
    for _ in range(5):
        switch._check_pin_offline(path, WRONG, now=t, device=DEV_A)
    assert switch._check_pin_offline(path, WRONG, now=t, device=DEV_A)[0] == "wait"
    assert switch._check_pin_offline(path, WRONG, now=t, device=DEV_B)[0] == "wrong"


def test_offline_agrees_with_the_trainer_on_the_same_file(tmp_path):
    store = adm.Admins(str(tmp_path))
    store.write_initial("npub1owner", "Owner", "first_id")
    store.set_pin("npub1owner", PIN_A)
    path = str(tmp_path / adm.FILE)
    for _ in range(5):
        assert store.check_pin("npub1owner", WRONG, device=DEV_A)[0] in ("wrong", "wait")
    assert store.check_pin("npub1owner", WRONG, device=DEV_A)[0] == "wait"
    assert switch._check_pin_offline(path, WRONG, device=DEV_A)[0] == "wait"
    assert switch._check_pin_offline(path, WRONG, device=DEV_B)[0] == "wrong"
    raw = json.loads((tmp_path / "admins.fails.json").read_text())
    assert not holds_pin(json.dumps(raw), PIN_A, WRONG)


def test_offline_reads_an_old_format_fails_file(tmp_path):
    path = _two(tmp_path)
    (tmp_path / "admins.fails.json").write_text(json.dumps({
        "npub1owner": [5, 9_999_999_999.0],
        "npub1second": [5, 9_999_999_999.0],
    }))
    assert switch._check_pin_offline(path, WRONG, now=1000.0, device=DEV_A)[0] == "wait"
    assert switch._check_pin_offline(path, WRONG, now=1000.0, device=DEV_B)[0] == "wait"


def test_power_pin_forwards_the_peer_address():
    seen = []

    def power_pin(pin, client=None):
        seen.append((pin, client))
        return ("wrong", 0)

    code, _ctype, out = switch.route(
        "POST", "/api/power", b'{"action":"shutdown","pin":"1357"}',
        {"pin_protected": lambda: True, "power_pin": power_pin},
        content_type="application/json",
        headers={"host": "127.0.0.1"},
        client=DEV_A)
    assert code == 403
    assert seen == [("1357", DEV_A)]
    assert b"1357" not in out


def test_offline_locked_admin_pin_is_not_an_oracle(tmp_path, monkeypatch):
    path = _two(tmp_path)
    store = adm.Admins(str(tmp_path))
    for _ in range(5):
        store.check_pin("npub1owner", WRONG, device=DEV_A)
    assert store.check_pin("npub1owner", WRONG, device=DEV_A)[0] == "wait"

    seen = []
    real = switch._verify_scrypt

    def counted(pin, verifier):
        seen.append(verifier)
        return real(pin, verifier)

    monkeypatch.setattr(switch, "_verify_scrypt", counted)
    owner_pin = None
    import json
    body = json.loads((tmp_path / adm.FILE).read_text())
    for row in body["admins"]:
        if row["npub"] == "npub1owner":
            owner_pin = row["pin"]
    right, _ = switch._check_pin_offline(path, PIN_A, device=DEV_A)
    wrong, _ = switch._check_pin_offline(path, WRONG, device=DEV_A)
    assert right == wrong
    assert right == "wrong"
    assert owner_pin not in seen
    assert switch._check_pin_offline(path, PIN_B, device=DEV_A)[0] == "ok"


def test_a_pin_or_host_with_a_final_line_break_does_not_pass_the_form_check():
    assert switch._PIN_RX.fullmatch("1234") is not None
    for bad in ("1234\n", "123", "1234567", "12a4", ""):
        assert switch._PIN_RX.fullmatch(bad) is None, bad
    assert switch._LABEL_RX.fullmatch("board-a") is not None
    assert switch._LABEL_RX.fullmatch("board-a\n") is None
