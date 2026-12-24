"""Five wrong admin PINs still wait after the trainer process is gone.

The counter lives next to the admins file. Restarting the trainer (the way ocd-dartswitch does
when it changes mode) must not hand the attacker a fresh five tries.
"""
from trainer.admins import Admins
from trainer.tests.stored_pin import holds_pin

NPUB = "npub1lockouttest"
PIN = "2580"
WRONG = "1357"


def _admins(tmp_path):
    a = Admins(str(tmp_path))
    a.add_admin(NPUB, "tester", None)
    a.set_pin(NPUB, PIN)
    return a


def test_five_wrong_pins_still_wait_after_a_new_admins_store(tmp_path):
    a = _admins(tmp_path)
    for _ in range(4):
        assert a.check_pin(NPUB, WRONG)[0] == "wrong"
    assert a.check_pin(NPUB, WRONG)[0] == "wait"
    again = Admins(str(tmp_path))
    result, wait = again.check_pin(NPUB, WRONG)
    assert result == "wait" and wait > 0


def test_four_wrong_pins_are_still_four_after_a_restart(tmp_path):
    a = _admins(tmp_path)
    for _ in range(4):
        assert a.check_pin(NPUB, WRONG)[0] == "wrong"
    again = Admins(str(tmp_path))
    assert again.check_pin(NPUB, WRONG)[0] == "wait"


def test_a_right_pin_clears_the_persisted_count(tmp_path):
    a = _admins(tmp_path)
    for _ in range(4):
        assert a.check_pin(NPUB, WRONG)[0] == "wrong"
    mid = Admins(str(tmp_path))
    assert mid.check_pin(NPUB, PIN)[0] == "ok"
    fresh = Admins(str(tmp_path))
    assert fresh.check_pin(NPUB, WRONG)[0] == "wrong"


def test_a_power_pin_matches_either_admin_and_a_miss_counts_for_each(tmp_path):
    """Power from the switch page names no admin. The PIN of either admin is enough, and a
    miss counts for every admin who has a PIN, in the same persisted lockout check_pin uses.
    A right PIN is not a miss for the others. While an admin waits, their right PIN waits too."""
    a = _admins(tmp_path)
    other = "npub1otherpowerpin"
    a.add_admin(other, "two", None)
    a.set_pin(other, "864209")
    assert a.check_pin_any("864209") == ("ok", 0)
    assert a.check_pin(NPUB, WRONG)[0] == "wrong"          # the other admin's right PIN did not count here
    fresh = Admins(str(tmp_path))
    for _ in range(3):
        assert fresh.check_pin_any(WRONG)[0] == "wrong"   # owner 2..4, other 1..3
    assert fresh.check_pin_any(WRONG)[0] == "wrong"       # owner now waits; the other is at four
    result, wait = fresh.check_pin_any(WRONG)
    assert result == "wait" and 0 < wait <= 60
    again = Admins(str(tmp_path))
    result, wait = again.check_pin_any(PIN)
    assert result == "wait" and wait > 0
    assert not holds_pin((tmp_path / "admins.fails.json").read_text(), PIN, WRONG)


def test_pin_lockout_escalates_across_repeated_failed_batches_and_resets_on_ok(tmp_path):
    """5 wrong -> 60s, 10 wrong -> 300s, 15 wrong -> 900s, 20 wrong -> 3600s; right PIN resets."""
    now = [1000.0]
    a = Admins(str(tmp_path), clock=lambda: now[0])
    a.add_admin(NPUB, "tester", None)
    a.set_pin(NPUB, PIN)

    for expected_wait in (60, 300, 900, 3600, 3600):
        for _ in range(4):
            assert a.check_pin(NPUB, WRONG) == ("wrong", 0)
        assert a.check_pin(NPUB, WRONG) == ("wait", expected_wait)
        # Restarting while locked does not reset the backoff schedule.
        restarted = Admins(str(tmp_path), clock=lambda: now[0])
        assert restarted.check_pin(NPUB, WRONG) == ("wait", expected_wait)
        now[0] += expected_wait + 1
        a = Admins(str(tmp_path), clock=lambda: now[0])

    # A valid PIN after waiting clears the entire backoff history back to 60s.
    assert a.check_pin(NPUB, PIN) == ("ok", 0)
    for _ in range(4):
        assert a.check_pin(NPUB, WRONG) == ("wrong", 0)
    assert a.check_pin(NPUB, WRONG) == ("wait", 60)
