"""One PIN is enough for a while, on the screen that typed it. What hands out a secret, removes a Player ID or changes
a PIN asks every time."""
import pytest
from fastapi.testclient import TestClient

from trainer import admins as adm
from trainer import identity
from trainer.tests.test_admin_routes import A, PIN, PIN2, _app, _approve, _tok
from trainer.tests.test_every_player_an_id import _npub_of

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")


@pytest.fixture
def board(tmp_path):
    """tester owns the board and has a PIN, tester2 plays here."""
    app = _app(tmp_path)
    c = TestClient(app)
    _approve(c, c.post("/identity/new", json={"player": "tester"}))
    _approve(c, c.post("/identity/new", json={"player": "tester2"}))
    assert c.post("/roster", json={"player": "tester3"}).status_code == 200         # a key this board made, with its words
    owner = _npub_of(tmp_path, "tester")
    assert c.post(A + "/pin", json={"npub": owner, "pin": PIN}).status_code == 200
    a = app.state.ctx.admins
    t = [a.clock()]
    a.clock = lambda: t[0]
    return c, owner, _npub_of(tmp_path, "tester2"), t


def _setting(c, h):
    """An ordinary board setting behind the PIN."""
    return c.post(A + "/lock_on_play", json={"on": False}, headers=h)


def test_one_pin_serves_until_a_quarter_of_an_hour_passes_without_it(board):
    c, owner, _second, t = board
    r = c.post(A + "/unlock", json={"npub": owner, "pin": PIN}).json()
    assert r["expires_s"] == 900 and c.get(A + "/state").json()["pin_keep_s"] == 900
    h = {"X-OCD-Admin": r["token"]}
    for _ in range(6):
        t[0] += 890
        assert _setting(c, h).status_code == 200
    t[0] += 901
    assert _setting(c, h).status_code == 409


def test_a_screen_left_on_for_a_whole_day_asks_again(board):
    c, owner, _second, t = board
    h = _tok(c, owner, PIN)
    for _ in range(12 * 5):
        t[0] += 720
        assert _setting(c, h).status_code == 200
    t[0] += 720
    assert _setting(c, h).status_code == 409


def _calls(c, owner, second):
    """Everything that asks every time."""
    return {
        "the 12 words": lambda h: c.post("/identity/backup", json={"player": "tester3"}, headers=h),
        "the archive key": lambda h: c.post("/identity/archive/key", json={"player": "tester2"}, headers=h),
        "all keys as a file": lambda h: c.post("/backup/export", json={"keys": True}, headers=h),
        "remove a Player ID": lambda h: c.post("/identity/forget", json={"player": "tester2"}, headers=h),
        "change a PIN": lambda h: c.post(A + "/pin", json={"npub": owner, "pin": PIN2}, headers=h),
        "protection off": lambda h: c.post(A + "/protection/off", json={}, headers=h),
    }


@pytest.mark.parametrize("what", ["the 12 words", "the archive key", "all keys as a file", "remove a Player ID",
                                  "change a PIN", "protection off"])
def test_these_ask_even_while_the_screen_is_open(board, what):
    c, owner, second, t = board
    call = _calls(c, owner, second)[what]
    h = _tok(c, owner, PIN)
    assert _setting(c, h).status_code == 200                    # the PIN was used for something else
    r = call(h)
    assert r.status_code == 409 and r.json()["code"] == "admin_pin" and r.json()["again"] is True, r.text
    assert _setting(c, h).status_code == 200, "being asked again does not end the session"
    fresh = _tok(c, owner, PIN)
    assert call(fresh).status_code != 409


def test_a_pin_typed_long_ago_is_not_a_fresh_one(board):
    c, owner, second, t = board
    h = _tok(c, owner, PIN)
    t[0] += adm.FRESH_S + 1
    assert _calls(c, owner, second)["change a PIN"](h).status_code == 409


def test_a_pin_typed_to_open_the_settings_does_not_show_the_12_words(board):
    """It was typed a moment ago and used for nothing yet, but not for this."""
    c, owner, _second, _t = board

    def typed_for(action):
        r = c.post(A + "/unlock", json={"npub": owner, "pin": PIN, "action": action})
        return {"X-OCD-Admin": r.json()["token"]}
    words = {"player": "tester3"}
    h = typed_for("admin_session")
    r = c.post("/identity/backup", json=words, headers=h)
    assert r.status_code == 409 and r.json()["again"] is True
    assert _setting(c, h).status_code == 200
    assert c.post("/identity/backup", json=words, headers=typed_for("identity_backup")).status_code == 200


def test_resetting_an_admins_pin_asks_every_time(board):
    c, owner, second, _t = board
    h = _tok(c, owner, PIN)
    assert c.post(A + "/admins/add", json={"npub": second}, headers=h).status_code == 200
    # a new admin's first PIN belongs to adding them
    assert c.post(A + "/pin", json={"npub": second, "pin": PIN2}, headers=h).status_code == 200
    reset = {"npub": second, "pin": "864209"}
    assert c.post(A + "/pin/reset", json=reset, headers=h).status_code == 409
    assert c.post(A + "/pin/reset", json=reset, headers=_tok(c, owner, PIN)).status_code == 200


def test_the_words_are_written_down_without_a_second_pin(board):
    """The end of what the PIN was typed for: the screen that shows the 12 words says they are written down."""
    c, owner, _second, _t = board
    h = _tok(c, owner, PIN)
    assert c.post("/identity/backup", json={"player": "tester3"}, headers=h).status_code == 200
    r = c.post("/identity/backup/done", json={"player": "tester3", "token": "x", "screen": "y"}, headers=h)
    assert r.status_code == 403 and r.json()["code"] == "not_this_screen"
