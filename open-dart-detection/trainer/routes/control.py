"""/api/control/v1 — the board's open control API, phase 1."""
from __future__ import annotations

import time

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel

from trainer.board_name import board_name
from trainer.control.link import Linked

PREFIX = "/api/control/v1"


class LinkReq(BaseModel):
    controller_name: str
    controller_kind: str = ""


def _bearer(request: Request) -> str | None:
    h = request.headers.get("authorization", "")
    return h[7:].strip() if h.lower().startswith("bearer ") else None


def mount(app: FastAPI, ctx, pipe) -> None:
    store = ctx.control_link

    def elog(ev, **kw):
        try:
            ctx.elog(ev, **kw)
        except Exception:
            pass

    @app.get(PREFIX + "/hello")
    def hello():
        st = store.state()
        # the open pass challenge, so an app on this Wi-Fi finds the board that is waiting for it
        # non-null exactly while a challenge waits for an answer
        guests = getattr(ctx, "guests", None)
        nonce = guests.waiting_nonce(time.time()) if guests is not None else None
        body = {"board_name": getattr(ctx, "board_name", None) or board_name(ctx.rig_id), "rig_id": ctx.rig_id,
                "ocd_version": getattr(ctx, "app_version", "") or "", "api": 1,
                "linked": st["linked"], "controller_name": st["controller_name"],
                "linked_since": st["linked_since"], "guest_nonce": nonce}
        # Advertising K is what creates it. A board with no crypto adds nothing.
        from trainer import rig_key
        from trainer.routes.guest import _ensure_residents
        pk = rig_key.advertise(ctx.out_dir)
        if pk is not None:
            body["rig_pk"] = pk
            _ensure_residents(ctx)
        return body

    @app.post(PREFIX + "/link")
    def link(req: LinkReq, request: Request):
        try:
            token = store.link(req.controller_name, req.controller_kind, presented=_bearer(request))
        except Linked:
            elog("control_link_refused", controller_name=req.controller_name[:80])
            raise HTTPException(status_code=409, detail="linked")
        elog("control_link", controller_name=req.controller_name[:80], reason="link")
        return {"token": token}

    @app.post(PREFIX + "/unlink")
    def unlink(request: Request):
        presented = _bearer(request)
        if presented is None:
            # A LAN unlink without the controller's token is the board's own Settings action;
            # on a PIN-protected board it requires an admin's PIN (SECURITY.md).
            from trainer import admins as adm
            adm.require_admin(request, ctx, "control_unlink")
        done = store.unlink(presented, at_board=presented is None)
        if done:
            elog("control_unlink", reason="token" if presented else "board")
        return {"unlinked": done, **store.state()}

    @app.get(PREFIX + "/whoami")
    def whoami(request: Request):
        if not store.check(_bearer(request)):
            raise HTTPException(status_code=401, detail="token")
        return store.state()
