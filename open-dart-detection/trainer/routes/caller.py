"""Caller settings, pack clips, and the local Pi player's status.

Mounted by trainer.server.create_app. The Pi report lives on this app only —
it is not written into caller.json, and another app does not see it.
"""
import pwd
import subprocess

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, Response

from trainer.caller import voices
from trainer.caller.phrases import stems

# Tests replace this. A shell string would let a user name break the argv.
_run = subprocess.run

_LOOPBACK = ("127.0.0.1", "::1")
_PI_KEYS = ("running", "sink", "error")


def voice_installed() -> bool:
    """Any voice at all: the caller speaks with the chosen one, or with the one that is there."""
    return bool(voices.installed())


def _enable_speaker_user(user: str) -> None:
    """Refuse, or enable, before the patch is saved.

    "" clears the field and does not sudo. A refusal returns before update, so
    the rest of the patch is not written either.
    """
    if user == "":
        return
    try:
        pw = pwd.getpwnam(user)
    except KeyError:
        raise HTTPException(status_code=422, detail="No such user") from None
    if user == "root" or user == "opendarts" or pw.pw_uid == 0 or pw.pw_uid < 1000 or pw.pw_uid > 59999:
        raise HTTPException(status_code=422, detail="That user cannot run the speaker")
    proc = _run(
        ["sudo", "-n", "/usr/lib/ocd-core/caller-user", "enable", user],
        check=False,
        capture_output=True,
        timeout=10,
    )
    if proc.returncode != 0:
        raise HTTPException(status_code=422, detail="Could not enable the speaker")


def _pi_report(body) -> dict:
    if not isinstance(body, dict) or set(body) != set(_PI_KEYS):
        raise HTTPException(status_code=422, detail="pi-status must be running, sink and error")
    running, sink, error = body["running"], body["sink"], body["error"]
    if not isinstance(running, bool):
        raise HTTPException(status_code=422, detail="running must be a bool")
    if sink is not None and not isinstance(sink, str):
        raise HTTPException(status_code=422, detail="sink must be a str or null")
    if error is not None and not isinstance(error, str):
        raise HTTPException(status_code=422, detail="error must be a str or null")
    return {"running": running, "sink": sink, "error": error}


def mount(app, ctx, pipe):
    # Per app. A module global would leak one board's speaker into the next test app.
    pi_status = {"body": None}

    def _view() -> dict:
        out = ctx.caller.settings.get()
        out["voice_installed"] = voice_installed()
        # The choice a player gets: installed voices only, and the one that speaks now.
        # a synthetic voice says so by name, "… (AI)", and with its pack's line (EU AI Act)
        out["voices"] = [{"key": k, "label": voices.label(k), "ai_label": voices.ai_label(k)}
                         for k in voices.installed()]
        out["voice"] = voices.effective(out.get("voice")) or out.get("voice")
        out["pi"] = pi_status["body"]
        return out

    @app.get("/caller/settings")
    def caller_settings():
        return _view()

    @app.post("/caller/settings")
    def caller_settings_update(patch: dict, request: Request):
        # No pi_user key: do not look the user up and do not sudo. The key itself, even "",
        # is the speaker user: on a PIN board an admin approves it before anything is saved.
        if "pi_user" in patch:
            from trainer import admins as adm
            adm.require_admin(request, ctx, "caller_pi_user")
            if isinstance(patch["pi_user"], str):
                _enable_speaker_user(patch["pi_user"])
        try:
            if "voice" in patch and isinstance(patch["voice"], str) \
                    and voices.valid_key(patch["voice"]) and not voices.is_installed(patch["voice"]):
                raise ValueError("that voice is not installed on this board")
            return ctx.caller.settings.update(patch)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e

    def _voice_of(v: str) -> str | None:
        # `v` is the voice the call named; without it, the voice that speaks now. A key, never a path.
        if v and not voices.valid_key(v):
            raise HTTPException(status_code=404, detail="unknown voice")
        return v or voices.effective(ctx.caller.settings.get().get("voice"))

    def _serve(voice: str | None, stem: str, players: bool, wav_only: bool = False):
        path = voices.clip_file(voice, stem, players=players)
        if path is None or (wav_only and not path.endswith(".wav")):
            raise HTTPException(status_code=404, detail="clip not installed")
        return FileResponse(path, media_type=voices.MEDIA[path.rsplit(".", 1)[1]])

    @app.get("/caller/clips/players/{stem}")
    def caller_player_clip(stem: str, v: str = ""):
        """A player's name from a v2 pack's players/ folder (Soundpack v2): `stem` is a plain
        name — the folder is fixed here, so it cannot reach out of it."""
        if not voices.STEM_RE.fullmatch(stem):
            raise HTTPException(status_code=404, detail="unknown clip")
        return _serve(_voice_of(v), stem, players=True)

    @app.get("/caller/clips/{name}")
    def caller_clip(name: str, v: str = ""):
        """One clip, in whatever audio the voice ships (`pack.json` ext first; .mp3/.ogg/.wav),
        with its real Content-Type. `<stem>.wav` still answers (older tabs, tests), WAV only."""
        wav = name.endswith(".wav")
        stem = name[:-4] if wav else name
        voice = _voice_of(v)
        if not voices.STEM_RE.fullmatch(stem) or stem not in stems(voice):
            raise HTTPException(status_code=404, detail="unknown clip")
        return _serve(voice, stem, players=False, wav_only=wav)

    @app.post("/caller/pi-status")
    async def caller_pi_status(request: Request):
        # The player on this Pi posts here. The LAN must not be able to.
        host = request.client.host if request.client is not None else None
        if host not in _LOOPBACK:
            raise HTTPException(status_code=403, detail="pi-status is local only")
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=422, detail="pi-status must be json") from None
        pi_status["body"] = _pi_report(body)
        return Response(status_code=204)
