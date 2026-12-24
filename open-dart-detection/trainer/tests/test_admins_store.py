"""The admin store: admins.json, the PIN, wrong tries, tokens."""
import json
import os
import stat

import pytest

from trainer import admins as adm
from trainer.tests.stored_pin import holds_pin


class Clock:
    def __init__(self, t=1_765_400_000.0):
        self.t = t

    def __call__(self):
        return self.t


def _store(tmp_path, clock=None):
    return adm.Admins(str(tmp_path), clock=clock or Clock())


def _two(tmp_path, clock=None):
    a = _store(tmp_path, clock)
    a.write_initial("npub1owner", "tester", "first_id")
    a.add_admin("npub1second", "tester2", by="npub1owner")
    return a


def test_the_file_is_written_atomically_with_mode_0600(tmp_path):
    a = _store(tmp_path)
    assert not a.exists()
    a.write_initial("npub1owner", "tester", "update")
    p = tmp_path / "admins.json"
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    body = json.loads(p.read_text())
    assert body["v"] == 1
    assert body["owner"]["npub"] == "npub1owner" and body["owner"]["how"] == "update"
    assert body["admins"][0]["npub"] == "npub1owner" and body["admins"][0]["pin"] is None
    assert body["lock_on_play"] is False
    a.set_pin("npub1owner", "2580")
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600


def test_no_owner_is_a_file_too(tmp_path):
    a = _store(tmp_path)
    a.write_initial(None, None, None)
    assert a.exists() and a.owner() is None and a.admins() == []


def test_apply_copy_refuses_a_repeated_npub(tmp_path):
    a = _two(tmp_path)
    before = (tmp_path / "admins.json").read_text()
    with pytest.raises(ValueError):
        a.apply_copy({"owner": {"npub": "npub1owner"},
                      "admins": [{"npub": "npub1owner", "name": "tester", "since": 1, "pin": None},
                                 {"npub": "npub1owner", "name": "again", "since": 2, "pin": None}],
                      "lock_on_play": False}, "peer")
    assert (tmp_path / "admins.json").read_text() == before


def test_a_crash_between_temp_and_replace_leaves_the_old_file(tmp_path, monkeypatch):
    a = _two(tmp_path)
    before = (tmp_path / "admins.json").read_text()

    def boom(*_a, **_k):
        raise OSError("power cut")
    monkeypatch.setattr(adm.os, "replace", boom)
    with pytest.raises(OSError):
        a.set_pin("npub1owner", "2580")
    assert (tmp_path / "admins.json").read_text() == before


def test_a_change_on_disk_is_read_again(tmp_path):
    a = _two(tmp_path)
    a.set_pin("npub1owner", "2580")
    assert a.protected()
    other = _store(tmp_path)                     # the reset on the Pi writes through its own store
    other.clear_pins()
    assert not a.protected()                     # the trainer sees it without a restart
    other.clear()
    assert a.owner() is None and a.admins() == []


@pytest.mark.parametrize("pin", ["123", "1234567", "12a4", "", " 2580", None, 2580,
                                 "1111", "000000", "1234", "4321", "654321", "56789"])
def test_a_weak_or_malformed_pin_is_refused(tmp_path, pin):
    a = _two(tmp_path)
    with pytest.raises(adm.PinError):
        a.set_pin("npub1owner", pin)
    assert not a.protected()


@pytest.mark.parametrize("pin", ["2580\n", "\n2580", "2580 ", "25 80", "２５８０", "2580\r"])
def test_a_pin_with_a_line_break_or_other_padding_is_pin_form(pin):
    assert adm.pin_problem(pin) == "pin_form"


@pytest.mark.parametrize("pin", ["2580", "13579", "120394", "1123", "9870"])
def test_four_to_six_digits_otherwise_are_fine(tmp_path, pin):
    a = _two(tmp_path)
    a.set_pin("npub1owner", pin)
    assert a.protected()
    assert a.check_pin("npub1owner", pin) == ("ok", 0)


def test_the_pin_is_scrypt_with_its_parameters_stored(tmp_path):
    a = _two(tmp_path)
    a.set_pin("npub1owner", "2580")
    row = json.loads((tmp_path / "admins.json").read_text())["admins"][0]["pin"]
    assert row["alg"] == "scrypt" and (row["n"], row["r"], row["p"]) == (16384, 8, 1)
    assert not holds_pin(json.dumps(row), "2580")


def test_right_and_wrong_pin(tmp_path):
    a = _two(tmp_path)
    a.set_pin("npub1owner", "2580")
    assert a.check_pin("npub1owner", "2580") == ("ok", 0)
    assert a.check_pin("npub1owner", "2581")[0] == "wrong"
    assert a.check_pin("npub1second", "2580")[0] == "no_pin"
    assert a.check_pin("npub1nobody", "2580")[0] == "no_admin"


def test_five_wrong_tries_wait_a_minute_then_a_right_pin_clears_it(tmp_path):
    clock = Clock()
    a = _two(tmp_path, clock)
    a.set_pin("npub1owner", "2580")
    for _ in range(4):
        assert a.check_pin("npub1owner", "0000")[0] == "wrong"
    assert a.check_pin("npub1owner", "0000") == ("wait", 60)
    # while it waits, even the right PIN is not tried
    clock.t += 30
    assert a.check_pin("npub1owner", "2580") == ("wait", 30)
    clock.t += 31
    assert a.check_pin("npub1owner", "2580") == ("ok", 0)
    # cleared: the next wrong one is the first of five again
    assert a.check_pin("npub1owner", "0000")[0] == "wrong"


def test_the_wait_is_per_admin(tmp_path):
    a = _two(tmp_path)
    a.set_pin("npub1owner", "2580")
    a.set_pin("npub1second", "13579")
    for _ in range(5):
        a.check_pin("npub1owner", "0000")
    assert a.check_pin("npub1second", "13579") == ("ok", 0)


def test_a_token_slides_two_minutes_and_is_capped_at_ten(tmp_path):
    clock = Clock()
    a = _two(tmp_path, clock)
    a.set_pin("npub1owner", "2580")
    tok, exp = a.unlock("npub1owner", "2580")
    assert tok and exp == 120
    for _ in range(5):
        clock.t += 110
        assert a.token_admin(tok)["npub"] == "npub1owner"
    clock.t += 60                                # 610 s after the PIN: over the cap
    assert a.token_admin(tok) is None
    tok2, _ = a.unlock("npub1owner", "2580")
    clock.t += 121                               # two minutes without a tap
    assert a.token_admin(tok2) is None


def test_lock_ends_a_token_and_a_wrong_pin_gives_none(tmp_path):
    a = _two(tmp_path)
    a.set_pin("npub1owner", "2580")
    assert a.unlock("npub1owner", "0000") is None
    tok, _ = a.unlock("npub1owner", "2580")
    a.lock(tok)
    assert a.token_admin(tok) is None


def test_a_token_dies_with_its_pin(tmp_path):
    a = _two(tmp_path)
    a.set_pin("npub1owner", "2580")
    tok, _ = a.unlock("npub1owner", "2580")
    a.clear_pin("npub1owner")
    assert a.token_admin(tok) is None


def test_protected_means_some_admin_has_a_pin(tmp_path):
    a = _two(tmp_path)
    assert not a.protected()
    a.set_pin("npub1second", "13579")
    assert a.protected()
    a.clear_pins()
    assert not a.protected()
    assert a.owner()["npub"] == "npub1owner" and len(a.admins()) == 2   # the list stays


def test_view_never_holds_a_salt_or_hash(tmp_path):
    a = _two(tmp_path)
    a.set_pin("npub1owner", "2580")
    v = json.dumps(a.view())
    for word in ("salt", "hash", "scrypt"):
        assert word not in v
    assert a.view()["admins"][0]["has_pin"] is True
    assert a.view()["admins"][1]["has_pin"] is False
    assert a.view()["protected"] is True


def test_lock_on_play_goes_with_the_last_pin(tmp_path):
    """§ 11: the board's lock unlocks only with an admin's PIN, so an open board has no lock; the next
    PIN set must not silently lock every screen again."""
    a = _two(tmp_path)
    a.set_pin("npub1owner", "2580")
    a.set_lock_on_play(True)
    assert a.lock_on_play()
    a.clear_pins()
    assert not a.lock_on_play()
    a.set_pin("npub1owner", "2580")
    assert not a.lock_on_play()
    a.set_lock_on_play(True)
    a.clear_pin("npub1owner")
    assert not a.lock_on_play()


def test_a_lockout_written_by_the_other_side_is_seen_on_the_next_check(tmp_path):
    """ocd-dartswitch and the trainer share admins.fails.json. A ceiling written after this
    store was opened must stop the next PIN check."""
    clock = Clock()
    a = _store(tmp_path, clock)
    a.write_initial("npub1owner", "tester", "first_id")
    a.set_pin("npub1owner", "2580")
    path = tmp_path / "admins.fails.json"
    path.write_text(json.dumps({"npub1owner": {
        "legacy_n": 0, "legacy_wait": 0.0, "devices": {},
        "window_start": clock.t, "window_n": 50, "ceiling_until": clock.t + 3600,
    }}))
    assert a.check_pin("npub1owner", "2580", device="192.168.0.10") == ("wait", 3600)
