"""Admin copy and PIN checks must not block the event loop."""
import threading
import time

import pytest

from trainer import identity
from trainer.tests.test_board_copy_and_caller_gate import A, CODE, LAN, _board
from trainer.tests.test_every_player_an_id import _npub_of

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")


def test_copy_from_does_not_freeze_status(tmp_path):
    c, _h, _seen = _board(tmp_path, pin=False)

    def fetch(url, body=None):
        time.sleep(1.0)
        raise OSError("down")

    c.app.state.ctx.admin_copy_fetch = fetch
    status_s = []

    def copy():
        c.post(A + "/copy/from", json={"address": LAN, "code": CODE})

    def status():
        time.sleep(0.15)
        t0 = time.monotonic()
        r = c.get("/status")
        status_s.append((time.monotonic() - t0, r.status_code))

    t1 = threading.Thread(target=copy)
    t2 = threading.Thread(target=status)
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    elapsed, code = status_s[0]
    assert code == 200
    assert elapsed < 0.5, "status waited %.2fs while copy/from was in flight" % elapsed


def test_unlock_scrypt_does_not_freeze_status(tmp_path):
    c, h, _seen = _board(tmp_path, pin=True)
    store = c.app.state.ctx.admins
    real = store.check_pin

    def slow(npub, pin, device=""):
        time.sleep(1.0)
        return real(npub, pin, device=device)

    store.check_pin = slow
    status_s = []
    owner_npub = _npub_of(tmp_path, "tester")

    def unlock():
        c.post(A + "/unlock", json={"npub": owner_npub, "pin": "2580"})

    def status():
        time.sleep(0.15)
        t0 = time.monotonic()
        r = c.get("/status")
        status_s.append((time.monotonic() - t0, r.status_code))

    t1 = threading.Thread(target=unlock)
    t2 = threading.Thread(target=status)
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    elapsed, code = status_s[0]
    assert code == 200
    assert elapsed < 0.5, "status waited %.2fs while unlock was in flight" % elapsed
