"""Finish a report on a PC: the board's recent reports, their pictures, and
the words added later. LAN only: /feedback is a denied prefix in the hosted bridge's allowlist, so
none of these routes is reachable from outside the board's Wi-Fi.

Every POST here requires a JSON body (415 otherwise), like ocd-dartswitch's mode switch: a web page the
tablet visits can make a cross-site text/plain or form POST to the board, but not a JSON one."""
import re
import secrets

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, Response

from trainer.board_mic import BoardMic, MicBusy
from trainer.feedback_history import FeedbackHistory, public

_REF = re.compile(r"^[23456789abcdefghjkmnpqrstuvwxyz]{6}$")


def require_json(request: Request) -> None:
    ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if ctype != "application/json":
        raise HTTPException(status_code=415, detail="send JSON (Content-Type: application/json)")


def _ref(ref: str) -> str:
    if not _REF.fullmatch(ref):
        raise HTTPException(status_code=404, detail="no such report")
    return ref


def _mic_token(presented, expected) -> bool:
    """True when the presented clip token is the one start handed out. Length first: compare_digest
    can raise when the two strings differ in length."""
    if not isinstance(presented, str) or not isinstance(expected, str):
        return False
    if not presented or len(presented) != len(expected):
        return False
    return secrets.compare_digest(presented, expected)


def mount(app, ctx, history: FeedbackHistory, mic: BoardMic):
    submitter = ctx.submitter
    # The clip token lives with this app. start() returns it once; the matching GET consumes it.
    clip_gate = {"token": None}

    def _admin(request: Request, action: str) -> None:
        from trainer import admins as adm
        adm.require_admin(request, ctx, action)

    # --- the board's own microphone (a voice note from a tablet on plain http://) -------------
    # start() opens the device. On a PIN board only an admin can start, stop, discard or fetch
    # the clip. On an open board any JSON client on the board's network can. While it is open the
    # board screen shows Recording. The clip is given once, to the session whose token start
    # returned. GET /feedback/mic opens nothing, and stays open so that screen can see it.
    # Every POST needs JSON first: a page the tablet visits must not be able to form-post this,
    # and that 415 stays ahead of the admin gate.
    @app.get("/feedback/connected")
    def feedback_connected():
        """Can a report leave this board at all? The screen asks before it shows the form, so nobody
        types a report that has nowhere to go. No PIN: it says no more than the refusal at Send."""
        return {"connected": bool(getattr(submitter, "configured", False))}

    @app.get("/feedback/mic")
    def feedback_mic():
        """Whether this board has a microphone it can use, and what it is doing. Opens nothing."""
        return mic.status()

    async def _json_post(request: Request) -> None:
        require_json(request)
        try:
            await request.json()
        except ValueError:
            raise HTTPException(status_code=400, detail="bad JSON")

    @app.post("/feedback/mic/start")
    async def feedback_mic_start(request: Request):
        await _json_post(request)
        _admin(request, "feedback_mic")
        try:
            mic.start()
        except MicBusy as e:
            raise HTTPException(status_code=409, detail=str(e))
        tok = secrets.token_urlsafe(24)
        clip_gate["token"] = tok
        ctx.elog("feedback_mic", action="start")
        return {**mic.status(), "clip_token": tok}

    @app.post("/feedback/mic/stop")
    async def feedback_mic_stop(request: Request):
        await _json_post(request)
        _admin(request, "feedback_mic")
        got = mic.stop()
        ctx.elog("feedback_mic", action="stop", seconds=got["seconds"])
        return {**mic.status(), **got}

    @app.post("/feedback/mic/discard")
    async def feedback_mic_discard(request: Request):
        await _json_post(request)
        _admin(request, "feedback_mic")
        mic.discard()
        return mic.status()

    @app.get("/feedback/mic/clip.wav")
    def feedback_mic_clip(request: Request):
        """The finished clip, once, for the session that started it. The admin gate runs first,
        so a PIN prompt does not burn the clip token."""
        _admin(request, "feedback_mic")
        presented = request.headers.get("x-ocd-mic") or ""
        if not _mic_token(presented, clip_gate["token"]):
            raise HTTPException(status_code=404, detail="no voice note")
        clip_gate["token"] = None
        data = mic.clip()
        if data is None:
            raise HTTPException(status_code=404, detail="no voice note")
        return Response(content=data, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @app.get("/feedback/recent")
    def feedback_recent(request: Request):
        """This board's last reports, newest first, for the PC view (#feedback)."""
        _admin(request, "feedback_recent")
        return {"reports": [public(e) for e in history.recent()],
                "connected": bool(getattr(submitter, "configured", False))}

    @app.get("/feedback/{ref}/shot.png")
    def feedback_shot(ref: str, request: Request):
        _admin(request, "feedback_recent")
        p = history.shot_path(_ref(ref))
        if history.get(ref) is None or not p.exists():
            raise HTTPException(status_code=404, detail="no picture for this report")
        return FileResponse(str(p), media_type="image/png")

    @app.post("/feedback/{ref}/note")
    async def feedback_note(ref: str, request: Request):
        """Set the words on report `ref`. Still queued: they go out with it. Already on
        central: a note job sends them with this board's own key."""
        require_json(request)
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(status_code=400, detail="bad JSON")
        _admin(request, "feedback_recent")
        note = body.get("note") if isinstance(body, dict) else None
        if not isinstance(note, str):
            raise HTTPException(status_code=400, detail="note must be text")
        entry = history.set_note(_ref(ref), note.strip())
        if entry is None:
            raise HTTPException(status_code=404, detail="no such report")
        if entry.get("central_id") is not None and entry["note"] != entry.get("sent_note"):
            submitter.post_feedback_note(ref)
        ctx.elog("feedback_note", ref=ref, chars=len(entry["note"]))
        return public(entry)
