"""The photo of each 180 (180s photos).

GET /leaderboard/180s/visits                    a player's 180s in the list's scope, newest first (from central)
GET /leaderboard/180s/photo/{capture}/{camera}  the picture after a 180's third dart (from central, kept here)

Central holds the pictures (the board deletes its own once central has them) and hands a board only the
last dart of a 180. The tablet asks the board, never central: the board holds the token."""
import os
import re

from fastapi import HTTPException, Response

from trainer import send_consent

NAME = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
CAMERA = re.compile(r"^cam[0-9]$")
CACHE_MAX = 200                      # photos kept on the board; a 180's photo never changes


def scope_tag(scope: str, group: str | None, groups, rig_id: str) -> str | None:
    """The tag central reads a 180s scope by — the leaderboard's own rule: this board, the chosen (or
    first) group, or none for Global. A Group scope with no group joined is a 400, as on /leaderboard."""
    if scope == "board":
        return "board:%s" % rig_id
    if scope == "group":
        rows = groups.list()
        h = group or (rows[0]["hash"] if rows else "")
        if not h:
            raise HTTPException(status_code=400, detail="no group joined on this board")
        return "group:%s" % h
    return None


def mount(app, ctx, pipe):
    submitter = ctx.submitter
    cache_dir = os.path.join(ctx.out_dir, "big_photos")

    @app.get("/leaderboard/180s/visits")
    def big_visits(scope: str = "board", player: str = "", player_key: str = "", group: str | None = None,
                   since: float = 0.0, limit: int = 50):
        if not submitter.configured:
            return {"visits": [], "offline": True}
        # This board's list is counted here, so any row on it can be a player the server knows nothing
        # about: one who said no, was taken off the players list, or has a name too short to be asked.
        if (scope == "board" or send_consent.lives_here(ctx, player)) and not send_consent.may_send(ctx, player):
            return {"visits": []}                  # the server knows nothing about this player, and is not told
        tag = scope_tag(scope, group, ctx.groups, ctx.rig_id)
        try:
            visits = submitter.get_big_visits(scope=scope, tag=tag, since=float(since) or None,
                                              player=player or None, player_key=player_key or None,
                                              limit=max(1, min(int(limit), 200)))
        except Exception as e:  # noqa: BLE001 — a photo list never breaks the board
            ctx.elog("error", where="big_visits", err=str(e)[:200])
            visits = None
        if visits is None:
            return {"visits": [], "offline": True}
        return {"visits": visits}

    @app.get("/leaderboard/180s/photo/{capture_id}/{camera}")
    def big_photo(capture_id: str, camera: str):
        if not NAME.fullmatch(capture_id) or not CAMERA.fullmatch(camera):
            raise HTTPException(status_code=404, detail="no such photo")
        path = os.path.join(cache_dir, "%s.%s.jpg" % (capture_id, camera))
        try:
            with open(path, "rb") as f:
                return Response(f.read(), media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})
        except OSError:
            pass
        try:
            data = submitter.get_big_photo(capture_id, camera)
        except Exception as e:  # noqa: BLE001
            ctx.elog("error", where="big_photo", err=str(e)[:200])
            data = None
        if not data:
            client = getattr(submitter, "client", None)
            reason = getattr(client, "last_big_photo_reason", None) or getattr(submitter, "last_big_photo_reason", None)
            if reason:
                ctx.elog("big_photo_refused", reason=str(reason)[:40])
            raise HTTPException(status_code=404, detail="no photo for this 180")
        _keep(path, data)
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})

    def _keep(path: str, data: bytes) -> None:
        """Keep it, dropping the oldest past CACHE_MAX. A full disk only costs the next fetch."""
        try:
            os.makedirs(cache_dir, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
            kept = sorted((os.path.getmtime(os.path.join(cache_dir, n)), n)
                          for n in os.listdir(cache_dir) if n.endswith(".jpg"))
            for _ts, n in kept[:max(0, len(kept) - CACHE_MAX)]:
                os.remove(os.path.join(cache_dir, n))
        except OSError:
            pass
