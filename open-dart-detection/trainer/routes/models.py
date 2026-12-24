"""Which model this board runs — mounted by trainer.server.create_app.

Two things the settings pane needs: what is installed right now, and what else is published. The
second one comes from central, so **every path here degrades instead of failing**. Offline-first is
a hard requirement: a rig with no internet still plays,
still scores, and still shows what model it is on. `registry: null` means "could not ask", which the
pane renders as a note — not as an error, and never as an empty picker that reads like the model
vanished.
"""
from fastapi import HTTPException, Request

from trainer import admins

from trainer.model_pref import MANUAL, STABLE
from trainer.model_sync import model_pin_enabled
from trainer.model_version import version_ok
from trainer.schemas import ModelSelect


def mount(app, ctx, pipe):
    st = ctx.st

    def _state(registry=None, error: str = "") -> dict:
        pref = ctx.model_pref
        locked = model_pin_enabled()
        fieldab = bool(getattr(ctx, "fieldab_active", False))
        return {
            # DT_MODEL_PIN wins outright, so report what is actually in force rather than what the
            # file says — a locked rig showing "follow stable" would be a lie the player acts on.
            "mode": MANUAL if locked else (pref.mode if pref else STABLE),
            "version": (pref.version if pref else "") or "",
            "locked": locked,
            # Blind A/B: while an arm overlay serves, the UI must not reveal which
            # model is running — corrections are the gold and must stay unbiased. Masked HERE so
            # every client is blind, not just ours; throws/telemetry keep real versions.
            "fieldab": fieldab,
            "current": ({"version": "A/B", "provenance": {}} if fieldab else
                        {"version": st.model_version,
                         "provenance": getattr(st.throw_source, "provenance", {}) or {}}),
            "pending": "" if fieldab else (ctx.pending_version or ""),
            "registry": registry,
            "registry_error": error,
        }

    @app.get("/models")
    def models():
        """Installed model + the registry list. Never 5xx: central being down is a normal state."""
        rows = ctx.submitter.list_models()
        if rows is None:
            return _state(None, "registry unreachable")
        return _state(rows)

    @app.post("/models/select")
    def select_model(body: ModelSelect, request: Request):
        """Follow the promoted stable head, or pin one published version by name.

        The download happens on the sync thread, and the hot-swap waits for the game to be idle —
        the same path OTA already uses, so switching mid-game finishes the game on the old model
        rather than changing the scorer under a player's darts.

        A board setting: an admin's PIN on a PIN-protected board, never from the hosted page there;
        open as before on an open board.
        """
        admins.require_admin(request, ctx, "model_channel", hosted_when_open=True)
        if model_pin_enabled():
            raise HTTPException(status_code=409,
                                detail="this rig's model is locked by its config (DT_MODEL_PIN)")
        pref = ctx.model_pref
        if pref is None:
            raise HTTPException(status_code=409, detail="no model source configured on this rig")
        mode = body.mode or STABLE
        version = (body.version or "").strip()
        # Stored as-is and later placed in a registry URL. Refuse anything that is not an id.
        if version and not version_ok(version):
            raise HTTPException(status_code=400, detail="unknown model version")
        if mode == MANUAL and not version:
            raise HTTPException(status_code=400, detail="pick a version to pin")
        pref.set(mode, version)
        if ctx.model_sync is not None:
            ctx.model_sync.wake()       # don't make the player wait out a 15-minute poll
        # Return the REGISTRY too. It is not decoration: the UI merges this response over its
        # state, so a bare _state() (registry=None) made a SUCCESSFUL select render as "registry
        # unreachable — keeping what is installed", with an empty picker, while the download was
        # already running. Reported from the board.
        rows = ctx.submitter.list_models()
        return _state(rows, "" if rows is not None else "registry unreachable")
