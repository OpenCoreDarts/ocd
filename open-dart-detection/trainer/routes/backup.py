"""Settings → Backup. The folder lives on the rig (backup.json); the tablet only edits it.

Export is safe during a game. Import is not: it swaps stats.db under the store lock and
refuses unless the board is idle, because an abandoned `status='active'` row is not the
same thing as a visit still on screen.
"""
from fastapi import HTTPException, Request

from trainer import admins, backup
from trainer import board_ids
from trainer.routes.calibrate import writing_calibration
from trainer.schemas import BackupConfig, BackupExport, BackupImport, BackupNudge

# The one-time "back up your players' IDs once" line: ended for good by its
# "Not now", and never shown while no board-made ID on this board lives only here.
IDS_NUDGE = "ids_nudge_v1"


def _http(err: backup.BackupError) -> HTTPException:
    return HTTPException(status_code=err.status, detail=str(err))


def _state(ctx) -> dict:
    cfg = backup.load_config(ctx.out_dir)
    dest = cfg["dir"]
    why = ""
    if dest:
        try:
            backup.check_dir(dest, ctx.out_dir, ctx.cal_root)
        except backup.BackupError as e:
            why = str(e)
    ok = not why
    return {
        "dir": dest,
        "daily": cfg["daily"],
        "dir_ok": ok,
        "dir_error": why,                # the reason, e.g. which user needs write access
        "archives": backup.list_archives(dest) if dest and ok else [],
        "ids_nudge": _ids_nudge(ctx),
        "consent_passes": backup.holds_consent(ctx.out_dir),
    }


def _ids_nudge(ctx) -> bool:
    """Once per board: a board-made ID here has never left it (no key backup holds it yet)."""
    b = getattr(ctx, "bindings", None)
    if b is None or b.done(IDS_NUDGE):
        return False
    try:
        return bool(board_ids.never_left_keys(ctx))
    except Exception:  # noqa: BLE001 — a nudge is advice, never a reason for the screen to fail
        return False


def _apply_calibration(ctx) -> None:
    from trainer.routes.calibrate import _serve_calibration
    _serve_calibration(ctx, "backup_import")


def mount(app, ctx, pipe):
    @app.get("/backup")
    def backup_state(request: Request):
        admins.require_admin(request, ctx, "backup_folder")     # folder, archives, rig id
        return _state(ctx)

    @app.post("/backup")
    def backup_save(body: BackupConfig, request: Request):
        admins.require_admin(request, ctx, "backup_folder")     # a board setting
        try:
            backup.save_config(ctx.out_dir, body.dir, body.daily, ctx.cal_root)
        except backup.BackupError as e:
            raise _http(e)
        return _state(ctx)

    @app.post("/backup/export")
    def backup_export(request: Request, body: BackupExport | None = None):
        """Write a tar now. Ignores the daily flag — that flag is only the timer. A key backup asks
        for an admin's PIN on a PIN-protected board; a plain one stays open."""
        body = body or BackupExport()
        if body.keys:
            admins.require_admin(request, ctx, "key_backup", fresh=True)
        if ctx.stats is None:
            raise HTTPException(status_code=503, detail="local stats are unavailable")
        cfg = backup.load_config(ctx.out_dir)
        if not cfg["dir"]:
            raise HTTPException(status_code=400, detail="set a backup folder first")
        marked = False
        if body.keys:
            # Marked before the archive is written so its own bindings.json says the keys left.
            # A failed export puts the bindings back, so a short password or a missing database
            # does not close names that never left.
            board_ids.mark_keys_leaving(ctx, "key_backup")
            marked = True
        try:
            info = backup.export_archive(
                ctx.out_dir, cfg["dir"], cal_root=ctx.cal_root,
                keys_rig_id=ctx.rig_id if body.keys else None,
                password=body.password if body.keys else "")
        except backup.BackupError as e:
            if marked:
                board_ids.unmark_keys_leaving(ctx, "key_backup")
            raise _http(e)
        except Exception:
            if marked:
                board_ids.unmark_keys_leaving(ctx, "key_backup")
            raise
        print("[trainer] backup wrote %s (%s games)" % (info["name"], info["games"]),
              flush=True)
        return info

    @app.post("/backup/nudge")
    def backup_nudge(body: BackupNudge):
        """"Not now" on the one-time line: it is not shown on this board again."""
        if body.answer != "not_now":
            raise HTTPException(status_code=422, detail="answer must be not_now")
        b = getattr(ctx, "bindings", None)
        if b is not None:
            b.mark_done(IDS_NUDGE)
        return {"ids_nudge": False}

    @app.post("/backup/import")
    def backup_import(body: BackupImport, request: Request):
        admins.require_admin(request, ctx, "backup_restore")    # a board setting
        if ctx.stats is None:
            raise HTTPException(status_code=503, detail="local stats are unavailable")
        if not ctx.idle_boundary():
            raise HTTPException(
                status_code=409,
                detail="a game is in progress — finish it before importing")
        cfg = backup.load_config(ctx.out_dir)
        if not cfg["dir"]:
            raise HTTPException(status_code=400, detail="set a backup folder first")
        try:
            with writing_calibration(ctx):
                info = backup.import_archive(
                    ctx.out_dir, cfg["dir"], body.name, ctx.stats,
                    roster=ctx.roster, leaderboard=ctx.local_lb, groups=ctx.groups,
                    bindings=getattr(ctx, "bindings", None),
                    cal_root=ctx.cal_root,
                    on_calibration=lambda: _apply_calibration(ctx),
                    # the people who live here come back with their pass records
                    on_household=getattr(getattr(ctx, "guests", None), "load_all", None),
                    rig_id=ctx.rig_id, rig_id_auto=getattr(ctx, "rig_id_auto", True),
                    password=body.password, guests=getattr(ctx, "guests", None),
                    elog=ctx.elog)
        except backup.BackupError as e:
            raise _http(e)
        print("[trainer] backup imported %s (%s games) aside %s" % (
            info["name"], info["games"], info["aside"]), flush=True)
        left = info.get("left_out")
        if left:
            print("[trainer] backup import left out: %s" % ", ".join(left.get("names") or []),
                  flush=True)
            ctx.elog("backup_left_out", members=int(left.get("members") or 0),
                     keys=bool(left.get("keys")), household=int(left.get("household") or 0))
        if getattr(ctx, "photo_pref", None) is not None:
            ctx.photo_pref.reload()
            if not ctx.photo_pref.sending():
                from trainer.photo_pref import sending_turned_off
                sending_turned_off(ctx)
        try:
            admins.settle_after_restore(ctx)              # a new card picks its owner
        except Exception as e:  # noqa: BLE001 — the restore itself is done
            ctx.elog("error", where="admins_restore", err=type(e).__name__)
        set_aside = info.pop("_set_aside", [])            # npubs: never in the answer
        arrived = info.pop("_arrived", [])
        ids: dict = {"continued": [], "newer_key_backup": False,
                     "kept_newer": sorted({s["name"] for s in set_aside if s.get("name")})}
        info["ids"] = ids
        central_key = getattr(getattr(ctx, "identity", None), "central_key", None)
        for s in set_aside:
            # an older key whose name kept a newer ID went to identities/retired/: central's short keys only, never an npub or a key
            ctx.elog("key_set_aside", player=s.get("name"), reason="name_has_newer_id",
                     key=central_key(s["npub"]) if central_key else None,
                     kept=central_key(s["kept"]) if central_key and s.get("kept") else None)
        if getattr(ctx, "bindings", None) is not None:
            # every player key that came in from a key backup has been off the board: a later plain
            # restore never continues it, whatever the file's own records say (fail closed)
            for npub in arrived:
                ctx.bindings.mark_left(npub, "key_backup")
            # the restored passes and roster name their IDs: bind them (never moves a bound name)
            from trainer.bindings import rebuild_from_board, recover_from_stats
            try:
                rebuild_from_board(ctx.bindings, out_dir=ctx.out_dir, identity_mod=ctx.identity,
                                   guests=getattr(ctx, "guests", None), roster=ctx.roster,
                                   stats=ctx.stats, elog=ctx.elog)
                # the restored stats.db may be a pre-release board's (a new SD card): recover from it
                # too, whatever this board did at its own first start (bound names are never moved)
                recover_from_stats(ctx.bindings, ctx.stats, ctx.elog, force=True)
                # a board-made ID that never left the board and whose key is not back: the same
                # player under a new board-made ID. Not while a key backup
                # newer than this archive sits beside it: it may hold those keys (fail closed).
                ids["newer_key_backup"] = backup.newer_key_backup(cfg["dir"], body.name)
                if ids["newer_key_backup"]:
                    ctx.elog("binding_continue_skipped", reason="newer_key_backup")
                else:
                    ids["continued"] = board_ids.continue_never_left(ctx)
                # ...and the restored roster's plain players get their IDs
                from trainer.board_ids import mint_plain_players
                mint_plain_players(ctx, force=True)
            except Exception as e:  # noqa: BLE001 — the import itself succeeded
                ctx.elog("error", where="bindings_rebuild", err=str(e))
        keys = info.get("keys")
        guests = getattr(ctx, "guests", None)
        if keys and keys.get("action") == "restore" and guests is not None and hasattr(guests, "await_restart"):
            guests.await_restart(keys.get("rig_id") or "")    # passes for that id wait for the restart
        if keys:
            # Uploads queued under this board's current id are refused once it becomes the
            # archive's board. They stay in the outbox (never thrown away); say how many.
            pending = 0
            outbox = getattr(ctx.submitter, "outbox", None)
            if keys["action"] == "restore" and outbox is not None:
                try:
                    pending = len(outbox.pending())
                except Exception:  # noqa: BLE001 — a count is advice, never a reason to fail
                    pending = 0
            keys["pending_uploads"] = pending
            print("[trainer] backup keys: %s for %s (board key %s, %d player keys)" % (
                keys["action"], keys["rig_id"], keys["board_key"], keys["players"]), flush=True)
        return info
