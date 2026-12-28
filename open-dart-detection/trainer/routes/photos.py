"""The board's choice to send dart photos. Mounted by trainer.server.create_app."""
from fastapi import HTTPException, Request

from trainer import admins
from trainer.photo_pref import view
from trainer.schemas import PhotoPrefReq


def mount(app, ctx, pipe):
    @app.get("/settings/photos")
    def get_photos(request: Request):
        if admins.is_hosted(request):
            return admins.at_board()
        return view(ctx)

    @app.post("/settings/photos")
    def set_photos(body: PhotoPrefReq, request: Request):
        """A board setting: an admin's PIN on a PIN-protected board."""
        admins.require_admin(request, ctx, "send_dart_photos")
        pref = ctx.photo_pref
        if pref.fixed():
            raise HTTPException(status_code=409,
                                detail="this board's photo sending is set by its config (DT_SEND_PHOTOS)")
        pref.set(body.send_dart_photos)
        ctx.elog("send_dart_photos", send_dart_photos=pref.sending())
        if not pref.sending():
            from trainer.photo_pref import sending_turned_off
            sending_turned_off(ctx)
        return view(ctx)
