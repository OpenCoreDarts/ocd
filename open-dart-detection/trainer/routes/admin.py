"""The board's owner and admins: /api/admin/v1/*, mounted by trainer.server.create_app.

Every route here is for the board's own screens: the hosted page gets 403 `at_board` (and the
bridge denies /api/admin outright). Bodies are read by hand, never through a pydantic model: a
validation error would echo the PIN it was given. No answer and no log line ever holds a PIN, a
verifier or a token other than the one an unlock hands out."""
from __future__ import annotations

import asyncio

from fastapi import Depends, Request
from fastapi.responses import JSONResponse

from trainer import admins as adm


def _err(status: int, code: str, detail: str, **extra):
    return JSONResponse(status_code=status, content={"code": code, "detail": detail, **extra})


PIN_TEXT = {"pin_form": "A PIN is 4 to 6 digits.",
            "pin_weak": "Choose a PIN that is not one digit repeated or digits counting up or down."}


def _device(request: Request) -> str:
    return request.client.host if request.client is not None else ""


def wait_text(s: int) -> str:
    if s > 60:
        return "Wrong PIN. Try again in %d minutes." % ((s + 59) // 60)
    if s == 60:
        return "Wrong PIN. Try again in 1 minute."
    return "Wrong PIN. Try again in %d seconds." % max(1, s)


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        return {}
    return b if isinstance(b, dict) else {}


def players(ctx) -> list[dict]:
    """Everyone with a Player ID on this board now: a key file (the board's own included) or a live
    household pass. Who may be added as an admin, or picked as the owner."""
    out, seen = [], set()
    ident_mod = getattr(ctx, "identity", None)
    b = getattr(ctx, "bindings", None)
    if ident_mod is not None and getattr(ident_mod, "AVAILABLE", False):
        for path in ident_mod.key_files(ctx.out_dir):
            ident = ident_mod.load_file(path)
            if ident is None or ident.npub in seen:
                continue
            name = b.display_of(ident.npub) if b is not None else None
            if not name:
                continue
            seen.add(ident.npub)
            out.append({"npub": ident.npub, "name": name})
    for r in ctx.residents():
        if r["npub"] not in seen:
            seen.add(r["npub"])
            out.append({"npub": r["npub"], "name": r["name"]})
    return sorted(out, key=lambda p: p["name"].lower())


def mount(app, ctx, pipe):
    A = "/api/admin/v1"

    def store() -> adm.Admins:
        assert ctx.admins is not None
        return ctx.admins

    def lines() -> list[dict]:
        a = store()
        out = []
        own = a.owner()
        if own is not None and "pin" not in a.suggested() and not a.protected() and own["how"] in ("update", "first_id"):
            who = adm.shown_name(ctx, {"npub": own["npub"], "name": (a.admin(own["npub"]) or {}).get("name")})
            if own["how"] == "update":
                text = ("%s owns this board (the earliest Player ID that lives here). "
                        "Change it in Settings → Admins." % who)
            else:
                text = "%s owns this board. Set a PIN so only admins can add Player IDs and change board settings." % who
            out.append({"id": "pin", "text": text})
        if a.reset_marked():
            out.append({"id": "reset", "text": "Admins were reset on the Pi."})
        return out

    def state(request: Request | None = None) -> dict:
        a = store()
        v = a.view()
        for r in v["admins"]:
            r["name"] = adm.shown_name(ctx, r)
        you = a.token_admin(adm.token_of(request)) if request is not None else None
        v.update({"players": players(ctx), "lines": lines(),
                  "pin_keep_s": adm.TOKEN_IDLE_S,
                  "you": {"npub": you["npub"], "name": adm.shown_name(ctx, you), "owner": you["owner"]} if you else None})
        return v

    def owner_gate(request: Request, action: str, *, fresh: bool = False):
        """Owner-only actions: the owner's PIN on a protected board; a tap on the board's own screen
        on an open one."""
        who = adm.require_admin(request, ctx, action, fresh=fresh)
        if who is not None and not who["owner"]:
            return _err(403, "owner_only", "Only the owner can do this.")
        return None

    @app.exception_handler(adm.AdminRefusal)
    async def _refused(_request, exc: adm.AdminRefusal):
        return exc.response

    @app.exception_handler(adm.DamagedStore)
    async def _damaged(_request, _exc: adm.DamagedStore):
        return adm.damaged_store_response()

    def board_screen_only(request: Request) -> None:
        """Every admin route: the board's own screens only, never the hosted page."""
        if adm.is_hosted(request):
            raise adm.AdminRefusal(adm.at_board())

    LAN = [Depends(board_screen_only)]

    @app.post(A + "/power-check", dependencies=LAN)
    def admin_power_check(request: Request):
        """ocd-dartswitch asks this on loopback before it shuts a PIN-protected board down.

        The hosted page is refused first, like every other admin route. Then only
        loopback is answered. No token is echoed. An open board answers ok. A PIN board
        answers ok only for a live admin token, and 409 otherwise."""
        host = request.client.host if request.client is not None else None
        if host not in ("127.0.0.1", "::1"):
            return _err(403, "loopback", "The board checks this itself.")
        if store().damaged():
            adm.require_admin(request, ctx, "power")
        if not store().protected():
            return {"ok": True, "protected": False}
        adm.require_admin(request, ctx, "power")
        return {"ok": True, "protected": True}

    @app.post(A + "/power-pin", dependencies=LAN)
    async def admin_power_pin(request: Request):
        """ocd-dartswitch asks this on loopback with the PIN the switch page or the board app was given.

        The hosted page is refused first, like every other admin route. Then only loopback is
        answered, and that check happens before the body is read, so a request from the LAN
        cannot spend a try. The body may name the original client address; only this loopback
        caller is trusted with that field, so the lockout counts the device that asked the
        switch. An open board answers ok and does not look at the PIN. A blank PIN
        is not a try. Any other PIN goes through ``check_pin_any``, so a miss counts toward the
        same persisted lockout as an unlock and a wait is honoured. The PIN is never logged
        and never echoed. Every refusal is 403, so ocd-dartswitch has one status to read."""
        host = request.client.host if request.client is not None else None
        if host not in ("127.0.0.1", "::1"):
            return _err(403, "loopback", "The board checks this itself.")
        if store().damaged():
            return _err(409, "admin_store_damaged", adm.DAMAGED_SENTENCE)
        if not store().protected():
            return {"ok": True, "protected": False}
        b = await _body(request)
        pin = b.get("pin")
        if isinstance(pin, str):
            pin = pin.strip()
        if not isinstance(pin, str) or not pin:
            return _err(403, "admin_pin", adm.ASK_PIN, seconds=0)
        device = host or ""
        forwarded = b.get("client")
        if isinstance(forwarded, str) and forwarded.strip():
            device = forwarded.strip()
        result, wait = await asyncio.to_thread(store().check_pin_any, pin, device=device)
        if result in ("ok", "no_pin"):
            return {"ok": True, "protected": result == "ok"}
        if result == "wait":
            return _err(403, "wait", wait_text(wait), seconds=wait, wait_s=wait)
        return _err(403, "wrong_pin", "Wrong PIN.", seconds=0)

    @app.get(A + "/state", dependencies=LAN)
    def admin_state(request: Request):
        return state(request)

    @app.post(A + "/unlock", dependencies=LAN)
    async def admin_unlock(request: Request):
        """{npub, pin, for: "admin" | "leave_play", action} → a token (in memory, trainer.admins.TOKEN_IDLE_S from its
        last use); a `leave_play` unlock answers ok and no token: it approves nothing. `action`: what the refusal
        named; what asks every time takes only a PIN typed for it."""
        b = await _body(request)
        if store().damaged():
            return adm.damaged_store_response()
        npub, pin, purpose = b.get("npub"), b.get("pin"), b.get("for") or "admin"
        result, wait = await asyncio.to_thread(
            store().check_pin, npub if isinstance(npub, str) else None, pin,
            device=_device(request))
        if result == "wait":
            return _err(429, "pin_wait", wait_text(wait), wait_s=wait)
        if result == "wrong":
            return _err(403, "wrong_pin", "Wrong PIN.")
        if result != "ok":
            return _err(409, "no_pin", "This admin has no PIN.")
        if purpose == "leave_play":
            ctx.elog("admin_unlock", purpose="leave_play")
            return {"ok": True}
        action = b.get("action")
        tok, exp = store().issue(str(npub), action if isinstance(action, str) else "")
        who = store().admin(npub) or {"npub": npub, "name": ""}
        return {"token": tok, "expires_s": exp,
                "admin": {"npub": npub, "name": adm.shown_name(ctx, who), "owner": who.get("owner", False)}}

    @app.post(A + "/lock", dependencies=LAN)
    def admin_lock(request: Request):
        store().lock(adm.token_of(request))
        return {"ok": True}

    @app.post(A + "/claim", dependencies=LAN)
    async def admin_claim(request: Request):
        """"Who owns this board? Pick your name." — only while there is no owner, and only a player
        with a Player ID here (`how: "claimed"`). A PIN-protected board needs an admin's token:
        a board can be protected while it has no owner."""
        b = await _body(request)
        if store().damaged():
            return adm.damaged_store_response()
        adm.require_admin(request, ctx, "owner")
        if store().owner() is not None:
            return _err(409, "has_owner", "This board already has an owner.")
        p = next((p for p in players(ctx) if p["npub"] == b.get("npub")), None)
        if p is None:
            return _err(422, "not_a_player", "Pick a player with a Player ID on this board.")
        store().set_owner(p["npub"], p["name"], "claimed")
        ctx.elog("admin_owner_set", how="claimed", owner=p["name"])
        return state(request)

    @app.post(A + "/pin", dependencies=LAN)
    async def admin_pin(request: Request):
        """Set a PIN. On an open board the OWNER's first PIN is open, and no other PIN can be the
        first. Every other PIN needs an admin's session: your own (Change my PIN), or any admin's
        for someone who has none yet (a new admin, after a reset or after protection was off)."""
        b = await _body(request)
        a = store()
        if a.damaged():
            return adm.damaged_store_response()
        npub, pin = b.get("npub"), b.get("pin")
        row = a.admin(npub if isinstance(npub, str) else None)
        if row is None:
            return _err(422, "not_an_admin", "Only an admin has a PIN.")
        code = adm.pin_problem(pin)
        if code is not None:
            return _err(422, code, PIN_TEXT[code])
        if not a.protected():
            if not row["owner"]:
                return _err(409, "owner_first", "The owner sets the first PIN.")
        else:
            who = adm.require_admin(request, ctx, "admin_pin", fresh=row["has_pin"])
            assert who is not None
            if row["has_pin"] and who["npub"] != row["npub"]:
                return _err(403, "not_yours", "Reset another admin's PIN with Reset PIN.")
        a.set_pin(row["npub"], pin, keep_token=adm.token_of(request))
        ctx.elog("admin_pin_set", admin=adm.shown_name(ctx, row))
        return state(request)

    @app.post(A + "/pin/reset", dependencies=LAN)
    async def admin_pin_reset(request: Request):
        """Reset another admin's PIN (a forgotten one, the owner's included): any OTHER admin's
        session; the new PIN is typed in the same call."""
        b = await _body(request)
        a = store()
        if not a.protected():
            return _err(409, "no_pin", "No admin has a PIN on this board.")
        who = adm.require_admin(request, ctx, "admin_pin_reset", fresh=True)
        assert who is not None
        row = a.admin(b.get("npub") if isinstance(b.get("npub"), str) else None)
        if row is None:
            return _err(422, "not_an_admin", "Only an admin has a PIN.")
        if row["npub"] == who["npub"]:
            return _err(403, "other_admin", "Another admin resets your PIN. Change your own with Change my PIN.")
        code = adm.pin_problem(b.get("pin"))
        if code is not None:
            return _err(422, code, PIN_TEXT[code])
        a.set_pin(row["npub"], b.get("pin"))
        ctx.elog("admin_pin_reset", admin=adm.shown_name(ctx, row), by=adm.shown_name(ctx, who))
        return state(request)

    @app.post(A + "/admins/add", dependencies=LAN)
    async def admin_add(request: Request):
        b = await _body(request)
        refused = owner_gate(request, "admin_add")
        if refused is not None:
            return refused
        p = next((p for p in players(ctx) if p["npub"] == b.get("npub")), None)
        if p is None:
            return _err(422, "not_a_player", "Pick a player with a Player ID on this board.")
        own = store().owner()
        store().add_admin(p["npub"], p["name"], by=own["npub"] if own else None)
        ctx.elog("admin_added", admin=p["name"])
        return state(request)

    @app.post(A + "/admins/remove", dependencies=LAN)
    async def admin_remove(request: Request):
        b = await _body(request)
        refused = owner_gate(request, "admin_remove")
        if refused is not None:
            return refused
        a = store()
        row = a.admin(b.get("npub") if isinstance(b.get("npub"), str) else None)
        if row is None:
            return _err(404, "not_an_admin", "That player is not an admin.")
        if row["owner"]:
            return _err(409, "is_owner", "Make someone else the owner first.")
        a.remove_admin(row["npub"])
        ctx.elog("admin_removed", admin=adm.shown_name(ctx, row))
        return state(request)

    @app.post(A + "/owner", dependencies=LAN)
    async def admin_owner(request: Request):
        """Make owner: the owner's PIN (a tap while no PIN is set), `how: "handover"`."""
        b = await _body(request)
        refused = owner_gate(request, "admin_owner")
        if refused is not None:
            return refused
        a = store()
        target = a.admin(b.get("npub") if isinstance(b.get("npub"), str) else None) \
            or next((p for p in players(ctx) if p["npub"] == b.get("npub")), None)
        if target is None:
            return _err(422, "not_a_player", "Pick a player with a Player ID on this board.")
        a.set_owner(target["npub"], adm.shown_name(ctx, target), "handover")
        ctx.elog("admin_owner_set", how="handover", owner=adm.shown_name(ctx, target))
        return state(request)

    @app.post(A + "/protection/off", dependencies=LAN)
    def admin_protection_off(request: Request):
        """Turn off PIN protection (the owner): every PIN is cleared, the owner and the list stay."""
        refused = owner_gate(request, "protection_off", fresh=True)
        if refused is not None:
            return refused
        if store().protected():
            store().clear_pins()
            ctx.elog("admin_protection_off")
        return state(request)

    @app.post(A + "/lock_on_play", dependencies=LAN)
    async def admin_lock_on_play(request: Request):
        """Lock the board's screens on Play: a board setting, so it needs a PIN on the board;
        an admin's session sets it."""
        b = await _body(request)
        if not store().protected():
            return _err(409, "needs_pin", "Set a PIN first: this lock unlocks with an admin's PIN.")
        adm.require_admin(request, ctx, "screens_lock")
        store().set_lock_on_play(b.get("on") is True)
        ctx.elog("admin_lock_on_play", on=b.get("on") is True)
        return state(request)

    @app.post(A + "/dismiss", dependencies=LAN)
    async def admin_dismiss(request: Request):
        """A one-time line was answered: "pin" (Not now on the owner line) or "reset"."""
        b = await _body(request)
        if store().damaged():
            return adm.damaged_store_response()
        what = b.get("what")
        if what == "reset":
            store().clear_reset_mark()
        elif what == "pin":
            store().dismiss("pin")
        else:
            return _err(422, "unknown_line", "Unknown line.")
        return state(request)

    # ── copy admins and settings to another board ─────────────────────────────────────────────
    import secrets as _secrets
    import time as _time

    codes = adm.CopyCodes(lambda: store().clock())
    previews: dict = {}

    def _lan_board(address: str) -> str | None:
        """A literal RFC1918 IPv4 host:port of another board, or None.

        One leading http:// is stripped. No hostnames, no loopback, no link-local, no public
        address, no CGNAT (100.64/10), no leading zeros. The port is required, 1 to 65535.
        """
        address = address.strip()
        low = address.lower()
        if low.startswith("https://"):
            return None
        if low.startswith("http://"):
            address = address[len("http://"):]
        address = address.rstrip("/")
        if "/" in address or address.count(":") != 1:
            return None
        host, port_s = address.split(":", 1)
        if not (port_s.isascii() and port_s.isdigit()) or (len(port_s) > 1 and port_s[0] == "0"):
            return None
        port = int(port_s)
        if port < 1 or port > 65535:
            return None
        parts = host.split(".")
        if len(parts) != 4:
            return None
        nums = []
        for part in parts:
            if not (part.isascii() and part.isdigit()) or (len(part) > 1 and part[0] == "0"):
                return None
            n = int(part)
            if n > 255:
                return None
            nums.append(n)
        a, b = nums[0], nums[1]
        if a == 10 or (a == 172 and 16 <= b <= 31) or (a == 192 and b == 168):
            return "%s:%s" % (host, port_s)
        return None

    def _address(request: Request) -> str:
        from trainer.routes.guest import _LOOPBACK, lan_ipv4
        from trainer.json_body import host_and_port
        host = (request.headers.get("host") or "").strip()
        name, port = host_and_port(host, str(request.url.port or 8788))
        if not name or name.lower().startswith(_LOOPBACK):
            name = lan_ipv4() or name or "localhost"
        addr = "%s:%s" % (name, port)
        if _lan_board(addr) is not None:
            return addr
        lan = lan_ipv4()
        if lan:
            return "%s:%s" % (lan, port)
        # no LAN IPv4: keep the host as it came
        return addr

    def _copy_body() -> dict:
        from trainer.model_sync import model_pin_enabled
        a = store()
        exp = a.export()
        for r in exp["admins"]:
            r["name"] = adm.shown_name(ctx, r)
        pref = ctx.model_pref
        model = None if pref is None or model_pin_enabled() else pref.as_dict()
        photos = None if ctx.photo_pref is None else bool(ctx.photo_pref.stored)
        return {"v": 1, "board": str(ctx.board_name or ctx.rig_id), "admins": exp,
                "groups": [{"hash": g["hash"], "name": g.get("name", "")} for g in ctx.groups.list()],
                "model": model, "send_dart_photos": photos}

    def _clean_copy(raw) -> dict | None:
        if not isinstance(raw, dict) or raw.get("v") != 1 or not isinstance(raw.get("admins"), dict):
            return None
        ad = raw["admins"]
        rows = []
        seen = set()
        for r in ad.get("admins") or []:
            if isinstance(r, dict) and isinstance(r.get("npub"), str) and r["npub"].startswith("npub1"):
                if r["npub"] in seen:
                    return None
                seen.add(r["npub"])
                raw_pin = r.get("pin")
                pin = adm.clean_verifier(raw_pin) if raw_pin is not None else None
                if raw_pin is not None and pin is None:
                    return None
                rows.append({"npub": r["npub"], "name": str(r.get("name") or "")[:64],
                             "since": adm._safe_int(r.get("since"), 0), "pin": pin})
        own = ad.get("owner")
        owner = {"npub": own["npub"]} if isinstance(own, dict) and isinstance(own.get("npub"), str) \
            and own["npub"].startswith("npub1") else None
        groups = [{"hash": str(g.get("hash")), "name": str(g.get("name") or "")[:64]}
                  for g in raw.get("groups") or [] if isinstance(g, dict) and g.get("hash")]
        m = raw.get("model")
        model = None
        if isinstance(m, dict):
            from trainer.model_version import version_ok
            ver = str(m.get("version") or "")
            mode = str(m.get("mode") or "stable")
            # The same string model sync later puts in a URL. Drop one that is not an id.
            if ver and not version_ok(ver):
                mode, ver = "stable", ""
            model = {"mode": mode, "version": ver}
        photos = raw.get("send_dart_photos")
        if photos is not None and not isinstance(photos, bool):
            photos = None
        return {"board": str(raw.get("board") or "")[:64],
                "admins": {"owner": owner, "admins": rows, "lock_on_play": ad.get("lock_on_play") is True},
                "groups": groups, "model": model, "send_dart_photos": photos}

    def _words(copy: dict) -> str:
        from trainer.model_sync import model_pin_enabled
        rows = copy["admins"]["admins"]
        own = copy["admins"]["owner"]
        owner = next((r["name"] for r in rows if own and r["npub"] == own["npub"]), None)
        m = copy["model"]
        if model_pin_enabled():
            model = "locked on this board"
        elif m is None:
            model = "unchanged"
        else:
            model = "version %s" % m["version"] if m["mode"] == "manual" and m["version"] else "stable"
        words = " · ".join([
            "Owner: %s" % (owner or "none"),
            "Admins: %s" % (", ".join(r["name"] for r in rows) or "none"),
            "Lock on Play: %s" % ("on" if copy["admins"]["lock_on_play"] else "off"),
            "Groups: %s" % (", ".join(g["name"] for g in copy["groups"]) or "none"),
            "Model: %s" % model])
        photos = copy.get("send_dart_photos")
        pref = ctx.photo_pref
        if (photos is False and pref is not None and not pref.fixed()
                and pref.stored):
            words = words + " · Dart photos: off"
        return words

    @app.post(A + "/copy", dependencies=LAN)
    def admin_copy_make(request: Request):
        """Copy to another board (source, an admin's PIN when protected): a one-time code."""
        adm.require_admin(request, ctx, "admin_copy")
        code = codes.make()
        addr = _address(request)
        url = "http://%s%s/copy/%s" % (addr, A, code)
        qr_png = None
        try:
            import segno
            qr_png = segno.make(url).png_data_uri(scale=6, border=2)
        except Exception:
            pass
        ctx.elog("admin_copy_code")
        return {"code": code, "address": addr, "url": url, "qr_png": qr_png, "expires_s": adm.COPY_TTL_S}

    @app.post(A + "/copy/from", dependencies=LAN)
    async def admin_copy_from(request: Request):
        """Copy from another board (target): this board fetches the copy and says what would change.

        The admin gate runs before the fetch, so a PIN board cannot be used to scan addresses.
        A closed port and a port that is not a board answer the same way.
        """
        adm.require_admin(request, ctx, "admin_copy")
        b = await _body(request)
        address = _lan_board(str(b.get("address") or ""))
        code = str(b.get("code") or "").strip().upper().replace(" ", "").replace("-", "")
        if address is None:
            return _err(422, "bad_address", "Type the other board's address, like 192.168.1.20:8788.")
        if len(code) == 8 and all(ch in adm.COPY_ALPHABET for ch in code):
            return _err(409, "update_both_boards", adm.COPY_UPDATE_BOTH)
        if not adm.copy_code_ok(code):
            return _err(422, "bad_code", "The code is 12 letters and digits.")
        fetch = getattr(ctx, "admin_copy_fetch", None) or adm.fetch_copy
        unreachable = _err(502, "unreachable", "The other board did not answer. Check the address.")
        update = _err(409, "update_both_boards", adm.COPY_UPDATE_BOTH)
        import json as _json

        def _ask(url, payload):
            try:
                return fetch(url, payload)
            except TypeError:
                return fetch(url)

        try:
            bstatus, braw = await asyncio.to_thread(
                _ask, "http://%s%s/copy/begin" % (address, A), b"{}")
        except Exception:
            return unreachable
        if bstatus == 429:
            return _err(429, "slow_down", "Too many wrong codes. Wait a minute.")
        if bstatus in (404, 405):
            return update
        if bstatus != 200 or len(braw) > adm.COPY_MAX_BYTES:
            return unreachable
        try:
            began = _json.loads(braw)
        except ValueError:
            return unreachable
        if not isinstance(began, dict) or began.get("v") != adm.COPY_PROTOCOL:
            return update
        if not began.get("salt"):
            return _err(404, "copy_gone",
                        "That code is not valid any more. Make a new one on the other board.")
        try:
            import base64 as _b64
            salt = _b64.b64decode(str(began.get("salt") or ""), validate=True)
        except Exception:
            return update
        if len(salt) != 16:
            return update
        lookup = await asyncio.to_thread(adm.copy_lookup_id, code, salt)
        body = _json.dumps({"v": adm.COPY_PROTOCOL, "salt": began["salt"]}, separators=(",", ":")).encode()
        try:
            status, raw = await asyncio.to_thread(
                _ask, "http://%s%s/copy/%s" % (address, A, lookup), body)
        except Exception:
            return unreachable
        if status == 429:
            return _err(429, "slow_down", "Too many wrong codes. Wait a minute.")
        if len(raw) > adm.COPY_MAX_BYTES:
            return unreachable
        try:
            outer = _json.loads(raw)
        except ValueError:
            outer = None
        code_name = outer.get("code") if isinstance(outer, dict) else None
        if code_name == "slow_down":
            return _err(429, "slow_down", "Too many wrong codes. Wait a minute.")
        if code_name == "update_both_boards" or status == 409:
            return update
        if status != 200:
            if code_name == "copy_gone":
                return _err(404, "copy_gone",
                            "That code is not valid any more. Make a new one on the other board.")
            return unreachable
        version = adm.copy_envelope_version(raw)
        if version is None:
            return unreachable
        if version != adm.COPY_PROTOCOL:
            return update
        try:
            parsed = await asyncio.to_thread(adm.open_copy, raw, code)
        except adm.CopyCryptoError as e:
            return _err(501, "no_crypto", str(e))
        copy = _clean_copy(parsed)
        if copy is None:
            return unreachable
        now = _time.time()
        for k in [k for k, v in previews.items() if v["exp"] < now]:
            del previews[k]
        pid = _secrets.token_hex(16)
        previews[pid] = {"copy": copy, "exp": now + adm.COPY_TTL_S}
        rows = copy["admins"]["admins"]
        own = copy["admins"]["owner"]
        return {"preview_id": pid, "words": _words(copy),
                "preview": {"board": copy["board"],
                            "owner": next((r["name"] for r in rows if own and r["npub"] == own["npub"]), None),
                            "admins": [r["name"] for r in rows],
                            "lock_on_play": copy["admins"]["lock_on_play"],
                            "groups": [g["name"] for g in copy["groups"]], "model": copy["model"]}}

    @app.post(A + "/copy/apply", dependencies=LAN)
    async def admin_copy_apply(request: Request):
        """Copy: the target's admin PIN when it is protected, open when it is not. The last
        copy wins: its owner and admins replace this board's."""
        b = await _body(request)
        adm.require_admin(request, ctx, "admin_copy")
        p = previews.pop(str(b.get("preview_id") or ""), None)
        if p is None or p["exp"] < _time.time():
            return _err(404, "copy_gone", "That took too long. Fetch the copy again.")
        copy = p["copy"]
        try:
            store().apply_copy(copy["admins"], copy["board"])
        except ValueError:
            return _err(502, "unreachable", "The other board did not answer. Check the address.")
        for g in copy["groups"]:
            ctx.groups.add_hash(g["hash"], g["name"])
        from trainer.model_sync import model_pin_enabled
        if copy["model"] is not None and ctx.model_pref is not None and not model_pin_enabled():
            ctx.model_pref.set(copy["model"]["mode"], copy["model"]["version"])   # as /models/select does
            if ctx.model_sync is not None:
                ctx.model_sync.wake()
        if copy.get("send_dart_photos") is False and ctx.photo_pref is not None:
            if not ctx.photo_pref.fixed():
                ctx.photo_pref.set(False)
                from trainer.photo_pref import sending_turned_off
                sending_turned_off(ctx)
        ctx.elog("admin_copied", board=copy["board"])
        return state(request)

    @app.post(A + "/copy/begin", dependencies=LAN)
    def admin_copy_begin():
        """The salt of the live copy, so the other board can look the code up. No code is returned."""
        salt = codes.live_salt()
        import base64 as _b64
        return {"v": adm.COPY_PROTOCOL,
                "salt": None if salt is None else _b64.b64encode(salt).decode("ascii")}

    @app.get(A + "/copy/{code}", dependencies=LAN)
    def admin_copy_page(code: str):
        """The QR names this address and the one-time code. Opening it shows how to use the
        code on the other board. It does not hand out the copy: that stays a POST of the
        lookup token. A lookup token is not a 12-character code, so GET of one stays refused."""
        from fastapi.responses import HTMLResponse, JSONResponse
        raw = (code or "").strip().upper()
        if not adm.copy_code_ok(raw):
            return JSONResponse(status_code=405, content={"detail": "Method Not Allowed"})
        page = ("<!doctype html><meta charset=utf-8><title>Copy this board</title>"
                "<p>On the other board, open Copy from another board, type this board's address, "
                "and enter the code <strong>%s</strong>.</p>" % raw)
        return HTMLResponse(page)

    @app.post(A + "/copy/{code}", dependencies=LAN)
    async def admin_copy_get(code: str, request: Request):
        """The encrypted copy, for a live lookup token only, once. Registered after /copy/from,
        /copy/apply and /copy/begin so literal paths win. POST so JsonBodyGuard enforces Origin and
        Content-Type: application/json against cross-origin DoS of the retry budget. Holds PIN
        verifiers inside AES-256-GCM keyed from the one-time code, never a PIN, a key, a token or
        a Player ID."""
        b = await _body(request)
        if b.get("v") != adm.COPY_PROTOCOL:
            return _err(409, "update_both_boards", adm.COPY_UPDATE_BOTH)
        import base64 as _b64
        try:
            salt = _b64.b64decode(str(b.get("salt") or ""), validate=True)
        except Exception:
            salt = b""
        got, secret, held = codes.take(code, device=_device(request), salt=salt if len(salt) == 16 else b"")
        if got == "slow_down":
            return _err(429, "slow_down", "Too many wrong codes. Wait a minute.")
        if got != "ok" or secret is None or held is None:
            return _err(404, "copy_gone", "That code is not valid any more. Make a new one on the other board.")
        try:
            blob = adm.seal_copy(_copy_body(), secret, held)
        except adm.CopyCryptoError as e:
            return _err(501, "no_crypto", str(e))
        ctx.elog("admin_copy_sent")
        from fastapi.responses import Response
        return Response(content=blob, media_type="application/json")
