"""The board serves the guest page and takes the signer app's return.

The signer returns the signed pass by opening `return_base + <url-encoded event>` — a GET, often in
another browser with none of the page's state — so the return route needs nothing but its own path,
consumes the pass on arrival and redirects to a clean result URL.
"""
import json
import re
import urllib.parse

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.server import create_app
from trainer.tests.test_guest_endpoints import RIG, phone
from trainer.tests.test_identity_endpoints import _CentralStub, _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")


def _client(tmp_path):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=_CentralStub(),
                     telemetry_start=False, rig_id=RIG)
    return TestClient(app, follow_redirects=False)


@pytest.fixture
def c(tmp_path):
    return _client(tmp_path)


def _open(c):
    o = c.post("/guest/open").json()
    return o, c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()


def _data(html: str) -> dict:
    m = re.search(r'<script type="application/json" id="guest-data">(.*?)</script>', html, re.S)
    assert m, html[:400]
    return json.loads(m.group(1))


def _return_path(nonce, evt):
    return "/g/%s/r/%s" % (nonce, urllib.parse.quote(json.dumps(evt, separators=(",", ":")), safe=""))


def test_the_page_carries_the_challenge_and_no_secret(c):
    o, ch = _open(c)
    r = c.get("/g/%s" % o["nonce"], headers={"Host": "192.0.2.10:8788"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    d = _data(r.text)
    assert {k: d[k] for k in ("rig_id", "guest_pk", "nonce", "grant_id")} == \
        {k: ch[k] for k in ("rig_id", "guest_pk", "nonce", "grant_id")}
    assert d["digits"] == o["digits"] and 0 < d["expires_s"] <= 120
    assert d["return_base"] == "http://192.0.2.10:8788/g/%s/r/" % o["nonce"]
    assert d["accept_url"] == "/api/guest/v1/accept"
    assert "guest_sk" not in r.text and "nsec" not in r.text


def test_a_return_makes_the_guest_arrive_and_redirects_clean(c):
    o, ch = _open(c)
    r = c.get(_return_path(o["nonce"], phone(ch)))
    assert r.status_code == 303 and r.headers["location"] == "/g/%s/done/ok" % o["nonce"]
    assert c.get("/guest/pending").json()["state"] == "arrived"
    done = c.get(r.headers["location"])
    assert done.status_code == 200 and "Look at the board" in done.text


def test_the_return_needs_no_cookie_or_page_state(tmp_path):
    board = _client(tmp_path)
    o, ch = _open(board)
    fresh = TestClient(board.app, follow_redirects=False)         # another browser, nothing shared
    assert fresh.cookies == {} or not fresh.cookies
    r = fresh.get(_return_path(o["nonce"], phone(ch)))
    assert r.headers["location"].endswith("/done/ok")


def test_the_same_return_twice_is_already_answered(c):
    o, ch = _open(c)
    path = _return_path(o["nonce"], phone(ch))
    c.get(path)
    r = c.get(path)
    assert r.headers["location"].endswith("/done/already_answered")
    assert "already approved" in c.get(r.headers["location"]).text


def test_a_double_encoded_event_still_parses(c):
    o, ch = _open(c)
    once = urllib.parse.quote(json.dumps(phone(ch), separators=(",", ":")), safe="")
    r = c.get("/g/%s/r/%s" % (o["nonce"], urllib.parse.quote(once, safe="")))
    assert r.headers["location"].endswith("/done/ok")


def test_an_oversized_return_is_refused(c):
    o, ch = _open(c)
    evt = phone(ch)
    evt["content"] = "x" * 9000
    r = c.get(_return_path(o["nonce"], evt))
    assert r.status_code == 303 and r.headers["location"].endswith("/done/too_long")
    assert c.get("/guest/pending").json()["state"] == "waiting"


def test_a_wrong_clock_gets_the_clock_message(c):
    import time
    o, ch = _open(c)
    r = c.get(_return_path(o["nonce"], phone(ch, now=time.time() - 30 * 3600)))   # a day and more behind
    code = r.headers["location"].rsplit("/", 1)[1]
    assert code in ("bad_expiry", "expired")
    assert "clock looks wrong" in c.get(r.headers["location"]).text


def test_a_dead_code_is_a_410_with_the_expired_state(c):
    r = c.get("/g/%s" % ("ab" * 16))
    assert r.status_code == 410 and "expired" in r.text
    assert 'id="g-form" hidden' in r.text


def test_an_empty_return_says_nothing_was_approved(c):
    o, _ = _open(c)
    r = c.get("/g/%s/r/" % o["nonce"])
    assert r.headers["location"].endswith("/done/nothing")
    assert "Nothing was approved" in c.get(r.headers["location"]).text


def test_a_board_name_with_markup_cannot_break_the_page(tmp_path, monkeypatch):
    monkeypatch.setenv("DT_BOARD_NAME", "</script><h1>x")
    board = _client(tmp_path)
    o, _ = _open(board)
    html = board.get("/g/%s" % o["nonce"]).text
    block = html.split('id="guest-data">', 1)[1]
    assert block.count("</script>") == 2                       # its own end, then the module tag's
    assert "<h1>x" not in html
    assert _data(html)["board_name"] == "</script><h1>x"


def test_the_page_assets_are_served(c):
    js = c.get("/g/assets/guest.js")
    assert js.status_code == 200 and "javascript" in js.headers["content-type"] and "GuestFlow" in js.text
    css = c.get("/g/assets/guest.css")
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")
    assert c.get("/g/assets/other.js").status_code == 404


def test_the_done_page_never_echoes_its_code(c):
    r = c.get("/g/%s/done/%%3Cb%%3Ehi" % ("ab" * 16))
    assert r.status_code == 200 and "<b>hi" not in r.text and "did not work" in r.text
