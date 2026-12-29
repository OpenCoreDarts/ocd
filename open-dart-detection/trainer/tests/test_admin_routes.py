"""Admin routes and the gate."""
import json
import re

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.server import create_app
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

A = "/api/admin/v1"
HOSTED = {"x-dt-source": "hosted"}
PIN, PIN2, PIN3 = "2580", "13579", "864209"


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
    """tester owns the board (the first Player ID), tester2 has an ID too; no PIN yet."""
    c = TestClient(_app(tmp_path))
    _approve(c, c.post("/identity/new", json={"player": "tester"}))
    _approve(c, c.post("/identity/new", json={"player": "tester2"}))
    return c, _npub_of(tmp_path, "tester"), _npub_of(tmp_path, "tester2"), tmp_path


def _tok(c, npub, pin):
    r = c.post(A + "/unlock", json={"npub": npub, "pin": pin})
    assert r.status_code == 200, r.text
    return {"X-OCD-Admin": r.json()["token"]}


@pytest.fixture
def protected(board):
    c, owner, second, out = board
    assert c.post(A + "/pin", json={"npub": owner, "pin": PIN}).status_code == 200
    return c, owner, second, out


def test_state_on_an_open_board_names_the_owner_and_the_line(board):
    c, owner, _second, _out = board
    s = c.get(A + "/state").json()
    assert s["owner"]["npub"] == owner and s["protected"] is False
    assert s["admins"] == [{"npub": owner, "name": "tester", "has_pin": False, "owner": True,
                            "since": s["admins"][0]["since"], "by": None}]
    assert {p["name"] for p in s["players"]} >= {"tester", "tester2"}
    assert s["lines"] == [{"id": "pin", "text": "tester owns this board. Set a PIN so only admins can add "
                                                "Player IDs and change board settings."}]


def test_the_owners_first_pin_is_open_and_no_other_pin_can_be_first(board):
    c, owner, second, _out = board
    c.post(A + "/admins/add", json={"npub": second})
    r = c.post(A + "/pin", json={"npub": second, "pin": PIN2})
    assert r.status_code == 409 and r.json()["code"] == "owner_first"
    r = c.post(A + "/pin", json={"npub": owner, "pin": PIN})
    assert r.status_code == 200 and r.json()["protected"] is True
    # the line goes once a PIN is set
    assert c.get(A + "/state").json()["lines"] == []


def test_a_bad_pin_is_refused_without_echoing_it(board):
    c, owner, _second, _out = board
    for pin in ("1234", "98765", "12", "7777777", 4711):
        r = c.post(A + "/pin", json={"npub": owner, "pin": pin})
        assert r.status_code == 422, r.text
        assert r.json()["code"] in ("pin_form", "pin_weak")
        assert str(pin) not in r.text


def test_a_pin_with_a_trailing_line_break_is_pin_form_and_stores_nothing(board):
    c, owner, _second, out = board
    r = c.post(A + "/pin", json={"npub": owner, "pin": "2580\n"})
    assert r.status_code == 422 and r.json()["code"] == "pin_form"
    assert c.get(A + "/state").json()["protected"] is False
    stored = json.loads((out / "admins.json").read_text())
    assert stored["admins"][0]["pin"] is None


def test_pin_reset_with_a_trailing_line_break_is_pin_form_and_stores_nothing(protected):
    c, owner, second, out = protected
    _with_second(c, owner, second)
    before = json.loads((out / "admins.json").read_text())
    h = _tok(c, owner, PIN)
    r = c.post(A + "/pin/reset", json={"npub": second, "pin": "2580\n"}, headers=h)
    assert r.status_code == 422 and r.json()["code"] == "pin_form"
    after = json.loads((out / "admins.json").read_text())
    assert after["admins"] == before["admins"]


def test_unlock_with_a_trailing_line_break_does_not_unlock(protected):
    c, owner, _second, _out = protected
    r = c.post(A + "/unlock", json={"npub": owner, "pin": "2580\n"})
    assert r.status_code != 500
    assert r.status_code != 200
    assert "token" not in r.json()


def test_unlock_gives_a_token_and_a_wrong_pin_none(protected):
    c, owner, _second, _out = protected
    r = c.post(A + "/unlock", json={"npub": owner, "pin": "0000"})
    assert r.status_code == 403 and r.json()["code"] == "wrong_pin"
    assert "0000" not in r.text
    r = c.post(A + "/unlock", json={"npub": owner, "pin": PIN})
    assert r.status_code == 200 and r.json()["expires_s"] == 900 and r.json()["token"]
    assert c.get(A + "/state", headers={"X-OCD-Admin": r.json()["token"]}).json()["you"]["npub"] == owner


def test_five_wrong_pins_say_when_to_try_again(protected):
    c, owner, _second, _out = protected
    for _ in range(4):
        c.post(A + "/unlock", json={"npub": owner, "pin": "0000"})
    r = c.post(A + "/unlock", json={"npub": owner, "pin": "0000"})
    assert r.status_code == 429
    assert r.json() == {"code": "pin_wait", "wait_s": 60, "detail": "Wrong PIN. Try again in 1 minute."}
    r = c.post(A + "/unlock", json={"npub": owner, "pin": PIN})
    assert r.status_code == 429


def test_wait_text_formats_escalating_lockout_durations():
    from trainer.routes.admin import wait_text

    assert wait_text(45) == "Wrong PIN. Try again in 45 seconds."
    assert wait_text(60) == "Wrong PIN. Try again in 1 minute."
    assert wait_text(300) == "Wrong PIN. Try again in 5 minutes."
    assert wait_text(900) == "Wrong PIN. Try again in 15 minutes."
    assert wait_text(3600) == "Wrong PIN. Try again in 60 minutes."


def test_a_leave_play_unlock_gives_no_token(protected):
    c, owner, _second, _out = protected
    r = c.post(A + "/unlock", json={"npub": owner, "pin": PIN, "for": "leave_play"})
    assert r.status_code == 200 and r.json() == {"ok": True}


def test_lock_ends_the_session(protected):
    c, owner, _second, _out = protected
    h = _tok(c, owner, PIN)
    assert c.post(A + "/lock", headers=h).status_code == 200
    assert c.get(A + "/state", headers=h).json()["you"] is None


def test_adding_an_admin_who_then_types_their_own_pin(protected):
    c, owner, second, _out = protected
    r = c.post(A + "/admins/add", json={"npub": second})
    assert r.status_code == 409 and r.json()["code"] == "admin_pin"
    assert r.json()["admins"] == [{"npub": owner, "name": "tester"}]
    h = _tok(c, owner, PIN)
    assert c.post(A + "/admins/add", json={"npub": second}, headers=h).status_code == 200
    assert c.post(A + "/pin", json={"npub": second, "pin": PIN2}, headers=h).status_code == 200
    s = c.get(A + "/state").json()
    assert [(a["name"], a["has_pin"]) for a in s["admins"]] == [("tester", True), ("tester2", True)]


def test_only_a_player_with_an_id_here_can_be_added(protected):
    c, owner, _second, _out = protected
    h = _tok(c, owner, PIN)
    r = c.post(A + "/admins/add", json={"npub": "npub1nobodyhere"}, headers=h)
    assert r.status_code == 422 and r.json()["code"] == "not_a_player"


def _with_second(c, owner, second):
    h = _tok(c, owner, PIN)
    c.post(A + "/admins/add", json={"npub": second}, headers=h)
    c.post(A + "/pin", json={"npub": second, "pin": PIN2}, headers=h)
    return h


def test_owner_only_actions_are_refused_for_a_plain_admin(protected):
    c, owner, second, _out = protected
    _with_second(c, owner, second)
    h2 = _tok(c, second, PIN2)
    for path, body in (("/admins/add", {"npub": owner}), ("/admins/remove", {"npub": owner}),
                       ("/owner", {"npub": second}), ("/protection/off", {})):
        if path == "/protection/off":
            h2 = _tok(c, second, PIN2)                  # asks every time
        r = c.post(A + path, json=body, headers=h2)
        assert r.status_code == 403 and r.json()["code"] == "owner_only", path


def test_change_my_pin_and_reset_anothers(protected):
    c, owner, second, _out = protected
    _with_second(c, owner, second)
    h2 = _tok(c, second, PIN2)
    # tester2 changes their own PIN with their own session
    assert c.post(A + "/pin", json={"npub": second, "pin": PIN3}, headers=h2).status_code == 200
    # ...but cannot set the owner's PIN this way
    h2 = _tok(c, second, PIN3)
    r = c.post(A + "/pin", json={"npub": owner, "pin": PIN3}, headers=h2)
    assert r.status_code == 403 and r.json()["code"] == "not_yours"
    # the owner forgot theirs: tester2 resets it, and the new one is typed in the same call
    h2 = _tok(c, second, PIN3)
    assert c.post(A + "/pin/reset", json={"npub": owner, "pin": "4711"}, headers=h2).status_code == 200
    assert c.post(A + "/unlock", json={"npub": owner, "pin": "4711"}).status_code == 200
    # nobody resets their own PIN this way
    h2 = _tok(c, second, PIN3)
    r = c.post(A + "/pin/reset", json={"npub": second, "pin": "4711"}, headers=h2)
    assert r.status_code == 403 and r.json()["code"] == "other_admin"


def test_remove_an_admin_and_make_another_owner(protected):
    c, owner, second, _out = protected
    h = _with_second(c, owner, second)
    r = c.post(A + "/admins/remove", json={"npub": owner}, headers=h)
    assert r.status_code == 409 and r.json()["code"] == "is_owner"
    assert c.post(A + "/owner", json={"npub": second}, headers=h).status_code == 200
    s = c.get(A + "/state").json()
    assert s["owner"]["npub"] == second and s["owner"]["how"] == "handover"
    h2 = _tok(c, second, PIN2)
    assert c.post(A + "/admins/remove", json={"npub": owner}, headers=h2).status_code == 200
    assert [a["npub"] for a in c.get(A + "/state").json()["admins"]] == [second]


def test_make_owner_on_an_open_board_is_a_tap(board):
    c, _owner, second, _out = board
    assert c.post(A + "/owner", json={"npub": second}).status_code == 200
    assert c.get(A + "/state").json()["owner"]["npub"] == second


def test_turning_protection_off_clears_every_pin_and_keeps_the_list(protected):
    c, owner, second, _out = protected
    _with_second(c, owner, second)
    assert c.post(A + "/protection/off", headers=_tok(c, owner, PIN)).status_code == 200
    s = c.get(A + "/state").json()
    assert s["protected"] is False and [a["has_pin"] for a in s["admins"]] == [False, False]
    assert len(s["admins"]) == 2


def test_claim_picks_the_owner_only_while_there_is_none(tmp_path):
    c = TestClient(_app(tmp_path))
    c.post("/roster", json={"player": "kiddo"})
    kid = _npub_of(tmp_path, "kiddo")
    assert c.get(A + "/state").json()["owner"] is None
    r = c.post(A + "/claim", json={"npub": kid}, headers=HOSTED)
    assert r.status_code == 403 and r.json()["code"] == "at_board"
    r = c.post(A + "/claim", json={"npub": "npub1nobodyhere"})
    assert r.status_code == 422
    assert c.post(A + "/claim", json={"npub": kid}).status_code == 200
    s = c.get(A + "/state").json()
    assert s["owner"]["npub"] == kid and s["owner"]["how"] == "claimed"
    r = c.post(A + "/claim", json={"npub": kid})
    assert r.status_code == 409 and r.json()["code"] == "has_owner"


def test_claim_on_a_protected_board_needs_an_admin(protected):
    """A PIN board can have no owner while an admin still has a PIN. Claiming then
    needs that admin's token. An open board keeps the tap."""
    c, owner, second, _out = protected
    c.app.state.ctx.admins.clear_owner()
    s = c.get(A + "/state").json()
    assert s["owner"] is None and s["protected"] is True
    r = c.post(A + "/claim", json={"npub": owner})
    assert r.status_code == 409 and r.json()["code"] == "admin_pin"
    assert r.json()["action"] == "owner"
    assert c.get(A + "/state").json()["owner"] is None
    h = _tok(c, owner, PIN)
    r = c.post(A + "/claim", json={"npub": second}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["owner"]["npub"] == second and r.json()["owner"]["how"] == "claimed"
    r = c.post(A + "/claim", json={"npub": owner}, headers=h)
    assert r.status_code == 409 and r.json()["code"] == "has_owner"


def test_claim_on_an_open_board_stays_a_tap(tmp_path):
    c = TestClient(_app(tmp_path))
    c.post("/roster", json={"player": "kiddo"})
    kid = _npub_of(tmp_path, "kiddo")
    assert c.get(A + "/state").json()["protected"] is False
    assert c.get(A + "/state").json()["owner"] is None
    r = c.post(A + "/claim", json={"npub": kid})
    assert r.status_code == 200, r.text
    assert r.json()["owner"]["npub"] == kid


def test_the_hosted_page_reaches_no_admin_route(protected):
    c, owner, _second, _out = protected
    for path, body in (("/unlock", {"npub": owner, "pin": PIN}), ("/pin", {"npub": owner, "pin": PIN}),
                       ("/lock", {}), ("/dismiss", {"what": "pin"})):
        r = c.post(A + path, json=body, headers=HOSTED)
        assert r.status_code == 403 and r.json()["code"] == "at_board", path
    assert c.get(A + "/state", headers=HOSTED).status_code == 403


def test_dismiss_ends_the_owner_line(board):
    c, *_ = board
    assert c.post(A + "/dismiss", json={"what": "pin"}).status_code == 200
    assert c.get(A + "/state").json()["lines"] == []


def test_lock_on_play_needs_a_pin_on_the_board(board):
    c, owner, _second, _out = board
    r = c.post(A + "/lock_on_play", json={"on": True})
    assert r.status_code == 409 and r.json()["code"] == "needs_pin"
    c.post(A + "/pin", json={"npub": owner, "pin": PIN})
    r = c.post(A + "/lock_on_play", json={"on": True})
    assert r.status_code == 409 and r.json()["code"] == "admin_pin"
    r = c.post(A + "/lock_on_play", json={"on": True}, headers=_tok(c, owner, PIN))
    assert r.status_code == 200 and r.json()["lock_on_play"] is True


def test_the_owners_id_leaving_hands_on_to_the_longest_serving_admin_with_a_pin(protected):
    c, owner, second, _out = protected
    _with_second(c, owner, second)
    assert c.post("/identity/forget", json={"player": "tester"}, headers=_tok(c, owner, PIN)).status_code == 200
    s = c.get(A + "/state").json()
    assert s["owner"]["npub"] == second and [a["npub"] for a in s["admins"]] == [second]


def test_the_owners_id_leaving_with_no_other_pin_opens_the_board(protected):
    c, owner, _second, _out = protected
    h = _tok(c, owner, PIN)
    assert c.post("/identity/forget", json={"player": "tester"}, headers=h).status_code == 200
    s = c.get(A + "/state").json()
    assert s["owner"] is None and s["protected"] is False


_NPUB = re.compile(r"npub1[02-9ac-hj-np-z]{58}")


def _secret_in(value, secret: str) -> bool:
    """True when `secret` appears in any nested value. Dict keys named `ts` are skipped:
    epoch seconds can contain a PIN's digits by chance (`17972580xx`). So can a player's ID,
    which is public: a whole one is left out."""
    if isinstance(value, dict):
        return any(_secret_in(v, secret) for k, v in value.items() if k != "ts")
    if isinstance(value, (list, tuple)):
        return any(_secret_in(v, secret) for v in value)
    if value is None or isinstance(value, bool):
        return False
    return secret in _NPUB.sub("", str(value))


def test_a_timestamp_holding_pin_digits_is_not_a_leak():
    """The decision log's `ts` is wall-clock; the PIN check must ignore it and still catch
    the same digits in any other field, nested or not."""
    assert not _secret_in({"ts": 17972580.12, "type": "admin_owner_set"}, "2580")
    assert not _secret_in({"ts": 1797280718.2580028, "nested": {"ts": 12580}}, "2580")
    assert _secret_in({"pin": "2580"}, "2580")
    assert _secret_in({"pin": 2580}, "2580")
    assert _secret_in({"detail": {"note": "pin 2580 entered"}}, "2580")
    assert _secret_in({"token": "abcDEF123"}, "abcDEF123")


def test_a_player_id_holding_pin_digits_is_not_a_leak():
    """A player's ID is public and random, so it can hold a PIN's digits. Only a whole ID is left
    out: the same digits beside it are still found."""
    npub = "npub1" + "j9ddzda822580xp70tq8n7swvv".ljust(58, "q")
    assert not _secret_in({"npub": npub}, "2580")
    assert _secret_in({"note": npub + " 2580"}, "2580")
    assert _secret_in({"npub": npub[:40]}, "2580")


def test_no_pin_and_no_token_in_the_decision_log(protected):
    c, owner, second, _out = protected
    h = _with_second(c, owner, second)
    c.post(A + "/unlock", json={"npub": owner, "pin": "0000"})
    text = open(c.app.state.ctx.elog_path).read()
    assert text, "the decision log was not written"
    events = [json.loads(x) for x in text.splitlines() if x.strip()]
    assert events, "the decision log had no JSON events"
    secrets = (PIN, PIN2, "0000", h["X-OCD-Admin"])
    for event in events:
        payload = {k: v for k, v in event.items() if k != "ts"}
        for secret in secrets:
            assert not _secret_in(payload, secret), (secret, payload)
    assert any(e.get("type") == "admin_approved" and e.get("admin") == "tester" for e in events)


def test_every_admin_route_refuses_the_hosted_page(board):
    """Every /api/admin/v1 route, read from the app itself, answers the hosted page at_board."""
    c, *_ = board
    routes = [(m, r.path) for r in c.app.routes if getattr(r, "path", "").startswith(A + "/")
              for m in getattr(r, "methods", ()) if m in ("GET", "POST")]
    assert len(routes) >= 16
    for m, path in routes:
        path = path.replace("{code}", "ABCDEFGH")
        r = c.request(m, path, json={} if m == "POST" else None, headers=HOSTED)
        assert r.status_code == 403 and r.json()["code"] == "at_board", (m, path)


def test_pin_reset_and_change_revoke_live_admin_tokens(protected):
    """Resetting an admin's PIN revokes all of their live tokens; changing your own PIN
    revokes any other live tokens for your account while keeping the caller's session."""
    c, owner, second, _out = protected
    _with_second(c, owner, second)
    h_owner = _tok(c, owner, PIN)
    s1 = _tok(c, second, PIN2)
    s2 = _tok(c, second, PIN2)
    assert c.get(A + "/state", headers=s1).json()["you"]["npub"] == second
    assert c.get(A + "/state", headers=s2).json()["you"]["npub"] == second

    r = c.post(A + "/pin/reset", json={"npub": second, "pin": "3690"}, headers=h_owner)
    assert r.status_code == 200, r.text
    assert c.get(A + "/state", headers=s1).json()["you"] is None
    assert c.get(A + "/state", headers=s2).json()["you"] is None

    o1 = _tok(c, owner, PIN)
    o2 = _tok(c, owner, PIN)
    r2 = c.post(A + "/pin", json={"npub": owner, "pin": "3691"}, headers=o1)
    assert r2.status_code == 200, r2.text
    assert c.get(A + "/state", headers=o1).json()["you"]["npub"] == owner
    assert c.get(A + "/state", headers=o2).json()["you"] is None
