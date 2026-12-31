"""A code scanned LIVE on the board's tablet arrives as text.

The board page runs on plain http, so the tablet's browser offers no live camera: the reply code
and the words code were photographed, which was judged too awkward to keep. The
OCD Board app now scans live and hands the page the decoded TEXT; these routes take it beside the
photo routes, with the same checks, caps and decision-log entries:

- `POST /guest/answer-text {nonce, text}` beside `/guest/answer-scan {nonce, image_b64}`
- `POST /identity/scan-text {player, text, confirm_own_board}` beside `/identity/scan`

Also the reply-code finding: a reply code with a non-ASCII name written as `\\uXXXX` (what the
app writes) passes both the text and the photo route end to end.
"""
import base64
import io
import json

import pytest

from trainer import identity
from trainer.tests.test_guest_endpoints import _open, board, phone  # noqa: F401  (fixture)

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")


def _reply(evt, name):
    """The app's reply code: compact JSON, every non-ASCII letter as \\uXXXX."""
    return json.dumps({"pubkey": evt["pubkey"], "created_at": evt["created_at"],
                       "exp": int(evt["tags"][3][1]), "name": name, "sig": evt["sig"]},
                      separators=(",", ":"), ensure_ascii=True)


def _log(out):
    return [json.loads(ln) for p in out.rglob("*.jsonl") for ln in p.read_text().splitlines() if ln.strip()]


@pytest.mark.parametrize("name", ["Jöhn", "Zoë Ångström", "Łukasz"])
def test_a_live_scanned_reply_code_arrives_as_text(board, name):  # noqa: F811
    c, out = board
    o, ch = _open(c)
    text = _reply(phone(ch, name=name), name)
    assert "\\u" in text and name not in text                 # the escaped form, as the app writes it
    r = c.post("/guest/answer-text", json={"nonce": o["nonce"], "text": text})
    assert r.status_code == 200, r.text
    p = c.get("/guest/pending").json()
    assert p["state"] == "arrived" and p["name"] == name
    assert any(e.get("type") == "guest_arrived" for e in _log(out))


def test_the_photo_of_an_escaped_reply_code_arrives_too(board):  # noqa: F811
    """The same code photographed (the plain browser's way): end to end through the photo route."""
    import cv2
    import numpy as np
    segno = pytest.importorskip("segno")
    c, _ = board
    o, ch = _open(c)
    text = _reply(phone(ch, name="Zoë Ångström"), "Zoë Ångström")
    buf = io.BytesIO()
    segno.make(text).save(buf, kind="png", scale=6, border=4)
    img = cv2.imdecode(np.frombuffer(buf.getvalue(), np.uint8), cv2.IMREAD_COLOR)
    assert img is not None
    ok, jpg = cv2.imencode(".jpg", img)
    r = c.post("/guest/answer-scan", json={"nonce": o["nonce"], "image_b64": base64.b64encode(jpg.tobytes()).decode()})
    assert r.status_code == 200, r.text
    assert c.get("/guest/pending").json()["name"] == "Zoë Ångström"


def test_text_that_is_no_reply_code_is_refused_and_logged_like_a_photo(board):  # noqa: F811
    c, out = board
    o, _ch = _open(c)
    r = c.post("/guest/answer-text", json={"nonce": o["nonce"], "text": "http://example.org/not-a-reply"})
    assert r.status_code == 422 and r.json()["code"] == "bad_answer"
    refused = [e for e in _log(out) if e.get("type") == "guest_refused"]
    assert refused and refused[-1]["reason"] == "bad_answer" and refused[-1]["text_len"] == 30
    # text not shaped like a reply code may be anything (someone's 12 words): its length only
    assert refused[-1]["text_head"] is None
    words, _ident = identity.generate()
    path = c.app.state.ctx.elog_path
    before = [json.loads(ln) for ln in open(path).read().splitlines() if ln.strip()]
    c.post("/guest/answer-text", json={"nonce": o["nonce"], "text": words})
    after = [json.loads(ln) for ln in open(path).read().splitlines() if ln.strip()]
    added = after[len(before):]
    # The whole phrase must never reach the log. A refusal event's keys include "type" and
    # "reason", both recovery words, so only the logged values are searched: a key is not a leak.
    assert added and added[-1]["type"] == "guest_refused" and added[-1]["text_head"] is None
    assert words not in json.dumps(after)
    leaked = set(words.split())
    for ev in added:
        for v in ev.values():
            if isinstance(v, str):
                assert words not in v and v not in leaked and not (leaked & set(v.split()))
    o, _ch = _open(c)                                     # three refusals close a slot: a fresh one
    r = c.post("/guest/answer-text", json={"nonce": o["nonce"], "text": '{"pubkey":"x"}'})
    assert r.status_code == 422 and r.json()["code"] == "bad_answer"
    assert _log(out)[-1]["keys"] == ["pubkey"]


def test_empty_text_says_no_code(board):  # noqa: F811
    c, _ = board
    o, _ch = _open(c)
    r = c.post("/guest/answer-text", json={"nonce": o["nonce"], "text": "   "})
    assert r.status_code == 422 and r.json()["code"] == "no_code"


def test_the_text_is_capped(board):  # noqa: F811
    c, out = board
    o, _ch = _open(c)
    r = c.post("/guest/answer-text", json={"nonce": o["nonce"], "text": "x" * 9000})
    assert r.status_code == 413 and r.json()["code"] == "too_large"
    r = c.post("/guest/answer-text", content=b'{"nonce":"a","text":"' + b"x" * 70_000 + b'"}',
               headers={"Content-Type": "application/json"})
    assert r.status_code == 413
    assert [e["reason"] for e in _log(out) if e.get("type") == "guest_refused"][-2:] == ["too_large", "too_large"]


def test_a_reply_for_another_slot_is_refused(board):  # noqa: F811
    c, _ = board
    o, ch = _open(c)
    text = _reply(phone(ch), "Jöhn")
    r = c.post("/guest/answer-text", json={"nonce": "not-" + o["nonce"], "text": text})
    assert r.status_code == 422 and r.json()["code"] == "unknown_challenge"


# ── the words code, scanned live ──────────────────────────────────────────────────────────

def test_a_live_scanned_words_code_links_like_the_photo(board):  # noqa: F811
    c, out = board
    c.post("/roster", json={"player": "Livia"})
    words, ident = identity.generate()
    r = c.post("/identity/scan-text", json={"player": "Livia", "text": words})
    assert r.status_code == 200, r.text
    assert c.get("/identity/status?player=Livia").json()["npub"] == ident.npub
    ev, = [e for e in _log(out) if e.get("type") == "identity_scan"]
    # The words never reach the log. Exactly these fields: "type" is itself one of the 2048 words.
    assert {k: v for k, v in ev.items() if k != "ts"} == {
        "type": "identity_scan", "player": "livia", "npub": ident.npub}
    assert words not in json.dumps(_log(out))


def test_a_words_text_is_refused_like_typed_words(board):  # noqa: F811
    c, _ = board
    r = c.post("/identity/scan-text", json={"player": "Livia", "text": "not twelve words"})
    typed = c.post("/identity/import", json={"player": "Livia", "words": "not twelve words"})
    assert r.status_code == typed.status_code and r.json() == typed.json()
    assert c.post("/identity/scan-text", json={"player": "Livia", "text": ""}).status_code == 422
    assert c.post("/identity/scan-text", json={"player": "Livia", "text": "w " * 5000}).status_code == 413


@pytest.mark.parametrize("route", ["answer-text", "answer-scan"])
def test_a_refused_reply_says_its_own_reason_not_bad_answer(board, route):  # noqa: F811
    """PassError is a ValueError: the routes answered every refusal of a decoded reply code as
    "bad_answer" (the two photographed codes). A signature that does not verify says so."""
    c, out = board
    o, ch = _open(c)
    evt = phone(ch)
    reply = json.loads(_reply(evt, "Jöhn"))
    reply["sig"] = ("0" if reply["sig"][0] != "0" else "1") + reply["sig"][1:]
    text = json.dumps(reply, separators=(",", ":"))
    if route == "answer-text":
        r = c.post("/guest/answer-text", json={"nonce": o["nonce"], "text": text})
    else:
        import cv2
        import numpy as np
        segno = pytest.importorskip("segno")
        buf = io.BytesIO()
        segno.make(text).save(buf, kind="png", scale=6, border=4)
        img = cv2.imdecode(np.frombuffer(buf.getvalue(), np.uint8), cv2.IMREAD_COLOR)
        assert img is not None
        ok, jpg = cv2.imencode(".jpg", img)
        r = c.post("/guest/answer-scan", json={"nonce": o["nonce"], "image_b64": base64.b64encode(jpg.tobytes()).decode()})
    assert r.status_code == 422
    code = r.json()["code"]
    assert code != "bad_answer", code
    assert [e["reason"] for e in _log(out) if e.get("type") == "guest_refused"][-1] == code


def test_four_malformed_text_answers_use_up_the_challenge(board):  # noqa: F811
    c, _ = board
    o, _ch = _open(c)
    for _ in range(3):
        r = c.post("/guest/answer-text", json={"nonce": o["nonce"], "text": "not-a-reply"})
        assert r.status_code == 422 and r.json()["code"] == "bad_answer"
    r = c.post("/guest/answer-text", json={"nonce": o["nonce"], "text": "not-a-reply"})
    assert r.status_code == 422 and r.json()["code"] == "unknown_challenge"
    assert c.get("/guest/pending").json()["state"] == "none"
