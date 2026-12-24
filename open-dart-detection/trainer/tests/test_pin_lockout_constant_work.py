"""A PIN guess does the same scrypt work whichever admin it matches, and none while locked out."""
from trainer import admins as adm
from trainer.admins import Admins

PIN_A = "2580"
PIN_B = "864209"
WRONG = "1357"
NPUB_A = "npub1lockoutfirstadmin"
NPUB_B = "npub1lockoutlastadminx"


def _two(tmp_path):
    a = Admins(str(tmp_path))
    a.add_admin(NPUB_A, "ann", None)
    a.add_admin(NPUB_B, "bob", None)
    a.set_pin(NPUB_A, PIN_A)
    a.set_pin(NPUB_B, PIN_B)
    return a


def _count_verify(monkeypatch):
    calls = {"n": 0}
    real = adm._verify

    def counted(pin, verifier):
        calls["n"] += 1
        return real(pin, verifier)

    monkeypatch.setattr(adm, "_verify", counted)
    return calls


def test_check_pin_any_verifies_every_admin_for_wrong_first_and_last(tmp_path, monkeypatch):
    a = _two(tmp_path)
    calls = _count_verify(monkeypatch)

    calls["n"] = 0
    assert a.check_pin_any(WRONG)[0] == "wrong"
    n_wrong = calls["n"]

    calls["n"] = 0
    assert a.check_pin_any(PIN_A)[0] == "ok"
    n_first = calls["n"]

    calls["n"] = 0
    assert a.check_pin_any(PIN_B)[0] == "ok"
    n_last = calls["n"]

    assert n_wrong == n_first == n_last == 2
    assert n_wrong > 0


def test_check_pin_any_does_no_verify_while_locked_out(tmp_path, monkeypatch):
    now = [1000.0]
    a = Admins(str(tmp_path), clock=lambda: now[0])
    a.add_admin(NPUB_A, "ann", None)
    a.add_admin(NPUB_B, "bob", None)
    a.set_pin(NPUB_A, PIN_A)
    a.set_pin(NPUB_B, PIN_B)
    for _ in range(5):
        a.check_pin_any(WRONG)
    calls = _count_verify(monkeypatch)
    result, wait = a.check_pin_any(WRONG)
    assert result == "wait" and wait > 0
    assert calls["n"] == 0
    result, wait = a.check_pin_any(PIN_A)
    assert result == "wait" and wait > 0
    assert calls["n"] == 0


def test_a_locked_admins_pin_is_not_an_oracle_when_another_admin_is_open(tmp_path, monkeypatch):
    a = _two(tmp_path)
    device = "192.0.2.10"
    for _ in range(5):
        a.check_pin(NPUB_A, WRONG, device=device)
    assert a.check_pin(NPUB_A, WRONG, device=device)[0] == "wait"
    assert a.check_pin(NPUB_B, WRONG, device=device)[0] == "wrong"

    seen = []
    real = adm._verify

    def counted(pin, verifier):
        seen.append(verifier)
        return real(pin, verifier)

    monkeypatch.setattr(adm, "_verify", counted)
    a_row = next(r for r in a._body["admins"] if r["npub"] == NPUB_A)
    right, _ = a.check_pin_any(PIN_A, device=device)
    wrong, _ = a.check_pin_any(WRONG, device=device)
    assert right == wrong
    assert right == "wrong"
    assert a_row["pin"] not in seen
    assert a.check_pin_any(PIN_B, device=device)[0] == "ok"
