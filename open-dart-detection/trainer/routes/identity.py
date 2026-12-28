"""Identity, roster and group routes - mounted by trainer.server.create_app."""
import asyncio
import json
import re
import secrets
import time
import threading

from fastapi import HTTPException
from fastapi.responses import JSONResponse, Response

from fastapi import Request

from trainer.schemas import (IdentityNew, IdentityImport, IdentityScan, IdentityScanText, IdentityForget, IdentityRename,
                             IdentityApprove, IdentityNudge, IdentityRestoreReq, IdentityBackup, IdentityBackupShow, IdentityFree,
                             RosterPlayer, RosterColor, RosterCheckout, RosterCorrection,
                             RosterGlobal, RosterSharing, RosterStats, GroupJoin, GroupRemove,
                             PlayerGroupJoin, PlayerGroupLeave)
from trainer import admins, board_ids, boards, send_consent
from trainer.archive_limits import MAX_ARCHIVE_BYTES
from trainer.stats.restore import restore_into

# Ciphertext cap for POST /identity/archive/import. Content-Length is checked
# before the body is read; a stream that runs past the cap stops there.
_ARCHIVE_CAP = MAX_ARCHIVE_BYTES


def _archive_modules():
    """Envelope plus export and restore. Called from the archive routes, never at startup.

    ImportError means cryptography is not installed. The routes turn that into 501.
    """
    from trainer import archive_envelope as env
    from trainer.stats import export_events
    from trainer.stats import restore_events
    return env, export_events, restore_events


def _as_dict(value: object) -> "dict[str, object] | None":
    if type(value) is not dict:
        return None
    out: dict[str, object] = {}
    for key, item in value.items():
        if type(key) is not str:
            return None
        out[key] = item
    return out


def _archive_json(status: int, code: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"code": code, "detail": code})


_NO_STORE = {"Cache-Control": "no-store"}


def _key_refuse(status: int, code: str, content: "dict | None" = None) -> JSONResponse:
    """One archive-key refusal. The key itself is never in the body. Browsers must not cache it."""
    body = {"code": code, "detail": code} if content is None else content
    return JSONResponse(status_code=status, content=body, headers=_NO_STORE)


async def _archive_body(request, cap: int) -> "bytes | None":
    """The ciphertext, or None once it passes ``cap``. A declared length over the cap is
    refused before a byte is read, and a body that runs past it stops being read there."""
    declared = request.headers.get("content-length") or ""
    if declared.isdigit() and int(declared) > cap:
        return None
    buf = bytearray()
    async for chunk in request.stream():
        if len(buf) + len(chunk) > cap:
            return None
        buf += chunk
    return bytes(buf)

# /identity/scan-text: 24 words are ~220 characters, a raw key 63; anything this long is not an ID.
_SCAN_TEXT_MAX = 4096

# A board-made ID's 12 words go only to the screen that asked: the ask
# answers a display token (in memory only, never logged), good for ONE showing within DISPLAY_TTL_S;
# the showing screen then has SHOWN_TTL_S to say "I wrote them down" with the same token.
DISPLAY_TTL_S = 90
SHOWN_TTL_S = 15 * 60


def _decode_qr(img) -> "str | None":
    """First decodable QR payload in a photo, or None.

    Two decoders, best first. cv2's own QRCodeDetector is weak: measured over 2632 freshly
    generated 12-word mnemonics rendered as clean, undamaged QRs, it failed to read **2.28%**
    of them even through the whole candidate ladder below — and the misses are not random
    noise, they cluster in QR versions 4-5 (33x33 and 37x37 modules), exactly the size a
    12-word mnemonic produces. A real photo of a screen can only be worse than the synthetic
    images that measurement used.

    OpenCV's contrib WeChat detector reads **all 60** of a corpus collected from those misses,
    and does it in ~2 ms against ~56 ms for the full ladder (it succeeds immediately instead
    of grinding every candidate). It ships in Debian's `python3-opencv` on every OS the rig
    supports — verified bookworm 4.6.0, trixie 4.10.0 and noble 4.6.0 — and needs no model
    files, so the no-argument constructor is enough. It is still probed rather than assumed:
    a build without contrib must degrade, not 500. Construction measured at ~0 ms, so it is
    built per call and no detector object is shared between requests.

    The cv2 ladder stays as the fallback for such a build, and gained two candidates that
    rescue 81.7% of that corpus on their own: a half-size copy (56.7% alone — the detector
    reads these codes better small than large) and a white-padded copy (38.3%), which also
    helps a real photo where the code runs close to the frame edge.

    Every attempt is guarded: cv2's detectors raise on degenerate inputs.
    """
    import cv2
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    try:
        wechat = cv2.wechat_qrcode.WeChatQRCode()
    except Exception:
        wechat = None                       # opencv built without contrib — use the ladder
    if wechat is not None:
        try:
            texts, _pts = wechat.detectAndDecode(img)
            for t in texts:
                if t:
                    return t
        except cv2.error:
            pass

    det = cv2.QRCodeDetector()
    padded = cv2.copyMakeBorder(gray, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=255)
    cands = [img, gray,
             cv2.resize(gray, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA),
             padded,
             cv2.resize(padded, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA),
             cv2.equalizeHist(gray),
             cv2.resize(gray, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC)]
    for c in cands:
        try:
            text, _pts, _qr = det.detectAndDecode(c)
        except cv2.error:
            continue
        if text:
            return text
    for c in cands:
        try:
            ok, texts, _pts, _qr = det.detectAndDecodeMulti(c)
        except cv2.error:
            continue
        if ok:
            for t in texts:
                if t:
                    return t
    return None


# "Not now" on the Save-your-ID card counts for a week.
ID_NUDGE_WEEK_S = 7 * 24 * 3600


def mount(app, ctx, pipe):
    st = ctx.st
    out_dir, submitter, stats = ctx.out_dir, ctx.submitter, ctx.stats
    roster, groups, identity = ctx.roster, ctx.groups, ctx.identity
    _elog = ctx.elog
    # One archive export or import at a time. The loop used to keep a second one out.
    _archive_gate = asyncio.Lock()

    @app.get("/roster")
    def roster_get(request: Request):
        """Known players on this board (most-recent first) for the multiplayer setup dropdowns.
        A guest row says whether its pass is still live (`locked` is computed, never stored).
        `still_sends`, at the board only: players who left the list while games of theirs wait."""
        left = [] if admins.is_hosted(request) else _left()
        return {**_players(), **({"still_sends": left} if left else {})}

    def _left() -> list[str]:
        return send_consent.left_but_sending(ctx, (r["name"] for r in roster.listed(10_000)))

    def _players() -> dict:
        """What every /roster call answers: the rows, and what the question about sending has to say."""
        return {"players": roster.shown(_with_locks(roster.listed(20))), **send_consent.terms(ctx)}

    def _answers(name) -> dict:
        """What this player answered: "sharing" (may their games be sent) and "global" (may their
        scores be on the Global board). `no_global` says it to a page that knows only the switch."""
        asked, shown = send_consent.state(ctx, name), send_consent.global_state(ctx, name)
        return {**({"sharing": asked} if asked else {}), **({"global": shown} if shown else {}),
                **({"no_global": True} if shown and shown != "yes" else {})}

    def _with_locks(rows):
        import time as _t
        guests = getattr(ctx, "guests", None)
        now = _t.time()
        out = []
        for r in rows:
            if r.get("guest"):
                # `guest` and `locked` only: /roster reaches the hosted page, and the pass's npub,
                # grant and end stay on the board. /identity/status has the end.
                live = guests is not None and guests.is_live(r.get("grant_id"), now)
                r = {k: v for k, v in r.items() if k not in ("npub", "grant_id", "exp")}
                r["locked"] = not live
            elif r.get("household"):
                # a member's row, the same way: the pass stays on the board. An ended household
                # pass is the one closed state, locked like an ended guest (below).
                live = guests is not None and guests.is_live(r.get("grant_id"), now)
                r = {k: v for k, v in r.items() if k not in ("npub", "grant_id", "household")}
                if live:
                    r["household"] = True
            if not r.get("guest") and ctx.player_state(r["name"], now) == "closed":
                # a name bound to a Player ID with no live proof here: it plays only with that ID
                r = {k: v for k, v in r.items() if k not in ("npub", "grant_id", "exp")}
                r.update(locked=True, closed=True)
            elif r.get("guest") and r.get("locked"):
                r["closed"] = True
            out.append({**r, **({} if r.get("closed") else _answers(r["name"]))})
        return out

    def _refuse_guest_name(player, allow_household=False):
        """A live guest's board name can not claim, import, restore or forget a key here — the
        guest's own way out is /guest/end. Nor can a household member's:
        their ID is the pass on their phone, removed from the household list — except
        the member's own 12 words, which `allow_household` lets through."""
        if ctx.player_is_guest(player):
            return JSONResponse(status_code=409, content={
                "detail": "this name is a guest on this board", "code": "guest_name"})
        if not allow_household and ctx.player_is_household(player):
            return JSONResponse(status_code=409, content={
                "detail": "this name lives here with a household pass", "code": "household_name"})
        return None

    @app.post("/roster")
    def roster_add(req: RosterPlayer):
        """Add a player to THIS board's quick-pick roster, right now.

        The UI's "add player" used to only set the LOCAL current-name (a name field + localStorage)
        and never told the server — so a new player did not appear in the roster until a game
        happened to record them at game-start. That read as "it says added, but the list is
        unchanged". Persisting here closes that gap. Returns the fresh list so the
        caller renders without a second round-trip. `remember` silently ignores <3-char / reserved
        "player" names (the UI validates too), so this is safe to call on any input. A name bound to
        a Player ID that has no live proof here is that ID's: no plain local
        player takes it."""
        if ctx.player_state(req.player) == "closed":
            old = ctx.old_name_of(req.player)
            return JSONResponse(status_code=409, content={
                "detail": ("That name belongs to %s's history — pick another name." % old) if old
                else "This name belongs to a Player ID on this board.", "code": "name_bound"})
        roster.remember(req.player)
        # every player gets a Player ID, quietly: a placeholder gets none
        board_ids.ensure(ctx, [req.player], "add")
        return _players()

    @app.post("/roster/remove")
    def roster_remove(req: RosterPlayer):
        """Drop a player from THIS board's quick-pick roster (local only; not central). Removing a
        guest also ends their pass: the host took them off the board."""
        guests = getattr(ctx, "guests", None)
        g = guests.by_display(req.player) if guests is not None else None
        if guests is not None and g is not None and g.live(time.time()):
            guests.end(g.grant_id, time.time())
            ctx.elog("guest_ended", why="removed")
        ctx.callouts.remove(req.player)          # their voice goes with them
        return {"removed": roster.remove(req.player)}

    @app.post("/roster/color")
    def roster_color(req: RosterColor):
        """Pick (or clear) a player's color — drives the LED player zone and the scoreboard
        accents. Local like the rest of the roster; never central."""
        if req.color is not None and not re.fullmatch(r"#[0-9a-fA-F]{6}", req.color):
            raise HTTPException(status_code=422, detail="color must be #rrggbb")
        if ctx.player_state(req.player) == "plain":
            board_ids.ensure(ctx, [req.player], "add")   # a new name here is a new player: its ID
        if not roster.set_color(req.player, req.color):
            raise HTTPException(status_code=422,
                                detail='names need 3+ letters ("player" is reserved)')
        return _players()

    @app.post("/roster/checkout")
    def roster_checkout(req: RosterCheckout):
        """Pick (or clear) a player's checkout style — D20 / D16 / Aggressive.
        Local like the rest of the roster; never central."""
        if req.checkout is not None and req.checkout.strip().lower() not in (
                "d20", "d16", "aggressive"):
            raise HTTPException(status_code=422,
                                detail="checkout must be d20, d16, or aggressive")
        if ctx.player_state(req.player) == "plain":
            board_ids.ensure(ctx, [req.player], "add")   # a new name here is a new player: its ID
        if not roster.set_checkout(req.player, req.checkout):
            raise HTTPException(status_code=422,
                                detail='names need 3+ letters ("player" is reserved)')
        return _players()

    @app.post("/roster/correction")
    def roster_correction(req: RosterCorrection):
        """A player's own correction style: tap or crosshair, and
        how a crosshair edit is confirmed. Personal, so open on every board; null clears it and
        the tablet's own value applies again. Local like the rest of the roster; never central."""
        if ctx.player_state(req.player) == "plain":
            board_ids.ensure(ctx, [req.player], "add")   # a new name here is a new player: its ID
        if not roster.set_correction(req.player, req.style, req.confirm):
            raise HTTPException(status_code=422, detail="style must be tap or crosshair, confirm timeout or "
                                'button; names need 3+ letters ("player" is reserved)')
        return _players()

    @app.post("/roster/global")
    def roster_global(req: RosterGlobal):
        """A player's answer: may their name and scores be on the Global board and the ranking? The
        player's own, so open on every board. Until a yes their runs still upload and keep their
        Board and Group places, tagged so central leaves them off Global. It applies to games
        played FROM NOW ON: scores already on Global stay there, and a run played without a yes
        does not appear later. Nothing is deleted."""
        if req.show and ctx.player_state(req.player) == "closed":
            return JSONResponse(status_code=409, content={
                "detail": "This name belongs to a Player ID on this board.", "code": "name_bound"})
        if ctx.player_state(req.player) == "plain":
            board_ids.ensure(ctx, [req.player], "add")   # a new name here is a new player: its ID
        if not send_consent.record_global(ctx, req.player, req.show):
            raise HTTPException(status_code=422,
                                detail='names need 3+ letters ("player" is reserved)')
        return _players()

    @app.post("/roster/stats")
    def roster_stats(req: RosterStats):
        """A player's switch for recording Stats. Off is stored on the local roster; later game
        setup resolves it when a game starts."""
        if ctx.player_state(req.player) == "plain":
            board_ids.ensure(ctx, [req.player], "add")   # a new name here is a new player: its ID
        if not roster.set_stats(req.player, req.enabled):
            raise HTTPException(status_code=422,
                                detail='names need 3+ letters ("player" is reserved)')
        return _players()

    @app.post("/roster/sharing")
    def roster_sharing(req: RosterSharing):
        """A player's answer: may this board send their games to the stats server? The player's own,
        so open on every board. Yes counts from their next game. No works at once: what waits is
        kept here, and the pass this board signed for them ends. What was sent before stays there."""
        state = ctx.player_state(req.player)
        if req.yes and state == "closed":
            return JSONResponse(status_code=409, content={
                "detail": "This name belongs to a Player ID on this board.", "code": "name_bound"})
        if state == "plain":
            board_ids.ensure(ctx, [req.player], "add")   # a new name here is a new player: its ID
        name = send_consent.normalize_player(req.player)
        gone = not req.yes and name not in {r["name"] for r in roster.listed(10_000)} and (
            state != "plain" or name in {send_consent.normalize_player(n) for n in _left()})
        if not send_consent.record(ctx, req.player, req.yes):
            raise HTTPException(status_code=422,
                                detail='names need 3+ letters ("player" is reserved)')
        if gone:
            roster.remove(req.player)                # the answer is kept, the name stays off the list
        return _players()

    @app.get("/settings/groups")
    def groups_get():
        """Groups this board has joined (hash + local nickname only; passphrase never stored)."""
        return {"groups": groups.list()}

    @app.post("/settings/groups")
    def groups_join(req: GroupJoin, request: Request):
        """Join a group by passphrase (hash is membership; passphrase never leaves the rig). A board
        setting: an admin's PIN on a PIN-protected board."""
        admins.require_admin(request, ctx, "groups", hosted_when_open=True)
        row = groups.add(req.passphrase, req.name)
        _elog("group_join", hash=row["hash"])
        return row

    @app.post("/settings/groups/remove")
    def groups_remove(req: GroupRemove, request: Request):
        """Leave a group on this board (local membership only)."""
        admins.require_admin(request, ctx, "groups")
        return {"removed": groups.remove(req.hash)}

    # --- groups travel with the player ---------------------------------------------------
    def _player_npub(player: str) -> "str | None":
        rec = ctx.identity_record(player) if identity is not None else None
        return rec["npub"] if rec else None

    @app.post("/roster/groups")
    def roster_group_join(req: PlayerGroupJoin):
        """A player joins a group on their Player ID screen ("My settings"): personal, so open on every
        board, no PIN. The membership belongs to the player's npub; their games
        count for the group from now on. The passphrase's fingerprint is the group (boards.group_hash,
        unchanged); the passphrase is never stored."""
        npub = _player_npub(req.player)
        if not npub:
            return JSONResponse(status_code=409, content={
                "code": "needs_id", "detail": "Groups need a Player ID."})
        if not req.passphrase.strip():
            raise HTTPException(status_code=422, detail="type the group's passphrase")
        h = boards.group_hash(req.passphrase)
        roster.join_group(req.player, npub, h, req.name)
        _elog("group_join", hash=h, who="player")
        return {"groups": roster.groups_of(req.player, npub)}

    @app.post("/roster/groups/remove")
    def roster_group_leave(req: PlayerGroupLeave):
        """A player leaves a group (their own membership only; the board's group stays)."""
        npub = _player_npub(req.player)
        if not npub:
            return JSONResponse(status_code=409, content={
                "code": "needs_id", "detail": "Groups need a Player ID."})
        roster.leave_group(req.player, npub, req.hash)
        _elog("group_leave", hash=req.hash, who="player")
        return {"groups": roster.groups_of(req.player, npub)}

    @app.get("/groups/passphrase")
    def group_passphrase():
        """Six words for a NEW group (the 12 words' list): stronger than anything typed in a hurry.
        `words` is null where that list is not installed; the player types one."""
        return {"words": boards.generate_passphrase()}

    @app.get("/identity/status")
    def identity_status(player: str = ""):
        """Does this rig hold a key for this player? (Drives the 🔑 vs 🔑✓ button.) With the player's own
        settings for the screen's "My settings" card."""
        out = _identity_status(player)
        if isinstance(out, dict):
            name = out.pop("_name", None)
            out["settings"] = roster.settings(name, out.get("npub"))
            said = {} if out.get("closed") else _answers(name)
            if said:
                if said.pop("no_global", False):
                    out["settings"]["no_global"] = True
                out.update(**said, **send_consent.terms(ctx))
            elif send_consent.still_sends(ctx, name or player):
                out.update(still_sends=True, **send_consent.terms(ctx))
            # false only when no stats server is set. A missing attribute is attached.
            out["central"] = bool(getattr(submitter, "configured", True))
        return out

    def _rescan_key(player: str) -> bool:
        """A phone Home pass whose board key was replaced."""
        guests = getattr(ctx, "guests", None)
        if guests is None or not hasattr(guests, "needs_rescan_key"):
            return False
        return bool(guests.needs_rescan_key(player))

    def _rescan_app(player: str) -> bool:
        """A live play-only Home pass signed before this key was first shown."""
        guests = getattr(ctx, "guests", None)
        if guests is None or not hasattr(guests, "needs_rescan_app"):
            return False
        return bool(guests.needs_rescan_app(player))

    def _identity_status(player: str):
        if identity is None:
            raise HTTPException(status_code=501, detail="player IDs unavailable on this rig "
                                "(crypto libraries not installed)")
        name = player or st.player
        ident = identity.load(out_dir, name)
        named = {"_name": name}
        state = ctx.player_state(name)
        scan = _rescan_key(name)
        if ident is None and state == "household":
            m = ctx.guests.member(name)
            out = {**named, "claimed": False, "household": True, "npub": m.parent_npub if m else None,
                   "grant_id": m.grant_id if m else None, "locked": False, "resident": True,
                   "rescan_key": scan}
            if _rescan_app(name):
                out["rescan_app"] = True
            return out
        if ident is None and ctx.player_is_guest(name):
            import time as _t
            g = ctx.guests.by_display(name) if getattr(ctx, "guests", None) is not None else None
            locked = not (g is not None and g.live(_t.time()))
            return {**named, "claimed": False, "npub": g.parent_npub if g else None, "guest": True,
                    "grant_id": g.grant_id if g else None,
                    "exp": g.exp if g else None, "locked": locked, "closed": locked,
                    "rescan_key": scan}
        if ident is None and state == "closed":
            # a name bound to a Player ID with no live proof here (a removed key, an ended or
            # set-aside household pass, an old name): it plays again with that ID's phone
            m = ctx.guests.member(name) if getattr(ctx, "guests", None) is not None else None
            return {**named, "claimed": False, "closed": True, "locked": True,
                    "npub": ctx.bound_npub(name) or (m.parent_npub if m else None),
                    "rescan_key": scan}
        nudges = roster.id_nudges(name)
        until = nudges["until"]
        b = getattr(ctx, "bindings", None)
        made = ident is not None and b is not None and b.made_here(ident.npub)
        # The board's clock decides: two tablets with different clocks agree.
        # made_here: a key the board made when the player was added (trainer.board_ids) — it lives
        # only on this board until backed_up (the player wrote the 12 words down).
        return {**named, "claimed": ident is not None, "npub": ident.npub if ident else None,
                "nudge_snoozed": until is not None and until > time.time(),
                "words_checked": nudges["words_checked"],
                "made_here": made, "backed_up": bool(made and b.backed_up(ident.npub)),
                # the board still keeps the 12 words (until "I wrote them down")
                "words_here": bool(made and identity.has_words(out_dir, name)),
                # lives here (approves, removes members): a key file — not one the board made
                "resident": ident is not None and not made}

    def _admin_or_resident(request, tapped, action: str, refusal: str = "only someone who lives here can free a name"):
        """Who approves an action that a resident's tap approves on an open board: an admin's token on
        a PIN-protected board (a tap approves nothing there); else the tapped resident where
        someone lives, None where nobody does, or the 403 refusal listing the residents (today)."""
        who = admins.require_admin(request, ctx, action)
        if who is not None:
            return {"npub": who["npub"], "name": admins.shown_name(ctx, who)}
        residents = ctx.residents()
        approver = next((r for r in residents if r["npub"] == tapped), None)
        if residents and approver is None:
            return JSONResponse(status_code=403, content={
                "detail": refusal, "code": "not_a_resident", "residents": _residents_view(residents)})
        return approver

    def _backup_refusal(code: str, detail: str):
        return JSONResponse(status_code=409, content={"detail": detail, "code": code})

    def _made_key(player: str):
        b = ctx.bindings
        ident = identity.load(out_dir, player) if ctx.player_state(player) == "key" else None
        return ident if (ident is not None and b is not None and b.made_here(ident.npub)) else None

    # ── Back up your ID (the words only on the screen that asked) ──
    # No device on the LAN can be told apart from the board's tablet by anything the board already
    # has (the tablet app's user agent is a claim anyone can make; the guest slot's host_key is per
    # slot). So the words are never in an answer that can be had again: the ask returns a one-time
    # display token (after a resident's tap where someone lives), the token is redeemed ONCE for the
    # words, and show hands that same response a secret (`screen`) that is not logged. "I wrote
    # them down" deletes the board's copy only when that secret comes back with the redeemed token.
    # On a PIN board it also needs an admin's approval, the same as the ask. A delay was not used:
    # the button and its tests delete as soon as this screen confirms. Honest limit: the tablet is
    # a LAN device, so the words cross the local network once, to whoever asked first.
    _displays: dict = {}
    _displays_lock = threading.Lock()

    def _sweep(now: float) -> None:
        for t in [t for t, d in _displays.items()
                  if (d["shown"] is None and d["exp"] < now) or (d["shown"] is not None and d["shown"] < now)]:
            del _displays[t]

    def _no_longer_kept(player: str, npub: str):
        who = (ctx.bindings.display_of(npub) if ctx.bindings is not None else None) or player.strip()
        return _backup_refusal("backed_up", "This board no longer keeps %s's 12 words. They are on the "
                                            "paper they were written on." % who)

    @app.post("/identity/backup")
    def identity_backup(req: IdentityBackup, request: Request):
        """"Back up your ID" for a key this board made: asks for a
        one-time display token, never the words. Where someone lives, one of them taps their name
        (`approver`, as for every resident action); where nobody lives, the player's own tap asks.
        LAN only like every /identity route; the hosted lane never carries it."""
        if identity is None:
            raise HTTPException(status_code=501, detail="player IDs unavailable on this rig "
                                "(crypto libraries not installed)")
        ident = _made_key(req.player)
        if ident is None:
            return _backup_refusal("no_words_here", "This board does not keep words for this player.")
        if ctx.bindings.backed_up(ident.npub) or not identity.has_words(out_dir, req.player):
            return _no_longer_kept(req.player, ident.npub)
        approver = _admin_or_resident(request, req.approver, "identity_backup",
                                      "only someone who lives here can show these words")
        if isinstance(approver, JSONResponse):
            return approver
        now = time.time()
        token = secrets.token_hex(32)
        with _displays_lock:
            _sweep(now)
            _displays[token] = {"player": req.player.strip(), "npub": ident.npub,
                                "exp": now + DISPLAY_TTL_S, "shown": None,
                                "protected": ctx.admins.protected()}
        _elog("identity_backup_asked", player=identity.normalize_player(req.player),
              by=identity.normalize_player(approver["name"]) if approver else None)
        return {"token": token, "expires_s": DISPLAY_TTL_S}

    @app.post("/identity/backup/show")
    def identity_backup_show(req: IdentityBackupShow, request: Request):
        """The 12 words, once, for a display token from /identity/backup: a replayed request, an
        expired or unknown token gets 410 and nothing. Logged that (and to which address) they were
        shown — never the words, never the token."""
        if identity is None:
            raise HTTPException(status_code=501, detail="player IDs unavailable on this rig "
                                "(crypto libraries not installed)")
        now = time.time()
        with _displays_lock:
            _sweep(now)
            tok = req.token or ""
            d = _displays.get(tok)
            if d is None or d["shown"] is not None:
                d = None
            elif ctx.admins.protected() and not d.get("protected"):
                # Token was minted while the board was open; enabling PIN protection invalidates it.
                _displays.pop(tok, None)
                d = None
            else:
                d["shown"] = now + SHOWN_TTL_S              # redeemed: only "I wrote them down" is left
                d["screen"] = secrets.token_urlsafe(24)     # returned once, below; never logged
        gone = JSONResponse(status_code=410, content={
            "detail": "This showing has run out. Tap Show my 12 words again.", "code": "display_gone"})
        if d is None:
            return gone
        ident = _made_key(d["player"])
        if ident is not None and ident.npub == d["npub"]:
            # the words leave the board now: from here on another person may hold this ID, so a
            # restore never continues it. Marked BEFORE they are read.
            ctx.bindings.mark_left(ident.npub, "words_shown")
        words = identity.load_words(out_dir, d["player"]) if ident is not None else None
        if ident is None or ident.npub != d["npub"] or words is None:
            return gone
        client = request.client.host if request.client is not None else None
        _elog("identity_backup_shown", player=identity.normalize_player(d["player"]), client=client)
        out = {"player": d["player"], "npub": ident.npub, "words": words,
               "screen": d.get("screen"), **_qr(words)}
        del words
        return out

    def _same_screen(presented, expected) -> bool:
        if not isinstance(presented, str) or not isinstance(expected, str):
            return False
        if not presented or len(presented) != len(expected):
            return False
        return secrets.compare_digest(presented, expected)

    @app.post("/identity/backup/done")
    def identity_backup_done(req: IdentityBackup, request: Request):
        """The player wrote the 12 words down. Deletes the board's copy only when the
        screen secret from show comes back with the redeemed token, and, on a PIN board, an admin
        has approved it — the same approval as the ask. The display token alone does not delete.
        The key file stays: the opt-in key backup still carries it, so the ID keeps working here."""
        if identity is None:
            raise HTTPException(status_code=501, detail="player IDs unavailable on this rig "
                                "(crypto libraries not installed)")
        # Before the words are touched. A missing PIN leaves the display record, so the same
        # screen can retry once an admin approves.
        admins.require_admin(request, ctx, "identity_backup")
        now = time.time()
        with _displays_lock:
            _sweep(now)
            d = _displays.get(req.token or "")
            ok = (d is not None and d["shown"] is not None
                  and identity.normalize_player(d["player"]) == identity.normalize_player(req.player)
                  and _same_screen(req.screen, d.get("screen")))
            if ok:
                del _displays[req.token]
        if not ok or d is None:
            return JSONResponse(status_code=403, content={
                "detail": "Only the screen that showed the 12 words can say they are written down.",
                "code": "not_this_screen"})
        ident = _made_key(req.player)
        if ident is None or ident.npub != d["npub"]:
            return _backup_refusal("no_words_here", "This board does not keep words for this player.")
        ctx.bindings.mark_backed_up(ident.npub)            # first: a crash between keeps the rule
        roster.set_words_checked(req.player)
        _elog("identity_backed_up", player=identity.normalize_player(req.player))
        if identity.drop_words(out_dir, req.player):
            _elog("identity_words_removed", player=identity.normalize_player(req.player), why="backed_up")
        return {"ok": True, "backed_up": True}

    @app.post("/identity/nudge")
    def identity_nudge(req: IdentityNudge):
        """A player's answer to a Player ID nudge, kept on this board's roster so every tablet
        knows it: "Not now" on the result card counts for a week; the paper check, once
        answered either way, is not asked again. LAN only, like every /identity route."""
        if req.answer == "not_now":
            ok = roster.set_id_nudge_until(req.player, time.time() + ID_NUDGE_WEEK_S)
        elif req.answer in ("words_yes", "words_help"):
            ok = roster.set_words_checked(req.player)
        else:
            raise HTTPException(status_code=422, detail="answer must be not_now, words_yes or words_help")
        if not ok:
            raise HTTPException(status_code=422, detail='names need 3+ letters ("player" is reserved)')
        return roster.id_nudges(req.player)

    @app.post("/identity/new")
    def identity_new(req: IdentityNew, request: Request):
        """Generate a player ID. The words appear ONLY in this response — never logged, never
        stored in plaintext anywhere but the 0600 key file."""
        if identity is None:
            raise HTTPException(status_code=501, detail="player IDs unavailable on this rig "
                                "(crypto libraries not installed)")
        player = req.player or st.player
        refused = _refuse_guest_name(player)
        if refused is not None:
            return refused
        if identity.load(out_dir, player) is not None and not req.replace:
            raise HTTPException(status_code=409, detail="this player already has a key on this "
                                "rig — pass replace=true to overwrite (the words still work)")
        if ctx.bound_npub(player) is not None:
            # this name already belongs to one Player ID on this board, including when that ID's key is here: a new ID is a new npub, and a name never moves to another ID
            return _refuse(player, "name_bound", "name-bound")
        # A new ID is a permanent one: on a board where someone lives, a resident's tap first;
        # on a PIN-protected board an admin's PIN. Nothing is made
        # until then — the words are generated on the approval.
        parked = _approval(request, player, None, "identity_claim")
        if parked is not None:
            return parked
        return _create(player)

    def _create(player: str) -> dict:
        old = identity.load(out_dir, player)
        words, ident = identity.generate()
        identity.save(out_dir, player, ident)
        _bind(player, ident.npub)
        _left_the_board(old, ident)
        norm = identity.normalize_player(player)
        send_consent.claim(ctx, player)
        _elog("identity_claim", player=norm, npub=ident.npub)   # npub is PUBLIC; words are not
        roster.remember(player, npub=ident.npub)
        admins.first_id(ctx, ident.npub, player.strip())        # no owner yet: this one
        return {"npub": ident.npub, "words": words, **_qr(words)}

    def _qr(words: str) -> dict:
        qr_png = qr_svg = None
        try:
            import segno
            q = segno.make(words)
            try:
                qr_png = q.png_data_uri(scale=6, border=2)   # pure-python PNG; long-press shareable
            except Exception:
                qr_svg = q.svg_inline(scale=4)               # old path if the PNG writer is missing
        except Exception:
            pass                                             # no segno -> UI shows words only
        return {"qr_png": qr_png, "qr_svg": qr_svg}

    # What the board says when it is shown something other than the 12 words.
    # Fixed literals: nothing here may echo what the player typed or photographed.
    _REFUSE = {
        "nsec_refused": (409, "That is your private key. Don't put it on a board that isn't yours"
                              " — use a guest pass."),
        "npub": (422, "That is your public address. It can't sign you in."),
        "ncryptsec": (422, "That is an encrypted backup. Use your signer app or your 12 words."),
        "bad_nsec": (422, "That private key is not valid. Check the code and try again."),
        "nsec_replace": (409, "This player already has a key on this board. Remove it first "
                              "(Player ID → Remove my ID) to put another key here."),
        "household_other_key": (409, "These words are not the ID this player lives here with."),
        "name_bound": (409, "This name belongs to another Player ID on this board."),
        "bad_name": (422, 'names need 3+ letters ("player" is reserved)'),
    }
    # The empty-board check and the save are ONE step: two keys sent at once must not both land.
    _key_lock = threading.Lock()
    _NOTICE = ("This gives this board permanent permission to play and upload as you. "
               "Only do this on your own board.")

    def _bad_name(player: str) -> bool:
        """A name the roster drops (under 3 letters, "player"): a key saved under it would have no row.
        Asked last, just before a key would go on or wait for a tap, so every other refusal keeps its
        own line. Players' "Type my 12 words" sends a name with no row yet."""
        from trainer.guest import valid_board_name
        return not valid_board_name(player)

    def _refuse(player: str, code: str, reason: str, **extra):
        _elog("identity_reject", player=identity.normalize_player(player), reason=reason)
        status, text = _REFUSE.get(code, (409, _NOTICE))
        return JSONResponse(status_code=status, content={"detail": text, "code": code, **extra})

    def _left_the_board(old, new) -> None:
        """A key replaced on this board: central must stop filing this board's uploads under it."""
        if old is not None and (new is None or old.npub != new.npub):
            unprove = getattr(submitter, "post_identity_unprove", None)
            if unprove is not None:
                unprove(old.npub)

    def _bind(player: str, npub: str) -> None:
        """This name is this npub's on this board from now on, and stays so after the key leaves
        (trainer.bindings). The callers resolved the name first; a clash here is a bug, logged."""
        from trainer.bindings import BindingError
        b = getattr(ctx, "bindings", None)
        if b is None:
            return
        try:
            b.bind(player, npub, "key")
        except BindingError as e:
            _elog("binding_conflict", name=identity.normalize_player(player), code=e.code)

    def _bound_target(player: str, npub: str):
        """Where a key with this npub goes on this board: under its bound name when the board knows
        it (any route: the same npub is the same person), never under a name
        bound to another npub. (target name, None) or (None, refusal)."""
        b = getattr(ctx, "bindings", None)
        bound = b.display_of(npub) if b is not None else None
        if bound is not None:
            player = bound
        elif ctx.bound_npub(player) not in (None, npub) and not (
                board_ids.provisional(ctx, player) and not (b is not None and b.is_retired(player, npub))):
            # (a board-made ID nobody backed up goes to the same person's own words: _save_and_claim)
            was = b.retired_name_of(npub) if b is not None else None
            if was is not None and identity.normalize_player(was) == identity.normalize_player(player):
                # this npub's old name here was freed and given to someone else: say so plainly
                _elog("identity_reject", player=identity.normalize_player(player), reason="name-given-away")
                return None, JSONResponse(status_code=409, content={
                    "detail": "Your old name %s on this board was given to someone else. Choose a new name." % was,
                    "code": "name_bound", "was_name": was})
            return None, _refuse(player, "name_bound", "name-bound")
        refused = _refuse_guest_name(player, allow_household=True) if ctx.player_state(player) == "guest" else None
        return (None, refused) if refused is not None else (player, None)

    def _save_and_claim(player: str, ident, ev: str) -> dict:
        old = identity.load(out_dir, player)
        if old is not None and old.npub != ident.npub and board_ids.provisional(ctx, player):
            # their own ID for a name the board made one for, never backed up: the board-made key is
            # set aside (never deleted), its binding retired, and the name is this ID's
            board_ids.give_to_own_id(ctx, player, "words")
            old = None
        identity.save(out_dir, player, ident)
        _bind(player, ident.npub)
        drop = getattr(submitter, "drop_unprove", None)   # the key is back: its queued unprove is stale
        if drop is not None:
            drop(ident.npub)
        _left_the_board(old, ident)
        norm = identity.normalize_player(player)
        send_consent.claim(ctx, player)
        _elog(ev, player=norm, npub=ident.npub)
        roster.remember(player, npub=ident.npub)
        admins.first_id(ctx, ident.npub, player.strip())        # no owner yet: this one
        # A member who put their own words on the board: the key file is their ID now, and the
        # household pass it replaces ends (the record stays).
        guests = getattr(ctx, "guests", None)
        if guests is not None:
            m = guests.member_active(player)
            if m is not None and m.parent_npub == ident.npub:
                guests.end(m.grant_id, time.time())
                _elog("guest_ended", why="key_file")
            # a pass of theirs from another board id (set aside here) needs no scan any more
            if guests.supersede(ident.npub, time.time()):
                _elog("guest_ended", why="key_file_aside")
        return {"npub": ident.npub, "player": player}

    # ── the resident's tap ───────────────────────────────────────────────────────────────────
    # On a board where someone lives (a key file or a live household pass — ctx.residents()), the
    # 12 words and a new ID wait for a resident to tap their name at the board. The import is parked
    # here, in memory only, for two minutes: the derived key, never the words (a new ID parks no key
    # at all — it is made on the tap). The import request can never name an approver; the tap is
    # POST /identity/approve, a board-screen route (denied on the hosted lane like all /identity).
    # Honest limit: a LAN client can call a board-screen route too — the same trust as the
    # Control API's Unlink at the board.
    _PARK_S = 120
    _PARK_MAX = 8                 # global ceiling: a full table refuses, it does not evict another device
    _PARK_PER_CLIENT = 2          # one address over its own cap evicts only its own oldest
    _parked: dict = {}
    _park_lock = threading.Lock()

    def _residents_view(residents):
        return [{"npub": r["npub"], "name": r["name"]} for r in residents]

    def _approval(request, player: str, ident, ev: str):
        """Who approves a new permanent ID here, or None to go on now. A PIN-protected board: an
        admin's token goes on; without one the request waits, listing the admins with a PIN.
        An open board: a resident's tap where someone lives, as before admins existed."""
        a = ctx.admins
        if a is not None and a.protected():
            try:
                admins.require_admin(request, ctx, "identity_new" if ident is None else "identity_import")
            except admins.AdminRefusal as e:
                if e.response.status_code != 409:
                    raise                                   # the hosted page: change it at the board
                body = json.loads(bytes(e.response.body))
                if body.get("code") != "admin_pin":
                    raise
                return _park(request, player, ident, ev, None)
            return None
        residents = ctx.residents()
        if residents:
            return _park(request, player, ident, ev, residents)
        return None

    def _park(request, player: str, ident, ev: str, residents):
        """Wait for the approval. `residents` None: a PIN-protected board, the admins approve."""
        now = time.time()
        pid = secrets.token_hex(16)
        host = request.client.host if request is not None and request.client is not None else ""
        with _park_lock:
            for k in [k for k, v in _parked.items() if now - v["ts"] > _PARK_S]:
                _parked.pop(k, None)
            mine = [k for k, v in _parked.items() if v.get("host") == host]
            while len(mine) >= _PARK_PER_CLIENT:
                oldest = min(mine, key=lambda k: _parked[k]["ts"])
                _parked.pop(oldest, None)
                mine.remove(oldest)
            if len(_parked) >= _PARK_MAX:
                return JSONResponse(status_code=429, content={
                    "detail": "Too many identity requests are waiting for approval.",
                    "code": "park_full"})
            _parked[pid] = {"player": player, "ident": ident, "ev": ev, "ts": now, "host": host}
        if residents is None:
            _elog("identity_parked", player=identity.normalize_player(player), reason="admin_pin")
            body = {"detail": admins.ASK_PIN, "code": "admin_pin", "pending_id": pid, "expires_s": _PARK_S,
                    "admins": admins.pin_admins(ctx), "player": player,
                    "action": "identity_new" if ident is None else "identity_import"}
        else:
            _elog("identity_parked", player=identity.normalize_player(player), reason="resident_approval")
            body = {"detail": "Someone who lives here approves this: tap your name on the board.",
                    "code": "resident_approval", "pending_id": pid, "expires_s": _PARK_S,
                    "residents": _residents_view(residents), "player": player}
        if ident is not None:
            body["npub"] = ident.npub
        return JSONResponse(status_code=409, content=body)

    @app.post("/identity/approve")
    def identity_approve(req: IdentityApprove, request: Request):
        """A resident tapped their name (an open board), or an admin typed their PIN (a PIN-protected
        board: the token, used once): the parked import or new ID goes on the board. The approval is
        checked BEFORE the parked request is taken, so a refused one keeps waiting."""
        if identity is None:
            raise HTTPException(status_code=501, detail="player IDs unavailable on this rig "
                                "(crypto libraries not installed)")
        now = time.time()
        once = None
        who = admins.require_admin(request, ctx, "identity_approve")
        if who is not None:
            approver = {"npub": who["npub"], "name": admins.shown_name(ctx, who)}
            once = admins.token_of(request)
        else:
            residents = ctx.residents()
            approver = next((r for r in residents if r["npub"] == req.approver), None)
            if approver is None:
                return JSONResponse(status_code=403, content={
                    "detail": "only someone who lives here can approve", "code": "not_a_resident"})
        with _park_lock:
            p = _parked.pop(req.pending_id, None)
        if p is None or now - p["ts"] > _PARK_S:
            return JSONResponse(status_code=404, content={
                "detail": "that request has expired — start again", "code": "unknown_pending"})
        _elog("identity_approved", player=identity.normalize_player(p["player"]),
              approver=identity.normalize_player(approver["name"]))
        with _key_lock:
            out = _create(p["player"]) if p["ident"] is None else _save_and_claim(p["player"], p["ident"], p["ev"])
        if once is not None and ctx.admins is not None:
            ctx.admins.lock(once)                           # a waiting request's token is used once
        return out

    def _import_secret(request, player: str, text: str, confirm: bool, ev: str = "identity_import"):
        """Words, a raw key, or something else — decided here, for typed and photographed input
        alike. Words keep today's path. A raw key (nsec) goes on a board only while it holds no
        player key yet, and only with the second confirmation. The words and the key never
        leave this frame; the log gets the reason or, on success, the npub. A key whose npub this
        board knows goes under its bound name, whatever name it was typed for. The answer names the player it went to."""
        if ctx.player_state(player) == "guest":
            refused = _refuse_guest_name(player, allow_household=True)
            if refused is not None:
                return refused
        kind, cleaned = identity.classify_secret(text)
        if kind == "npub":
            return _refuse(player, "npub", "npub")
        if kind == "ncryptsec":
            return _refuse(player, "ncryptsec", "ncryptsec")
        if kind == "nsec":
            try:
                ident = identity.from_nsec(cleaned)
            except ValueError:
                return _refuse(player, "bad_nsec", "bad-nsec")
            with _key_lock:
                held = identity.load(out_dir, player)
                if held is not None:
                    # The owner showing their own key again: nothing to do. Another key for a
                    # player who has one: they remove theirs first — not "a board that isn't yours".
                    # (A board-made ID nobody backed up is the exception: it goes to their own key.)
                    if held.npub == ident.npub:
                        return {"npub": ident.npub, "player": player}
                    if not board_ids.provisional(ctx, player):
                        return _refuse(player, "nsec_replace", "nsec-replace")
                target, refused = _bound_target(player, ident.npub)
                if refused is not None:
                    return refused
                player = target
                held = identity.load(out_dir, player)
                if held is not None and held.npub == ident.npub:
                    return {"npub": ident.npub, "player": player}
                # "has a permanent ID" means any resident: a key file OR a live household pass —
                # else the last key leaving re-opens the board to a raw key while members live here
                if ctx.residents():
                    return _refuse(player, "nsec_refused", "nsec")
                if _bad_name(player):
                    return _refuse(player, "bad_name", "bad-name")
                if not confirm:
                    return _refuse(player, "confirm_own_board", "confirm-needed",
                                   npub=ident.npub, notice=_NOTICE)
                admins.require_admin(request, ctx, "identity_import")   # a PIN-protected board
                return _save_and_claim(player, ident, "identity_import_nsec")
        try:
            ident = identity.from_mnemonic(cleaned if kind == "words" else text)
        except ValueError:
            _elog("identity_reject", player=identity.normalize_player(player), reason="bad-words")
            raise HTTPException(status_code=409, detail="invalid player ID words")
        with _key_lock:
            held = identity.load(out_dir, player)
            if held is not None and held.npub == ident.npub:
                return {"npub": ident.npub, "player": player}   # their own words again: nothing to do
            if ctx.player_is_household(player) and ctx.guests.member(player).parent_npub != ident.npub:
                return _refuse(player, "household_other_key", "household-other-key")
            target, refused = _bound_target(player, ident.npub)
            if refused is not None:
                return refused
            player = target
            held = identity.load(out_dir, player)
            if held is not None and held.npub == ident.npub:
                return {"npub": ident.npub, "player": player}
            if _bad_name(player):
                return _refuse(player, "bad_name", "bad-name")
            parked = _approval(request, player, ident, ev)
            if parked is not None:
                return parked
            return _save_and_claim(player, ident, ev)

    @app.post("/identity/import")
    def identity_import(req: IdentityImport, request: Request):
        """'I have a player ID' — same words, same npub, on this rig too."""
        if identity is None:
            raise HTTPException(status_code=501, detail="player IDs unavailable on this rig "
                                "(crypto libraries not installed)")
        return _import_secret(request, req.player, req.words, req.confirm_own_board)

    @app.post("/identity/scan")
    def identity_scan(req: IdentityScan, request: Request):
        """A photo of a words-QR -> the exact same path as typing the words. The image and the
        decoded text live only in this request's memory (no temp file, no log); the event log gets
        npub on success or a content-free 'no-qr' reason."""
        if identity is None:
            raise HTTPException(status_code=501, detail="player IDs unavailable on this rig "
                                "(crypto libraries not installed)")
        if len(req.image_b64) > 8_000_000:      # ~6MB binary; the UI downscales to <=~0.5MB first
            raise HTTPException(status_code=413, detail="photo too large")
        import base64
        import cv2
        import numpy as np
        from trainer.image_limits import refusal
        try:
            raw = base64.b64decode(req.image_b64, validate=False)
        except Exception:
            raw = b""
        why = refusal(raw) if raw else "unreadable"
        if why == "too_large":
            raise HTTPException(status_code=413, detail="photo too large")
        if why == "unreadable":
            raise HTTPException(status_code=422, detail="that was not a readable photo")
        try:
            img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        except Exception:
            img = None
        if img is None:
            raise HTTPException(status_code=422, detail="that was not a readable photo")
        text = _decode_qr(img)
        if not text:
            _elog("identity_scan", player=identity.normalize_player(req.player), reason="no-qr")
            raise HTTPException(status_code=422, detail="no QR code found in the photo — try again "
                                "or type the words")
        return _import_secret(request, req.player, text, req.confirm_own_board, ev="identity_scan")

    @app.post("/identity/scan-text")
    def identity_scan_text(req: IdentityScanText, request: Request):
        """A words-QR scanned LIVE by the tablet app: its decoded text,
        the photo route's path after its decode — same refusals, same decision-log entry, and the
        text, like the photo, lives only in this request's memory."""
        if identity is None:
            raise HTTPException(status_code=501, detail="player IDs unavailable on this rig "
                                "(crypto libraries not installed)")
        if len(req.text) > _SCAN_TEXT_MAX:
            raise HTTPException(status_code=413, detail="that code is too long to be a Player ID")
        text = req.text.strip()
        if not text:
            _elog("identity_scan", player=identity.normalize_player(req.player), reason="no-qr")
            raise HTTPException(status_code=422, detail="no QR code found — try again or type the words")
        return _import_secret(request, req.player, text, req.confirm_own_board, ev="identity_scan")

    @app.post("/identity/forget")
    def identity_forget(req: IdentityForget, request: Request):
        """Remove this player's SECRET key from THIS rig ("Remove my ID", and "Switch to a guest
        pass"). The words keep working everywhere; central's binding and local stats are untouched,
        and the board keeps the name bound to the npub (a removed key is a
        pause, not a break) — the name is closed until the same ID comes back by any route."""
        if identity is None:
            raise HTTPException(status_code=501, detail="player IDs unavailable on this rig "
                                "(crypto libraries not installed)")
        refused = _refuse_guest_name(req.player)
        if refused is not None:
            return refused
        admins.require_admin(request, ctx, "identity_forget")      # every removal, PIN-protected
        old = identity.load(out_dir, req.player)
        if old is not None:
            _bind(req.player, old.npub)          # before the key goes: the binding must outlive it
            if ctx.bindings is not None:
                # removed on purpose, not lost with a card: a restore never continues it (fail closed)
                ctx.bindings.mark_left(old.npub, "removed")
        if not identity.forget(out_dir, req.player):
            raise HTTPException(status_code=409, detail="no player ID on this rig for that name")
        if old is not None:
            from trainer import pass_end
            pass_end.end_if_key_gone(ctx, old.npub, time.time())
        _left_the_board(old, None)
        _elog("identity_forget", player=identity.normalize_player(req.player),
              switch=req.switch)
        if old is not None:
            admins.admin_left(ctx, old.npub)          # this ID left: drop its admin row
        return {"ok": True}

    @app.post("/identity/free")
    def identity_free(req: IdentityFree, request: Request):
        """"Free this name": a name in the closed state — bound to a Player ID,
        no key here, no live pass: a removed key, an ended guest, an ended or set-aside household
        pass — whose player lost their 12 words or their phone. The old binding is retired
        (kept in bindings.json, never deleted: the old ID's games stay its own and reachable), the
        name is free, and a new board-made ID is made for it at once. The old ID coming back later by
        any route is not given the name: it is asked for a new one, and told why. Someone who lives
        here approves (their tap, `approver`); a board where nobody lives frees it at the board, as a
        new ID goes on directly there (a plain restore onto a new card leaves nobody to tap)."""
        if identity is None:
            raise HTTPException(status_code=501, detail="player IDs unavailable on this rig "
                                "(crypto libraries not installed)")
        from trainer.bindings import BindingError
        b = ctx.bindings
        name = req.player.strip()
        # an old name is a history label, not a row: Free applies to the npub's one row (its
        # current name) and takes the old names with it.
        if b is None or ctx.player_state(name) != "closed" or b.npub_of(name) is None or b.is_alias(name):
            return JSONResponse(status_code=409, content={
                "detail": "Only a name whose Player ID is not on this board can be freed.", "code": "not_closed"})
        guests = getattr(ctx, "guests", None)
        approver = _admin_or_resident(request, req.approver, "identity_free")
        if isinstance(approver, JSONResponse):
            return approver
        try:
            olds = b.names_of(b.npub_of(name) or "")[1:]     # its old names, hidden history labels
            old = b.retire(name, "freed")
            # Its old names stay that ID's (reserved: nobody inherits their history), and the newest
            # becomes its current name (trainer.bindings.retire). That ID has no row on the board
            # now: a quick-pick row left under an old name is dropped (one npub, one row), so freeing a row never brings an old name back as a player. Its stats
            # rows and bindings stay as they are.
            for o in olds:
                roster.remove(o)
        except BindingError:
            return JSONResponse(status_code=409, content={
                "detail": "Only a name whose Player ID is not on this board can be freed.", "code": "not_closed"})
        # the old ID's pass records stay (never deleted) but no longer hold the name: a set-aside one
        # ends (nobody is asked to scan for it), and the roster row is a player's again
        if guests is not None and guests.supersede(old["npub"], time.time()):
            _elog("guest_ended", why="name_freed")
        from trainer import pass_end
        pass_end.end_for_npub(ctx, old["npub"], time.time())
        roster.clear_pass(name)
        _elog("identity_name_freed", player=identity.normalize_player(name), old_npub=old["npub"],
              by=identity.normalize_player(approver["name"]) if approver else None, old_names=olds)
        npub = board_ids.mint(ctx, name, "freed")
        if npub is None:
            # the name is free either way; it gets its ID when it is next added or played
            return {"player": name, "npub": None}
        return {"player": name, "npub": npub}

    def _rename_refusal(code: str, detail: str, status: int = 409):
        return JSONResponse(status_code=status, content={"detail": detail, "code": code})

    @app.post("/identity/rename")
    def identity_rename(req: IdentityRename, request: Request):
        """A player with an ID changes their board name: renaming is an alias,
        not a migration. Needs live proof here — a key on this board, or a live guest or household
        pass — and a name that is free (or one of this ID's own old names). The key file or the pass
        record and the roster row move to the new name; the old name stays bound to the npub as its
        alias (trainer.bindings), so nobody inherits its history and the board's readers file it under
        the new name; stats.db keeps every row as written. Not while that player is in a game: the
        game's uploads carry the name it was played under."""
        from trainer import admins as adm
        from trainer.bindings import BindingError
        from trainer.guest import name_problem, valid_board_name
        approver = adm.require_admin(request, ctx, "identity_rename")
        if identity is None:
            raise HTTPException(status_code=501, detail="player IDs unavailable on this rig "
                                "(crypto libraries not installed)")
        old, new = req.player.strip(), req.new_name.strip()
        state = ctx.player_state(old)
        if state not in ("key", "guest", "household"):
            return _rename_refusal("needs_id", "Only a player whose Player ID is on this board now can "
                                   "change their name.")
        if not valid_board_name(new) or name_problem(new) is not None:
            return _rename_refusal("bad_name", "A name needs 3 to 24 letters.", 422)
        g = st.game
        playing = [identity.normalize_player(p) for p in (getattr(g, "players", None) or [st.player])]
        if g is not None and not getattr(g, "is_over", False) and identity.normalize_player(old) in playing:
            return _rename_refusal("in_game", "Finish the game first, then change the name.")
        npub = ctx.player_npub(old)
        b = ctx.bindings
        if b is None or not npub:
            return _rename_refusal("needs_id", "This board cannot change that name.")
        n_old, n_new = identity.normalize_player(old), identity.normalize_player(new)
        if n_new != n_old:
            own = b.npub_of(new) == npub
            taken = (not own and (b.npub_of(new) is not None or ctx.player_state(new) != "plain"
                                  or roster.is_local(new) or _has_history(new)))
            if taken:
                return _rename_refusal("name_in_use", "That name is already on this board.")
        try:
            b.bind(old, npub, state, alias_ok=True)          # bound before it moves
            if state == "key":
                ident = identity.load(out_dir, old)
                words = identity.load_words(out_dir, old)        # a board-made key's words move too
                identity.save(out_dir, new, ident)
                if words is not None:
                    identity.save_words(out_dir, new, words)
                del words
                if identity.key_path(out_dir, new) != identity.key_path(out_dir, old):
                    identity.forget(out_dir, old)
            else:
                pass_ = ctx._live_guest(old) or ctx._live_member(old)
                if pass_ is None or ctx.guests.rename(pass_.grant_id, new) is None:
                    return _rename_refusal("needs_id", "This board cannot change that name.")
            b.rename(npub, new)
        except BindingError:
            return _rename_refusal("name_in_use", "That name is already on this board.")
        if not roster.rename(old, new):
            roster.remember(new, npub=npub if state == "key" else None)
        ctx.callouts.rename(old, new)
        if identity.normalize_player(st.player or "") == n_old:
            st.player = new
        _elog("identity_rename", player=n_new, was=n_old,
              by=identity.normalize_player(approver["name"]) if approver else None)
        return {"player": new, "npub": npub}

    def _has_history(name: str) -> bool:
        try:
            return identity.normalize_player(name) in {identity.normalize_player(x) for x in stats.player_names()}
        except Exception:
            return False

    @app.post("/identity/restore")
    def identity_restore(req: IdentityRestoreReq):
        """The SD-death promise: pull this player's record from central into stats.db."""
        if identity is None:
            raise HTTPException(status_code=501, detail="player IDs unavailable on this rig "
                                "(crypto libraries not installed)")
        refused = _refuse_guest_name(req.player)
        if refused is not None:
            return refused
        ident = identity.load(out_dir, req.player)
        if ident is None:
            raise HTTPException(status_code=409, detail="no player ID on this rig — import your "
                                "12 words first")
        if stats is None:   # no point downloading the record if there's nowhere to write it
            raise HTTPException(status_code=503, detail="local stats store unavailable")
        # Before the store, and never a 502: a detached board has no server to restore from.
        if getattr(submitter, "configured", True) is False:
            raise HTTPException(status_code=409, detail="This board has no stats server.")
        try:
            record = submitter.restore_identity(ident)
        except Exception as e:
            raise HTTPException(status_code=502, detail="central restore failed: %s" % e)
        # filed under THIS board's name for the player (central answers the bound name, which a
        # renamed player no longer uses here: their history would split in two)
        record = {**record, "player_id": identity.normalize_player(req.player)}
        counts = restore_into(stats, record)
        _elog("identity_restore", player=identity.normalize_player(req.player), **counts)
        return counts

    def _archive_bad() -> JSONResponse:
        return _archive_json(400, "invalid_archive")

    def _archive_too_large() -> JSONResponse:
        return _archive_json(413, "archive_too_large")

    def _archive_failed(exc: BaseException) -> JSONResponse:
        # Type name only. The message, the body, and the key material stay out of the log.
        _elog("error", where="archive", err=type(exc).__name__)
        return _archive_json(500, "archive_failed")

    def _require_archive():
        try:
            return _archive_modules()
        except ImportError as exc:
            # One decision-log line. The traceback stays out: a missing library is a 501.
            _elog("error", where="archive", err=type(exc).__name__)
            return None

    def _archive_mapped(exc: BaseException) -> "JSONResponse | None":
        from trainer import archive_envelope as env
        from trainer.stats import restore_events
        if not isinstance(exc, (env.ArchiveError, restore_events.ArchiveError)):
            return None
        code = exc.code
        if code == "invalid_key_or_corrupt_archive":
            return _archive_json(400, "invalid_key_or_corrupt_archive")
        if code == "archive_too_large":
            return _archive_too_large()
        return _archive_bad()

    def _archive_unavailable() -> "JSONResponse | None":
        import trainer.identity as ident_mod
        if ident_mod.AVAILABLE:
            return None
        return _archive_json(501, "player_ids_unavailable")

    def _archive_guard() -> "JSONResponse | None":
        if not ctx.idle_boundary():
            return _archive_json(409, "game_in_progress")
        from trainer.resume_probe import has_resumable_family
        if stats is not None and has_resumable_family(stats):
            return _archive_json(409, "resumable_game_pending")
        return None

    def _hdr(request: Request, name: str) -> "str | None":
        raw = request.headers.get(name)
        if type(raw) is not str:
            return None
        text = raw.strip()
        return text if text != "" else None

    def _pk_from_npub(npub: str, ident_mod) -> "str | None":
        try:
            raw = ident_mod.bech32_decode("npub", npub)
        except ValueError:
            return None
        if len(raw) != 32:
            return None
        return raw.hex()

    def _hex_pk(value: object) -> "str | None":
        if type(value) is not str or len(value) != 64:
            return None
        if any(ch not in "0123456789abcdef" for ch in value):
            return None
        return value

    def _sk_from_ident(ident, ident_mod, env):
        nsec = ident.nsec
        try:
            return env.archive_sk_from_nsec(ident_mod.bech32_decode("nsec", nsec))
        finally:
            del nsec

    def _finished_runs() -> "set[str]":
        """Every finished game this board holds; empty without storage."""
        if stats is None:
            return set()
        return {str(g["run_id"]) for g in stats.games(include_untracked=True) if g.get("status") == "finished"}

    def _after_archive_import(before: "set[str]") -> None:
        """`before`: the games that were finished on this board already. Their scores were filed when
        they were played, or left out for a reason."""
        import trainer.identity as ident_mod
        b = getattr(ctx, "bindings", None)
        if b is not None and stats is not None:
            try:
                from trainer.bindings import rebuild_from_board, recover_from_stats
                rebuild_from_board(
                    b, out_dir=out_dir, identity_mod=ident_mod,
                    guests=getattr(ctx, "guests", None), roster=roster,
                    stats=stats, elog=_elog)
                recover_from_stats(b, stats, _elog, force=True)
            except Exception as exc:
                _elog("error", where="bindings_rebuild", err=type(exc).__name__)
        if stats is None or ctx.local_lb is None:
            return
        from trainer.pipeline.score import x01_leg_averages
        from trainer.restored_scores import board_rows, leg_rows
        try:
            restored = [g for g in stats.games() if g["run_id"] not in before]
        except Exception as exc:
            _elog("error", where="highscores_rebuild", err=type(exc).__name__)
            return
        for game in restored:
            try:
                start = (game.get("summary") or {}).get("start")
                averages = (x01_leg_averages(stats, game["run_id"], start, int(game["metric"]))
                            if start and game.get("metric") is not None else None)
                rows = (leg_rows(game, stats.throws(game["run_id"])) if game["mode"] == "match501"
                        else board_rows(game, averages=averages))
                for row in rows:
                    ctx.local_lb.add(row, str(int(game.get("ended_ts") or game.get("started_ts") or 0)))
            except Exception as exc:         # a damaged game costs its own score, not everybody's
                _elog("error", where="highscores_rebuild", err=type(exc).__name__)

    @app.post("/identity/archive/export")
    async def identity_archive_export(request: Request):
        """Download this player's archive. The nsec never leaves the process."""
        missing = _archive_unavailable()
        if missing is not None:
            return missing
        blocked = _archive_guard()
        if blocked is not None:
            return blocked
        if stats is None:
            return _archive_bad()
        try:
            loaded = await request.json()
        except Exception:
            return _archive_bad()
        body = _as_dict(loaded)
        if body is None:
            return _archive_bad()
        player = body.get("player")
        if type(player) is not str:
            return _archive_bad()
        import trainer.identity as ident_mod
        archive = _require_archive()
        if archive is None:
            return _archive_json(501, "player_ids_unavailable")
        env, export_events, _restore_events = archive
        player = ident_mod.normalize_player(player)
        if player == "":
            return _archive_bad()
        phrase = body.get("passphrase")
        phrase_s = phrase if type(phrase) is str and phrase != "" else None
        if phrase_s is not None:
            tapped = body.get("approver")
            tapped = tapped if type(tapped) is str else None
            approver = _admin_or_resident(
                request, tapped, "backup_restore",
                "only someone who lives here can export this archive with a passphrase")
            if isinstance(approver, JSONResponse):
                return approver
        held = ident_mod.load(out_dir, player)
        if phrase_s is not None:
            holder = held.pubkey_xonly.hex() if held is not None else _hex_pk(body.get("holder_pk"))
            if holder is None:
                named = body.get("npub")
                holder = _pk_from_npub(named, ident_mod) if type(named) is str else None
            if holder is None:
                return _archive_bad()
            key: "bytes | str" = phrase_s
            mode = 2
        else:
            if held is None:
                return _archive_bad()
            holder = held.pubkey_xonly.hex()
            key = None
            mode = 1

        def _build():
            # Key derivation and the database read stay off the event loop.
            export_key = key if key is not None else _sk_from_ident(held, ident_mod, env)
            import os
            import tempfile
            fd, path = tempfile.mkstemp(prefix=".ocd-archive-", dir=out_dir)
            os.close(fd)
            try:
                try:
                    report = export_events.export_archive(
                        stats, path, holder, export_key, kdf_mode=mode)
                except env.ArchiveError as exc:
                    mapped = _archive_mapped(exc)
                    return mapped if mapped is not None else _archive_bad()
                except Exception as exc:
                    return _archive_failed(exc)
                with open(path, "rb") as fh:
                    blob = fh.read()
                return blob, report
            finally:
                del export_key
                try:
                    os.unlink(path)
                except OSError:
                    pass
                partial = path + ".partial"
                try:
                    os.unlink(partial)
                except OSError:
                    pass

        async with _archive_gate:
            blocked = _archive_guard()
            if blocked is not None:
                return blocked
            built = await asyncio.to_thread(_build)
        if isinstance(built, JSONResponse):
            return built
        blob, report = built
        safe = re.sub(r"[^a-z0-9_-]", "", player) or "player"
        return Response(
            content=blob,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": 'attachment; filename="%s.ocd-archive"' % safe,
                "X-OCD-Archive-Events": str(report.events),
                "X-OCD-Archive-Legacy": str(report.legacy),
                "X-OCD-Archive-Legacy-Unowned": str(report.legacy_unowned),
            })

    @app.post("/identity/archive/import")
    async def identity_archive_import(request: Request):
        """Restore one archive. Words and ocdak are derived in memory and not written."""
        missing = _archive_unavailable()
        if missing is not None:
            return missing
        blocked = _archive_guard()
        if blocked is not None:
            return blocked
        if stats is None:
            return _archive_bad()
        player_h = _hdr(request, "x-ocd-player")
        words = _hdr(request, "x-ocd-words")
        ocdak = _hdr(request, "x-ocd-archive-key")
        npub = _hdr(request, "x-ocd-npub")
        phrase = _hdr(request, "x-ocd-passphrase")
        if player_h is None:
            return _archive_bad()
        import trainer.identity as ident_mod
        archive = _require_archive()
        if archive is None:
            return _archive_json(501, "player_ids_unavailable")
        env, _export_events, restore_events = archive
        player = ident_mod.normalize_player(player_h)
        if player == "":
            return _archive_bad()
        chosen = [item for item in (words, ocdak, phrase) if item is not None]
        if len(chosen) > 1:
            return _archive_bad()
        if words is not None:
            admins.require_admin(request, ctx, "identity_import")
        else:
            admins.require_admin(request, ctx, "backup_restore")
        body = await _archive_body(request, _ARCHIVE_CAP)
        if body is None:
            return _archive_too_large()

        def _derive():
            # Mnemonic and archive-key derivation stay off the event loop.
            holder: str | None = None
            key: "bytes | str | None" = None
            try:
                if words is not None:
                    try:
                        ident = ident_mod.from_mnemonic(words)
                    except ValueError:
                        return _archive_bad()
                    holder = ident.pubkey_xonly.hex()
                    key = _sk_from_ident(ident, ident_mod, env)
                    del ident
                elif ocdak is not None:
                    if npub is None:
                        return _archive_bad()
                    holder = _pk_from_npub(npub, ident_mod)
                    if holder is None:
                        return _archive_bad()
                    key = env.decode_ocdak(ocdak)
                elif phrase is not None:
                    if npub is not None:
                        holder = _pk_from_npub(npub, ident_mod)
                    if holder is None:
                        held = ident_mod.load(out_dir, player)
                        holder = None if held is None else held.pubkey_xonly.hex()
                    if holder is None:
                        return _archive_bad()
                    key = phrase
                else:
                    held = ident_mod.load(out_dir, player)
                    if held is None:
                        return _archive_bad()
                    holder = held.pubkey_xonly.hex()
                    key = _sk_from_ident(held, ident_mod, env)
                    del held
            except env.ArchiveError as exc:
                mapped = _archive_mapped(exc)
                return mapped if mapped is not None else _archive_bad()
            if holder is None or key is None:
                return _archive_bad()
            return holder, key

        def _open(key):
            # Tag check and decrypt stay off the event loop. Restore reads the opened archive.
            return env.open_archive(body, key)

        async with _archive_gate:
            derived = await asyncio.to_thread(_derive)
            if isinstance(derived, JSONResponse):
                return derived
            holder, key = derived
            try:
                # Never attach a different identity's archive to a local player name that is already
                # bound to another Player ID on this board (binding, held key, or live guest pass).
                bound_npub = ctx.bindings.npub_of(player)
                if bound_npub is not None:
                    bound_pk = _pk_from_npub(bound_npub, ident_mod)
                    if bound_pk is not None and bound_pk != holder:
                        return _archive_json(409, "name_bound")
                held_existing = ident_mod.load(out_dir, player)
                if held_existing is not None:
                    existing_pk = held_existing.pubkey_xonly.hex()
                    del held_existing
                    if existing_pk != holder:
                        return _archive_json(409, "name_bound")
                guests = ctx.guests
                if guests is not None:
                    live_guest = guests.by_display(player)
                    if live_guest is not None and live_guest.live(time.time()):
                        guest_pk = _pk_from_npub(live_guest.parent_npub, ident_mod)
                        if guest_pk is not None and guest_pk != holder:
                            return _archive_json(409, "name_bound")
                try:
                    opened = await asyncio.to_thread(_open, key)
                except (env.ArchiveError, restore_events.ArchiveError) as exc:
                    mapped = _archive_mapped(exc)
                    return mapped if mapped is not None else _archive_bad()
                except Exception as exc:
                    return _archive_failed(exc)
                # start_game drops scoring_lock before it sets the game, so that lock
                # cannot keep a start out of the merge. The merge stays on this loop.
                blocked = _archive_guard()
                if blocked is not None:
                    return blocked
                try:
                    before = _finished_runs()
                    report = restore_events.restore_archive(
                        stats, opened, target_pk=holder, local_player_name=player)
                except (env.ArchiveError, restore_events.ArchiveError) as exc:
                    mapped = _archive_mapped(exc)
                    return mapped if mapped is not None else _archive_bad()
                except Exception as exc:
                    return _archive_failed(exc)
            finally:
                del key
            from dataclasses import asdict
            _after_archive_import(before)
            return JSONResponse(status_code=200, content=asdict(report))

    @app.post("/identity/archive/key")
    async def identity_archive_key(request: Request):
        """The archive key for a player whose key this board holds.

        Same approval as Show my 12 words. The hosted page is refused even on an open
        board. The string is archive_envelope's existing derivation. It is not logged.
        """
        import json
        import trainer.identity as ident_mod
        if not ident_mod.AVAILABLE:
            return _key_refuse(501, "player_ids_unavailable")
        if admins.is_hosted(request):
            hosted_body = json.loads(bytes(admins.at_board().body))
            return _key_refuse(403, "at_board", hosted_body)
        try:
            loaded = await request.json()
        except Exception:
            return _key_refuse(400, "invalid_archive")
        body = _as_dict(loaded)
        player = body.get("player") if body is not None else None
        if type(player) is not str or ident_mod.normalize_player(player) == "":
            return _key_refuse(400, "invalid_archive")
        player = ident_mod.normalize_player(player)
        archive = _require_archive()
        if archive is None:
            return _key_refuse(501, "player_ids_unavailable")
        env = archive[0]
        held = ident_mod.load(out_dir, player)
        if held is None:
            missing = "This board does not keep an archive key for this player."
            refused = {"code": "no_key_here", "detail": missing}
            return _key_refuse(409, "no_key_here", refused)
        tapped = body.get("approver") if body is not None else None
        tapped = tapped if type(tapped) is str else None
        try:
            try:
                approver = _admin_or_resident(
                    request, tapped, "identity_archive_key",
                    "only someone who lives here can show this archive key")
            except admins.AdminRefusal as exc:
                pin_body = json.loads(bytes(exc.response.body))
                code = pin_body.get("code") or "admin_pin"
                return _key_refuse(exc.response.status_code, code, pin_body)
            if isinstance(approver, JSONResponse):
                resident_body = json.loads(bytes(approver.body))
                return _key_refuse(403, "not_a_resident", resident_body)
            raw = _sk_from_ident(held, ident_mod, env)
            try:
                shown = env.encode_ocdak(raw)
            finally:
                del raw
            qr = _qr(shown)
        except Exception as exc:
            _elog("error", where="archive", err=type(exc).__name__)
            return _key_refuse(500, "archive_failed")
        finally:
            del held
        return JSONResponse(status_code=200, content={"key": shown, **qr}, headers=_NO_STORE)
