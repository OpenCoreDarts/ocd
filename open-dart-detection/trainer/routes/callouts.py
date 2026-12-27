"""The players' own callouts: record, listen, delete. For the board's own page only.

The recording is made on the tablet, in the small window trainer.recorder serves, and waits there
until the board's page takes it, trims it and saves it here. Nothing of it leaves the board.
"""
import base64
import binascii

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from trainer import admins as adm
from trainer.schemas import Callout, RosterPlayer


def mount(app, ctx, pipe):
    store, recorder = ctx.callouts, ctx.recorder

    def _listed() -> dict:
        return {"callouts": store.listed(), "waiting": recorder.waiting()}

    @app.get("/caller/callouts")
    def callouts(request: Request):
        return adm.at_board() if adm.is_hosted(request) else _listed()

    @app.post("/caller/callouts")
    def callout_save(req: Callout, request: Request):
        if adm.is_hosted(request):
            return adm.at_board()
        if not ctx.roster.on_roster(req.player):
            raise HTTPException(status_code=404, detail="That player is not on this board.")
        try:
            store.save(ctx.roster.display(req.player), base64.b64decode(req.wav, validate=True))
        except (ValueError, binascii.Error) as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        return _listed()

    @app.post("/caller/callouts/remove")
    def callout_remove(req: RosterPlayer, request: Request):
        if adm.is_hosted(request):
            return adm.at_board()
        store.remove(req.player)
        return _listed()

    @app.post("/caller/callouts/recorder")
    def callout_recorder(request: Request):
        """Open the recorder window's door for some minutes and say where it is and what key its window
        needs. The page asks again while its screen is open."""
        if adm.is_hosted(request):
            return adm.at_board()
        try:
            return {"port": recorder.open(), "key": recorder.key}
        except Exception as e:
            ctx.elog("error", where="recorder", err=str(e)[:200])
            return JSONResponse(status_code=503, content={
                "detail": "The recorder window cannot be opened on this board."})

    @app.post("/caller/callouts/take")
    def callout_take(req: RosterPlayer, request: Request):
        """The sound as the browser recorded it, once: the page that takes it saves the finished one."""
        if adm.is_hosted(request):
            return adm.at_board()
        raw = recorder.take(req.player)
        if raw is None:
            raise HTTPException(status_code=404, detail="no such recording")
        return {"player": req.player, "sound": base64.b64encode(raw).decode()}

    @app.get("/caller/callouts/{clip}")
    def callout_clip(clip: str, request: Request):
        if adm.is_hosted(request):
            return adm.at_board()
        path = store.path(clip)
        if path is None:
            raise HTTPException(status_code=404, detail="no such recording")
        return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "no-cache"})
