"""Guest-pass routes (OCD only).

Two groups:
- phone-facing, on the LAN (`/api/guest/v1/…`): read a challenge, hand in a signed pass, end your own
  pass with a signed event. JSON only; they can never fill a slot. The device that opened the slot
  holds its host key and confirms, or for a household pass a resident's tap. Any device on the
  network can open a slot. Nothing a phone sends can name an approver.
- slot routes (`/guest/…`): open a slot, see who arrived, confirm, approve (household), cancel, end.
  The device that opened the slot holds its host key. Any device on the network can open one.
Both stay on the LAN: a plugin that exposes the board elsewhere must deny /guest and /api/guest.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import socket
import time
from collections.abc import AsyncIterator, Mapping
from typing import Protocol
from urllib.parse import quote

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from trainer import guest_pass as gp

_LOOPBACK = ("localhost", "127.", "::1", "[::1]")


def lan_ipv4() -> str | None:
    """This board's LAN address, without sending anything: a UDP socket 'connected' to a private
    address only picks the outgoing interface (works offline). None when there is no network."""
    for probe in ("10.255.255.255", "192.168.255.255"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((probe, 1))
                ip = s.getsockname()[0]
                if ip and not ip.startswith("127."):
                    return ip
        except OSError:
            continue
    return None


_PAGE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "guest_page")
_ASSETS = {"guest.js": "text/javascript; charset=utf-8", "guest.css": "text/css; charset=utf-8"}
_RETURN_MAX = 8192                       # a signed pass is ~1 KB; anything this big is not one
# /guest/answer-scan: a cap on the photo (as base64) and on the request around it,
# checked before anything is decoded. Twice /identity/scan's 8,000,000: that page shrinks its photo
# to 1200 px first, the guest pane (ui panes/guest.ts scanReply) sends the camera's photo as it is —
# ~12 MB of picture still fits, so no tablet photo that worked before is refused.
_SCAN_B64_MAX = 16_000_000
_SCAN_BODY_MAX = _SCAN_B64_MAX + 4096
# /guest/answer-text: the reply code's TEXT, scanned live by the tablet
# app. A reply code is ~300 characters; the cap is the signed pass's own (_RETURN_MAX), and the
# request around it is read no further than 64 KiB.
_TEXT_MAX = _RETURN_MAX
_TEXT_BODY_MAX = 65_536

# What the board's answer means, in the visitor's words (guest.js resultText says the same).
_DONE = {
    "ok": "Approved. Look at the board — the host adds you.",
    "ok_household": "Approved. Look at the board — someone who lives here confirms you.",
    "already_answered": "This code was already approved.",
    "bad_expiry": "Your phone's clock looks wrong. Check the time and try again.",
    "expired": "Your phone's clock looks wrong. Check the time and try again.",
    "wrong_venue": "This pass was made for a different board.",
    "nothing": "Nothing was approved. Try again.",
    "name_too_long": "That name is too long — 24 characters at most.",
    "name_chars": "That name has a character the board cannot show. Try plain letters.",
}
_DONE_OTHER = "That did not work. Ask for a new code at the board."


def _embed(data: dict) -> str:
    """JSON for a <script type="application/json"> block: a board name cannot close the tag."""
    return json.dumps(data).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _page(data: dict, state: str = "") -> str:
    with open(os.path.join(_PAGE_DIR, "guest.html"), encoding="utf-8") as fh:
        html = fh.read()
    for k, v in (("style_url", "/g/assets/guest.css"), ("script_url", "/g/assets/guest.js"),
                 ("state", state), ("form_hidden", " hidden" if state else ""), ("data", _embed(data))):
        html = html.replace("{{%s}}" % k, v)
    return html


def _parse_return(raw: str) -> dict | None:
    """The signer's event from the return path: as sent, once or twice URL-decoded."""
    from urllib.parse import unquote
    for cand in (raw, unquote(raw), unquote(unquote(raw))):
        try:
            evt = json.loads(cand)
        except ValueError:
            continue
        if isinstance(evt, dict):
            return evt
    return None


# A name the visitor can fix is a bad request with words; every other refusal keeps its 422.
_NAME_CODES = ("name_too_long", "name_chars")


class _Streamed(Protocol):
    """What _body_within reads of a request (a Starlette Request has both)."""
    @property
    def headers(self) -> Mapping[str, str]: ...
    def stream(self) -> AsyncIterator[bytes]: ...


async def _body_within(request: _Streamed, cap: int) -> bytes | None:
    """The request body, or None once it passes `cap` bytes — a declared length over the cap is
    refused before a byte is read, and a body that runs past it stops being read there."""
    declared = request.headers.get("content-length") or ""
    if declared.isdigit() and int(declared) > cap:
        return None
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > cap:
            return None
    return bytes(buf)


def _qr_text(image_b64: str) -> str | None:
    """The QR code's text in a base64 photo, or None. CPU work (an image decode and a QR search):
    the route runs it in a worker thread, never on the event loop."""
    from trainer.routes.identity import _decode_qr
    try:
        import cv2
        import numpy as np
        raw = base64.b64decode(image_b64, validate=False)
        from trainer.image_limits import refusal
        if refusal(raw) is not None:
            return None
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    except Exception:
        img = None
    return _decode_qr(img) if img is not None else None


def _safe_head(text: str) -> str | None:
    """The head of a refused reply code, for the decision log — only when it is shaped like one (a
    JSON object: a public key, a time, a name, a signature). Anything else may be a code that was
    never meant for this slot, such as someone's 12 words: the log (shipped to central) then gets
    its length only. What the code says is cut out: the name in it is a player's."""
    return re.sub(r'(:\s*")[^"]*', r"\1", text)[:40] if text.lstrip().startswith("{") else None


def _too_large() -> JSONResponse:
    return JSONResponse(status_code=413, content={"detail": "photo too large", "code": "too_large"})


def wrong_person_text(name: str | None) -> str:
    """The phone's words for a Renew code scanned by another Player ID."""
    return "This code is for %s — ask for a new code." % name if name else \
        "This code is for someone else — ask for a new code."


def _refused(e: gp.PassError, for_name: str | None = None) -> JSONResponse:
    if e.code == "wrong_person":
        # `detail` is for people (SIGNER_CONTRACT §8): the phone shows it as it is
        return JSONResponse(status_code=422, content={"detail": wrong_person_text(for_name), "code": e.code})
    if e.code in _NAME_CODES:
        return JSONResponse(status_code=400, content={"detail": _DONE[e.code], "code": e.code})
    return JSONResponse(status_code=422, content={"detail": e.code, "code": e.code})


NO_RESIDENT = "This board has no Player ID yet — the first one is added from Player ID, not here"
# A live household pass on a board with no PIN: the slot key, the member's phone, or a PIN set later.
HOUSEHOLD_END_REFUSED = (
    "This household pass can be ended from the board screen that added it, "
    "from the member's own phone, or after setting an admin PIN (Settings)."
)


def _ensure_residents(ctx) -> None:
    """Mint or renew resident passes when this board has a key. Never creates the key, and a
    disk error does not fail the request that advertised it. Not called at startup."""
    from trainer import pass_end
    pass_end.renew_residents(ctx, time.time())


# How each refusal of an end event is answered (the code is the same word in the decision log).
_END_STATUS = {"unknown_pass": 404, "wrong_signer": 403, "replayed": 409}


def code_fragment(ch, board_name: str) -> str:
    """The challenge as a URL fragment, so an app that scans the board's code has everything it
    needs with no network: `r` rig id, `g` guest key, `d` grant id, `h` 1 for a household slot,
    `n` the board's name, and `k` this board's public key when the board has one. A fragment
    never reaches a server: a phone camera still opens /g/<nonce>. A board without a key
    leaves `k` off: it advertises nothing new."""
    frag = "r=%s&g=%s&d=%s&h=%d&n=%s" % (quote(ch.rig_id, safe=""), ch.guest_pk, ch.grant_id,
                                          1 if ch.household else 0, quote(board_name, safe=""))
    pk = getattr(ch, "rig_pk", None)
    if isinstance(pk, str) and pk:
        frag += "&k=" + pk
    return frag


def _codes(ch) -> dict:
    """The digits the board shows. With a key, the prominent code is v2 and v1 rides along.
    Without a key, only today's v1 code, under `digits` — no new fields."""
    v1 = gp.check_digits(ch.guest_pk, ch.nonce, ch.rig_id, ch.grant_id)
    pk = getattr(ch, "rig_pk", None)
    if not isinstance(pk, str) or not pk:
        return {"digits": v1}
    from trainer.ocd_verify import check_digits_v2
    v2 = check_digits_v2(ch.guest_pk, ch.nonce, ch.rig_id, ch.grant_id, pk)
    return {"digits": v2, "digits_v1": v1, "digits_v2": v2}


# The decision log is shipped to central by telemetry and rides along with feedback, so a guest row
# names no npub, grant or end time — only that something happened, and why not.
# The log is shipped off the board, so a guest row must not carry who or when.
def mount(app, ctx, pipe):
    guests = ctx.guests
    _elog = ctx.elog
    # one source for the board's name (trainer.board_name): never the hostname
    from trainer.board_name import board_name as _board_name
    board_name = getattr(ctx, "board_name", None) or _board_name(ctx.rig_id)

    def _lan_url(request: Request, nonce: str) -> str:
        from trainer.json_body import host_and_port
        host = (request.headers.get("host") or "").strip()
        name, port = host_and_port(host, str(request.url.port or 8788))
        if not name or name.lower().startswith(_LOOPBACK):
            name = lan_ipv4() or name or "localhost"     # a code that says localhost cannot be scanned
        return "http://%s:%s/g/%s" % (name, port, nonce)

    # ── phone-facing (LAN) ───────────────────────────────────────────────────────────────────
    @app.get("/api/guest/v1/challenge/{nonce}")
    def guest_challenge(nonce: str):
        now = time.time()
        ch = guests.challenge(nonce, now)
        if ch is None:
            raise HTTPException(status_code=404, detail="no such guest slot (it lasts two minutes)")
        left = max(0, int(120 - (now - ch.opened)))
        return {**ch.public(), "board_name": board_name, "expires_s": left, **_codes(ch)}

    @app.post("/api/guest/v1/accept")
    async def guest_accept(request: Request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            body = {}
        # only `nonce` and `event` are read: a phone can not name an approver
        nonce = str(body.get("nonce", ""))
        try:
            guests.offer(nonce, body.get("event") or {}, time.time())
        except gp.PassError as e:
            _elog("guest_refused", reason=e.code)
            return _refused(e, guests.for_name(nonce))
        _elog("guest_arrived")
        return {"ok": True}

    @app.get("/api/guest/v1/pass/{grant_id}")
    def guest_pass_state(grant_id: str):
        """What became of a pass, for the phone that signed it (read-only): the app can list a
        pass that a resident then turned away. The state word only — no name, no
        npub, no time: the phone knows its own pass, anyone else learns one word about a random id."""
        return {"state": guests.pass_state(grant_id, time.time())}

    def _end_urls(request: Request) -> set:
        """The addresses this board answers its end route on: the Host the phone used, and the
        board's LAN IP and host names on the same port (its own LAN address or IP form)."""
        host = (request.headers.get("host") or "").strip().lower()
        name, _, port = host.rpartition(":") if host.count(":") == 1 else (host, "", "")
        port = port or str(request.url.port or "")
        hosts = {host} if host else set()
        for n in (lan_ipv4(), socket.gethostname(), socket.gethostname() + ".local"):
            if n:
                hosts.add(("%s:%s" % (n, port) if port else n).lower())
        return {"http://%s%s" % (h, gp.END_PATH) for h in hosts}

    @app.post("/api/guest/v1/end")
    async def guest_end_by_phone(request: Request):
        """A phone ends its own pass (a guest's or a member's) with a NIP-98 event its parent key
        signed. Every refusal is logged with its reason only."""
        try:
            body = await request.json()
        except ValueError:
            body = None
        evt = body.get("event") if isinstance(body, dict) else None
        now = time.time()
        evt = evt if isinstance(evt, dict) else {}
        if evt.get("kind") == 1703:
            from trainer import admins, pass_end
            tags = evt.get("tags")
            pass_id = next((str(t[1]) for t in tags if isinstance(t, list) and len(t) >= 2 and t[0] == "e"),
                           "") if isinstance(tags, list) else ""
            prior = guests.entry_by_event(pass_id) if pass_id else None
            was_live = prior is not None and prior.ended_ts is None and prior.aside is None
            try:
                pass_end.accept_player_end(ctx, evt, now)
            except pass_end.PassEndError as e:
                _elog("guest_end_refused", reason=e.code)
                return JSONResponse(status_code=_END_STATUS.get(e.code, 422),
                                    content={"detail": e.code, "code": e.code})
            _elog("guest_ended", why="phone")
            if was_live and prior is not None and prior.permanent:
                admins.admin_left(ctx, prior.parent_npub)
            return {"ok": True}
        urls = _end_urls(request)
        try:
            try:
                grant_id, signer = gp.check_end(evt, rig_id=ctx.rig_id, urls=urls, now=now)
                aside = False
            except gp.PassError as e:
                # A household pass from another board, kept aside here (a restore onto a new rig
                # id): its phone signs for the venue it knows. Checked in full against THAT venue;
                # the end is recorded, and the answer is the one the app clears (`unknown_pass`):
                # the pass was not live on this board (docs/SIGNER_CONTRACT.md §7).
                tags = evt.get("tags")
                d = next((str(t[1]) for t in tags if isinstance(t, list) and len(t) >= 2 and t[0] == "d"),
                         "") if isinstance(tags, list) else ""
                venue = guests.aside_venue(d) if e.code == "wrong_venue" else None
                if not venue:
                    raise
                grant_id, signer = gp.check_end(evt, rig_id=venue, urls=urls, now=now)
                aside = True
            prior = guests.entry(grant_id)
            was_live = prior is not None and prior.ended_ts is None and prior.aside is None
            ended = guests.end_by_parent(grant_id, signer, str(evt.get("id", "")).lower(), now)
            if aside:
                _elog("guest_ended", why="phone_aside")
                raise gp.PassError("unknown_pass")
        except gp.PassError as e:
            _elog("guest_end_refused", reason=e.code)
            return JSONResponse(status_code=_END_STATUS.get(e.code, 422), content={"detail": e.code, "code": e.code})
        _elog("guest_ended", why="phone")
        if was_live and getattr(ended, "permanent", False):
            from trainer import admins
            admins.admin_left(ctx, ended.parent_npub)
        return {"ok": True}

    # ── the page a visitor's phone opens (LAN only) ──────────────────────────────────────────
    # Nothing here is a secret: the pass is public. The device that opened the slot holds its
    # host key; any device on the network can open one.
    @app.get("/g/assets/{name}")
    def guest_asset(name: str):
        if name not in _ASSETS:
            raise HTTPException(status_code=404, detail="no such file")
        with open(os.path.join(_PAGE_DIR, name), "rb") as fh:
            return Response(fh.read(), media_type=_ASSETS[name], headers={"Cache-Control": "no-cache"})

    @app.get("/g/{nonce}", response_class=HTMLResponse)
    def guest_page(nonce: str, request: Request):
        now = time.time()
        ch = guests.challenge(nonce, now)
        if ch is None:
            state = '<p class="state">That code has expired. Ask for a new one at the board.</p>'
            return HTMLResponse(_page({"board_name": board_name}, state), status_code=410)
        host = (request.headers.get("host") or "").strip() or "localhost"
        data = {**ch.public(), "board_name": board_name, **_codes(ch),
                "expires_s": max(0, int(120 - (now - ch.opened))),
                "return_base": "%s://%s/g/%s/r/" % (request.url.scheme, host, nonce),
                "accept_url": "/api/guest/v1/accept"}
        return HTMLResponse(_page(data), headers={"Cache-Control": "no-store"})

    def _done(nonce: str, code: str) -> RedirectResponse:
        return RedirectResponse("/g/%s/done/%s" % (nonce, code), status_code=303)

    @app.get("/g/{nonce}/r/")
    def guest_return_empty(nonce: str):
        return _done(nonce, "nothing")                 # the signer came back without a pass

    @app.get("/g/{nonce}/r/{event:path}")
    def guest_return(nonce: str, event: str, request: Request):
        """The signer app opens this with the signed pass appended. Consumed on arrival, then a
        clean redirect: a reload or a link preview of the result URL changes nothing."""
        raw_path = request.scope.get("raw_path")
        raw = raw_path.decode("latin-1").split("/r/", 1)[1] if raw_path and b"/r/" in raw_path else event
        if len(raw) > _RETURN_MAX:
            _elog("guest_refused", reason="too_long")
            return _done(nonce, "too_long")
        evt = _parse_return(raw)
        if evt is None:
            _elog("guest_refused", reason="bad_event")
            return _done(nonce, "bad_event")
        try:
            p = guests.offer(nonce, evt, time.time())
        except gp.PassError as e:
            _elog("guest_refused", reason=e.code)
            return _done(nonce, e.code)
        _elog("guest_arrived")
        return _done(nonce, "ok_household" if p.permanent else "ok")

    @app.get("/g/{nonce}/done/{code}", response_class=HTMLResponse)
    def guest_done(nonce: str, code: str):
        text = _DONE.get(code, _DONE_OTHER)            # never echo the code itself
        if code == "wrong_person":                     # the name is the board's own, never the URL's
            text = wrong_person_text(guests.for_name(nonce))
        state = '<p class="state">%s</p>' % text.replace("&", "&amp;").replace("<", "&lt;")
        return HTMLResponse(_page({"board_name": board_name}, state))

    # Slot actions. The device that opened the slot holds its host key. Any device on the
    # network can open a slot.
    @app.post("/guest/open")
    async def guest_open(request: Request):
        """Open a slot: `{}` (or no body) for a guest, `{"household": true}` for someone who lives
        here — which needs a resident to approve, so a board with none says so."""
        raw = await request.body()
        try:
            body = json.loads(raw) if raw.strip() else {}
        except ValueError:
            body = {}
        household = isinstance(body, dict) and body.get("household") is True
        # Renew: `{"for": "<row name>"}` binds the slot to that row's Player
        # ID — looked up here, on the board, never taken from a phone. A name bound to no ID (a plain
        # player, a freed name) opens a plain guest code, as before.
        for_npub = for_name = None
        want = body.get("for") if isinstance(body, dict) and not household else None
        b = getattr(ctx, "bindings", None)
        if isinstance(want, str) and want.strip():
            w = want.strip()
            for_npub = b.npub_of(w) if b is not None else None
            for_name = b.display_of(for_npub) if (b is not None and for_npub) else None
            if for_npub is None:
                # fail closed: a closed row without a binding (a binding conflict, an old pass
                # record) still names its Player ID in its pass record — the newest guest pass,
                # else the household pass under that board name
                rec = guests.by_display(w) or guests.member(w)
                if rec is not None:
                    for_npub, for_name = rec.parent_npub, rec.display
        if guests.pending_rig_id:
            # a keys restore gives this board its old id at the next start: a pass signed now would
            # name the id it is about to drop
            return JSONResponse(status_code=409, content={
                "detail": "restart the board first: it takes its restored ID at the next start",
                "code": "restart_first"})
        if household and not ctx.residents():
            _elog("guest_refused", reason="no_resident")
            return JSONResponse(status_code=409, content={"detail": NO_RESIDENT, "code": "no_resident"})
        ch = guests.open_challenge(time.time(), household=household, for_npub=for_npub, for_name=for_name)
        if ch.rig_pk:
            _ensure_residents(ctx)
        _elog("guest_open", household=household, **({"renew": True} if for_npub else {}))
        lan_url = _lan_url(request, ch.nonce)
        code_url = lan_url + "#" + code_fragment(ch, board_name)
        qr_png = None
        try:
            import segno
            qr_png = segno.make(code_url).png_data_uri(scale=6, border=2)
        except Exception:
            pass                                         # no segno: the screen shows the address
        return {"nonce": ch.nonce, "grant_id": ch.grant_id, "qr_png": qr_png, "host_key": ch.host_key,
                **_codes(ch), "expires_s": 120,
                "household": household, "renew": for_name,
                # no internet route; the key stays so the shape does not change if that is decided otherwise
                "routes": {"lan_url": lan_url, "code_url": code_url, "internet_url": None}}

    @app.get("/guest/pending")
    def guest_pending():
        p = guests.pending(time.time())
        if p["state"] == "arrived" and (p["household"] or p.get("local_name")):
            from trainer import admins
            if ctx.admins is not None and ctx.admins.protected():
                # a PIN-protected board: the admins with a PIN approve, by PIN
                p["approve"], p["residents"] = "admin_pin", admins.pin_admins(ctx)
            elif p["household"] or ctx.residents():
                p["approve"] = "resident"
                p["residents"] = [{"npub": r["npub"], "name": r["name"]} for r in ctx.residents()]
        return p

    async def _json_object(request: Request) -> dict:
        """The request body as a JSON object, or a 400."""
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(status_code=400, detail="expected a JSON object") from None
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="expected a JSON object")
        return body

    async def _json_within(request: Request, cap: int):
        """The request's JSON object, None past the cap (said in the log), or a 400."""
        raw_body = await _body_within(request, cap)
        if raw_body is None:
            _elog("guest_refused", reason="too_large")
            return None
        try:
            body = json.loads(raw_body)
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="expected a JSON object")
        return body

    @app.post("/guest/answer-scan")
    async def guest_answer_scan(request: Request):
        body = await _json_within(request, _SCAN_BODY_MAX)
        if body is None:
            return _too_large()
        image_b64 = str(body.get("image_b64", ""))
        if len(image_b64) > _SCAN_B64_MAX:
            _elog("guest_refused", reason="too_large")
            return _too_large()
        try:
            raw = base64.b64decode(image_b64, validate=False)
        except Exception:
            raw = b""
        from trainer.image_limits import refusal
        if raw and refusal(raw) == "too_large":
            _elog("guest_refused", reason="too_large")
            return JSONResponse(status_code=413, content={"detail": "photo too large",
                                                          "code": "too_large"})
        text = await asyncio.to_thread(_qr_text, image_b64)
        return _offer_reply_text(str(body.get("nonce", "")), text)

    @app.post("/guest/answer-text")
    async def guest_answer_text(request: Request):
        """The reply code's TEXT, scanned live by the tablet app: the
        same checks, refusals and decision-log entries as the photo route after its decode."""
        body = await _json_within(request, _TEXT_BODY_MAX)
        if body is None:
            return _too_large()
        text = body.get("text")
        text = text.strip() if isinstance(text, str) else ""
        if len(text) > _TEXT_MAX:
            _elog("guest_refused", reason="too_large")
            return _too_large()
        return _offer_reply_text(str(body.get("nonce", "")), text)

    def _offer_reply_text(nonce: str, text: str | None):
        """A reply code's text, from a photo or a live scan: offered to the open slot, or refused."""
        if not text:
            return _refused(gp.PassError("no_code"))
        answer = None
        try:
            answer = json.loads(text)
            guests.offer_answer(nonce, answer, time.time())
        # PassError IS a ValueError: it must be caught first. If the ValueError branch
        # came first, every refusal of a decoded reply (expired, a clock off, a bad signature,
        # another board, a name the board cannot show) would be answered and logged as "bad_answer".
        except gp.PassError as e:
            if e.code == "bad_answer":           # a field missing or of the wrong type: say which shape
                _elog("guest_refused", reason=e.code, err=type(e.__context__).__name__,
                      text_len=len(text), text_head=_safe_head(text), keys=sorted(answer) if isinstance(answer, dict) else None)
            else:
                _elog("guest_refused", reason=e.code)
            return _refused(e, guests.for_name(nonce))
        except (ValueError, TypeError) as e:
            # not JSON at all. Say why: the text's length, its head when it
            # is shaped like a reply code (nothing secret in one), and the error's type.
            if guests.challenge(nonce, time.time()) is None:
                _elog("guest_refused", reason="unknown_challenge")
                return _refused(gp.PassError("unknown_challenge"))
            guests.note_bad_answer(nonce, time.time())
            _elog("guest_refused", reason="bad_answer", err=type(e).__name__,
                  text_len=len(text), text_head=_safe_head(text))
            return _refused(gp.PassError("bad_answer"))
        _elog("guest_arrived")
        return {"ok": True}

    def _key_here(npub) -> bool:
        """The arriving npub's own key is on this board: it is here already, under its name."""
        b = getattr(ctx, "bindings", None)
        name = b.display_of(npub) if (b is not None and npub) else None
        return name is not None and ctx.player_state(name) == "key"

    def _already_here():
        return JSONResponse(status_code=409, content={"detail": "already_here", "code": "already_here"})

    def _bind(g) -> None:
        """The pass's npub is bound to its board name from now on (trainer.bindings): the name stays
        theirs after the pass ends, and the npub gets it back on its next visit."""
        from trainer.bindings import BindingError
        b = getattr(ctx, "bindings", None)
        if b is None:
            return
        try:
            b.bind(g.display, g.parent_npub, "household" if g.permanent else "guest", ts=g.confirmed_ts)
        except BindingError as e:
            _elog("binding_conflict", code=e.code)

    def _guest_same_person_approval(request: Request, body: dict):
        """Taking a board-made name with a guest pass: the same approval as putting that person's
        own 12 words on the board. A PIN-protected board wants an admin's PIN; where someone lives
        a resident's tap; where nobody lives the host at the board is enough."""
        from trainer import admins
        who = admins.require_admin(request, ctx, "guest_same_person")
        once = admins.token_of(request) if who is not None else None
        if who is not None:
            return None, once
        residents = ctx.residents()
        if not residents:
            return None, None
        approver = next((r for r in residents if r["npub"] == body.get("approver")), None)
        if approver is None:
            return JSONResponse(status_code=403, content={
                "detail": "only someone who lives here can approve", "code": "not_a_resident"}), None
        return None, None

    @app.post("/guest/confirm")
    async def guest_confirm(request: Request):
        body = await _json_object(request)
        nonce = str(body.get("nonce", ""))
        if not guests.host_key_ok(nonce, body.get("host_key")):
            raise HTTPException(status_code=403, detail="only the device that opened this guest slot can add the guest")
        parent = guests.arrived_parent(nonce)
        if _key_here(parent):
            return _already_here()
        merge = body.get("merge") is True
        pending = guests.pending(time.time())
        display = pending.get("name") if pending.get("bound") else (body.get("display_name") or pending.get("name"))
        taking = bool(merge and display and parent and guests.board_made_name(str(display), parent)
                      and not pending.get("bound"))
        once = None
        if taking:
            refused, once = _guest_same_person_approval(request, body)
            if refused is not None:
                return refused
        try:
            g = guests.confirm(nonce, body.get("display_name"), time.time(), merge=taking)
        except gp.PassError as e:
            status = 409 if e.code in ("name_in_use", "needs_resident", "already_here") else 422
            return JSONResponse(status_code=status, content={"detail": e.code, "code": e.code})
        if taking:
            from trainer import board_ids
            board_ids.give_to_own_id(ctx, g.display, "same_person")
        _bind(g)
        if taking:
            _elog("guest_same_person", name=g.display)
        _elog("guest_confirmed", hours=round((g.exp - time.time()) / 3600, 1))
        if ctx.roster is not None and hasattr(ctx.roster, "remember_guest"):
            ctx.roster.remember_guest(g)
        if once is not None and ctx.admins is not None:
            ctx.admins.lock(once)
        return g.view(time.time())

    @app.post("/guest/household/approve")
    async def guest_household_approve(request: Request):
        """A resident tapped their name: the household pass that arrived goes on.

        The tap is never a field a phone can send: the device that opened the slot holds its
        host key, and any device on the network can open one. `approver` must be one of the
        board's residents (a key file or a live household pass) at the moment of the tap.
        Honest limit: a LAN client can call this route too — the same trust as the Control
        API's Unlink. The decision log names the approver by board name, never the pass;
        the grant and the approver's npub stay in the member's 0600 file."""
        from trainer import admins
        body = await _json_object(request)
        nonce = str(body.get("nonce", ""))
        if not guests.host_key_ok(nonce, body.get("host_key")):
            raise HTTPException(status_code=403, detail="only the device that opened this slot can approve")
        residents = ctx.residents()
        once = None
        who = admins.require_admin(request, ctx, "household_approve")   # before the arrival is used
        if who is not None:
            # a PIN-protected board: an admin's PIN approves, a tap does not
            approver = {"npub": who["npub"], "name": admins.shown_name(ctx, who)}
            once = admins.token_of(request)
        else:
            approver = next((r for r in residents if r["npub"] == body.get("approver")), None)
            if approver is None:
                return JSONResponse(status_code=403, content={"detail": "only someone who lives here can approve",
                                                              "code": "not_a_resident"})
        parent = guests.arrived_parent(nonce)
        if parent is not None and any(r["npub"] == parent for r in residents):
            return JSONResponse(status_code=409, content={"detail": "this ID already lives here",
                                                          "code": "already_resident"})
        try:
            g = guests.confirm_household(nonce, approver["npub"], body.get("display_name"), time.time(),
                                         merge=body.get("merge") is True)
        except gp.PassError as e:
            status = 409 if e.code in ("name_in_use", "local_name", "already_here") else 422
            return JSONResponse(status_code=status, content={"detail": e.code, "code": e.code})
        # "Same person" under a board-made ID nobody backed up: that key is set aside (never
        # deleted) and its binding retired, so the name is the arrival's own ID from now on
        from trainer import board_ids
        board_ids.give_to_own_id(ctx, g.display, "same_person")
        _bind(g)
        _elog("household_approved", approver=approver["name"])
        if ctx.roster is not None and hasattr(ctx.roster, "remember_household"):
            ctx.roster.remember_household(g)
        if once is not None and ctx.admins is not None:
            ctx.admins.lock(once)                           # a waiting request's token is used once
        return g.view(time.time())

    @app.post("/guest/cancel")
    async def guest_cancel(request: Request):
        body = await _json_object(request)
        if not guests.host_key_ok(str(body.get("nonce", "")), body.get("host_key")):
            raise HTTPException(status_code=403, detail="only the device that opened this guest slot can cancel it")
        guests.cancel(str(body.get("nonce", "")))
        return {"ok": True}

    @app.post("/guest/end")
    async def guest_end(request: Request):
        """End a pass (the record stays). A live guest pass may be ended by any device on the
        network. A live household pass needs the slot's host key, or an admin with the PIN.
        A household pass whose slot key is no longer on the board needs the PIN on a PIN
        board, and stays open on a board with no PIN.
        A household pass SET ASIDE (its venue is another board id) is
        no one's live pass here, so someone who lives here ends it — someone who moved out with a
        lost phone must not stay counted forever: `approver` names the
        resident who tapped, as in /guest/household/approve, and every set-aside pass of that
        person ends, since the Players line counts people. Honest limit: the same LAN trust as that
        tap (npubs are public); the hosted tunnel never carries /guest."""
        from trainer import admins
        body = await _json_object(request)
        now = time.time()
        gid = str(body.get("grant_id", ""))
        aside = guests.entry(gid)
        who = None
        if aside is not None and aside.permanent and aside.aside is None:
            host_ok = guests.grant_host_key_ok(gid, body.get("host_key"), body.get("nonce"))
            if not host_ok:
                # A pass whose slot key is gone (restored, or written before the key was kept)
                # keeps the earlier gate: the PIN on a PIN board, open otherwise.
                if guests.slot_key_held(gid) and not (ctx.admins is not None and ctx.admins.protected()):
                    raise HTTPException(status_code=403,
                                        detail=HOUSEHOLD_END_REFUSED)
                who = admins.require_admin(request, ctx, "household_end")
        elif aside is not None and aside.permanent:
            who = admins.require_admin(request, ctx, "household_end")
        if aside is not None and aside.aside is not None:
            approver = ({"npub": who["npub"], "name": admins.shown_name(ctx, who)} if who is not None else
                        next((r for r in ctx.residents() if r["npub"] == body.get("approver")), None))
            if approver is None:
                return JSONResponse(status_code=403, content={"detail": "only someone who lives here can remove this",
                                                              "code": "not_a_resident"})
            if aside.aside == "other_board":
                guests.supersede(aside.parent_npub, now)     # every set-aside pass of that person
            g = guests.entry(gid)
            if g is not None and g.ended_ts is None:         # "no_venue" / "restart": this one
                g = guests.end(gid, now)
            if g is None:
                raise HTTPException(status_code=404, detail="no such guest")
            _elog("household_aside_removed", by=approver["name"])
            return g.view(now)
        g = guests.end(gid, now)
        if g is None:
            raise HTTPException(status_code=404, detail="no such guest")
        _elog("guest_ended")
        if getattr(g, "permanent", False):
            admins.admin_left(ctx, g.parent_npub)      # a household admin's pass ended
        return g.view(time.time())

    @app.post("/settings/replace-key")
    def replace_board_key(request: Request):
        """Replace this board's key. An open board accepts the tap; a PIN board needs an admin."""
        from trainer import admins, pass_end
        admins.require_admin(request, ctx, "replace_board_key")
        try:
            done = pass_end.replace_board_key(ctx, time.time())
        except pass_end.PassEndError as e:
            return JSONResponse(status_code=409, content={"detail": e.code, "code": e.code})
        _elog("board_key_replaced", ends=done.get("ends", 0))
        # Every pass ends because the board key changed. The people stay and get new passes, so the
        # admins store is left alone.
        return {"ok": True, "ends": done.get("ends", 0)}

    @app.post("/guest/rescan-dismiss")
    async def guest_rescan_dismiss(request: Request):
        """Not now on one legacy Home pass. The hosted page cannot reach it."""
        try:
            body = await request.json()
        except ValueError:
            body = None
        grant = body.get("grant_id") if isinstance(body, dict) else None
        if not isinstance(grant, str) or not guests.dismiss_rescan_app(grant):
            return JSONResponse(status_code=404, content={"detail": "unknown_pass", "code": "unknown_pass"})
        return {"ok": True}

    @app.get("/guest/list")
    def guest_list():
        # new_board_id: how many people hold a household pass from another board id here (a plain
        # restore onto a new SD card) and need to scan once
        return {"guests": guests.list(time.time()), "new_board_id": guests.need_rescan()}
