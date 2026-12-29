"""FastAPI app for the dart training game. Mirrors labeling.server.create_app:
capture, timestamp, throw-source and central submitter are all injected, so the
whole flow is unit-testable without cameras, model, or network.

A *visit* (storage round) = 3 physical darts, then pull + capture a new empty-board
reference (same as the labeling tool). The *game* runs across visits. Every throw is
saved locally (training capture) AND best-effort submitted to the central server.

This file is the COMPOSITION ROOT only: it builds the shared context + pipeline and
mounts the route modules (trainer/routes/*). Domain logic lives in trainer/pipeline/;
tunable thresholds in trainer/params.py (read them as `params.X` — see that module).
"""
from __future__ import annotations

import os
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from calibration.frames import DEFAULT_CAMS, calibration_id, has_calibration
from trainer import throw_store
from trainer.capture import capture_frames
from trainer.stats.store import StatsStore
from trainer import identity as _identity_impl
from trainer.throw_source import ManualThrowSource
from trainer.central_client import NullCentral
from trainer.context import TrainerContext
from trainer.pipeline import calib as pipeline_calib
from trainer.pipeline import Pipeline
from trainer.pipeline.errors import PipelineConflict
from trainer.routes import admin as admin_routes
from trainer.routes import big_photos
from trainer.routes import guest as guest_routes
from trainer.routes import identity as identity_routes
from trainer.routes import (backup as backup_routes, calibrate,
                            caller as caller_routes, callouts as callouts_routes,
                            control as control_routes, detect,
                            events as events_routes, game, models, photos as photos_routes,
                            review, social, status, throws, tournament)
from trainer.leaderboard import LocalLeaderboard
from trainer.session import SessionState

# The player crypto-identity module, or None when coincurve/mnemonic are missing (-> 501s).
identity = _identity_impl if _identity_impl.AVAILABLE else None
__all__ = ["create_app"]




def create_app(out_dir: str, capture_fn=None, ts_fn=None, throw_source=None,
               submitter=None, default_player: str = "anon", rig_id: str = "dev",
               monitor=None, stage_dir: str | None = None, async_save: bool = False,
               model_version: str = "unknown", calibrate_fn=None,
               calibrate_out_root=None, cams=DEFAULT_CAMS,
               batch_review: bool = False, telemetry_start: bool = True,
               stats_store=None, scoring_devices: list[str] | None = None) -> FastAPI:
    capture_fn = capture_fn or (lambda: capture_frames())
    ts_fn = ts_fn or (lambda: str(int(time.time())))
    throw_source = throw_source or ManualThrowSource()
    submitter = submitter or NullCentral()
    local_lb = LocalLeaderboard(out_dir)        # works standalone (no central needed)
    from trainer import boards
    groups = boards.Groups(out_dir)
    from trainer.control.link import LinkStore
    control_link = LinkStore(out_dir)

    from trainer.roster import Roster
    roster = Roster(out_dir)
    # Local-first stats record. DURABLE -> out_dir (the SD, with the
    # outbox), never stage_dir. If it cannot open, the rig plays on: stats are additive.
    try:
        stats = stats_store or StatsStore(out_dir)
    except Exception as e:
        print("[trainer] stats.db unavailable (%s) — playing on without local stats" % e,
              flush=True)
        stats = None
    if stats is not None:
        submitter.attach_stats(stats)      # elo flush -> match summary
    # frames stage on `stage_dir` (a ramdisk in prod, so the slow microSD isn't on the hot path);
    # central is the durable copy, outbox+highscores stay on out_dir (SD). defaults to out_dir.
    stage = stage_dir or out_dir
    has_auto = monitor is not None      # hands-free motion-triggered detection

    def _default_calibrate_capture() -> dict:
        """Grab + average ~30 empty-board frames per camera for re-calibration. Reuses the
        SAME capture path as the throw flow: if the monitor is active it OWNS the devices,
        so pull recent frames from it (never re-open a device it already holds); otherwise
        fall back to capture_frames. Returns {cam_index: BGR uint8 mean}."""
        if monitor is not None:
            return monitor.calibration_frames(30)
        # no monitor: average several capture_frames bursts (each is already a median burst)
        import numpy as _np
        acc, cnt = {}, {}
        for _ in range(3):
            fr = capture_fn()
            for c, f in fr.items():
                fa = f.astype(_np.float32)
                acc[c] = fa if c not in acc else acc[c] + fa
                cnt[c] = cnt.get(c, 0) + 1
        return {c: (acc[c] / cnt[c]).astype(_np.uint8) for c in acc}

    calibrate_capture = calibrate_fn or _default_calibrate_capture
    from trainer.params import env_flag as _env_flag
    _api_docs = _env_flag("DT_API_DOCS", False)
    app = FastAPI(title="ocd-core", version="1",
                  description="Train the machine that trains you.",
                  docs_url="/docs" if _api_docs else None,
                  redoc_url="/redoc" if _api_docs else None,
                  openapi_url="/openapi.json" if _api_docs else None)
    # Before every route, including ones a plugin mounts later: a cross-site form
    # cannot set application/json, so a state-changing method without it is refused.
    from trainer.json_body import FrameGuard, JsonBodyGuard
    app.add_middleware(JsonBodyGuard)
    app.add_middleware(FrameGuard)

    @app.exception_handler(PipelineConflict)
    async def _pipeline_conflict(_request: Request, exc: PipelineConflict):
        # The pipeline's refusals, answered exactly as the HTTPException they used to be.
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)

    st = SessionState(session_dir=throw_store.new_session(stage, ts_fn()),
                      throw_source=throw_source, model_version=model_version,
                      player=default_player,
                      calibration_id=None)

    # startup: adopt current cal id from the rig's writable cal dir (if present)
    try:
        root = pipeline_calib.cal_root(calibrate_out_root, out_dir)
        if has_calibration(root, cams):
            st.calibration_id = calibration_id(root, cams)
    except Exception as e:  # noqa: BLE001 — startup must never fail on this; the board still scores
        # said, not swallowed: with no id adopted this session's throws are stamped as the LEGACY
        # anchor until the next calibrate, which is a provenance error worth one log line
        print("[trainer] could not adopt the rig calibration id at startup (%s: %s) — throws "
              "fall back to the legacy anchor stamp until the next calibrate"
              % (type(e).__name__, e), flush=True)

    # the event log is an UPLOAD BUFFER (telemetry.ship_events posts it to central and only then
    # advances its cursor), so it belongs on the ramdisk, not the SD. tmpfs outlives the process, so
    # an offline spell still replays across ship failures and service restarts; only a reboot while
    # central is unreachable drops it, and what is lost is diagnostics, not throws (those spill).
    _elog_path = os.path.join(stage, "events-%s.jsonl" % st.session_dir.name)

    ctx = TrainerContext(st=st, out_dir=out_dir, stage=stage, rig_id=rig_id,
                         default_player=default_player, batch_review=batch_review,
                         async_save=async_save, has_auto=has_auto,
                         capture_fn=capture_fn, ts_fn=ts_fn, submitter=submitter,
                         monitor=monitor, stats=stats, local_lb=local_lb, groups=groups,
                         roster=roster, cams=tuple(cams),
                         calibrate_out_root=calibrate_out_root,
                         calibrate_capture=calibrate_capture, elog_path=_elog_path, identity=identity)
    if calibrate_fn is None and monitor is not None:
        newest = monitor.latest
        ctx.calibrate_single = lambda: {c: f for cam in cams for c, f in newest(cam).items()}
    attach_elog = getattr(submitter, "attach_elog", None)
    if callable(attach_elog):
        attach_elog(ctx.elog)
    # the board's own name, from one source, never the hostname
    from trainer.board_name import board_name
    ctx.board_name = board_name(rig_id)
    # Paths the scoring cameras are configured on. None means the shipped default.
    # An explicit list (including empty) is what this process was started with.
    from trainer.capture import scoring_device_paths
    ctx.scoring_devices = (scoring_device_paths() if scoring_devices is None
                           else list(scoring_devices))
    # Which model this board runs (follow stable / pin a version). Lives on out_dir so it
    # survives a deb upgrade; DT_MODEL_PIN still outranks it. __main__ hands ctx.model_sync the
    # poller so /models/select can wake it instead of waiting out a 15-minute interval.
    from trainer.model_pref import ModelPref
    ctx.model_pref = ModelPref(out_dir)
    from trainer.photo_pref import PhotoPref, board_outbox, clean_stage_pictures, log_unreadable_env
    ctx.photo_pref = PhotoPref(out_dir)
    if ctx.photo_pref.damaged:
        ctx.elog("send_dart_photos", send_dart_photos=False, damaged=True)
    log_unreadable_env(ctx.elog)
    clean_stage_pictures(stage, board_outbox(ctx), sending=ctx.photo_pref.sending())
    # The board's control link (control API): set before plugins load, so a
    # controller plugin can follow it.
    ctx.control_link = control_link

    # Blind rig-local A/B over the motion sample cadence (missed-dart endpoint only). Lives on
    # out_dir so a months-long window survives deb upgrades. Off unless DT_SAMPLING_AB=1; when off
    # it is still constructed but returns None and touches nothing.
    from trainer.params import env_flag, env_num
    from trainer.sampling_ab import SamplingAB
    ctx.sampling_ab = SamplingAB(
        out_dir,
        games_per_block=env_num("DT_SAMPLING_AB_GAMES", 10, int),
        monitor=monitor,
        enabled=env_flag("DT_SAMPLING_AB"),
        seed=rig_id)
    # Pull any ramdisk/forensics evidence that survived into the durable SD log before the next
    # reboot can wipe /dev/shm. Best-effort; never blocks startup.
    if ctx.sampling_ab.enabled:
        try:
            n = ctx.sampling_ab.harvest(
                stage,
                os.path.join(out_dir, "forensics"),
                out_dir,
            )
            if n:
                print("[sampling_ab] harvested %d evidence lines into durable log" % n, flush=True)
        except Exception as e:
            print("[sampling_ab] harvest skipped: %s" % e, flush=True)

    app.state.set_pending_model = ctx.set_pending_model
    app.state.ctx = ctx                 # __main__ attaches the ModelSync here after create_app
    ctx.wire_composite()

    from trainer.events import EventBus
    bus = EventBus()
    ctx.events = bus

    from trainer.caller.caller import Caller
    from trainer.caller.callouts import Callouts
    from trainer.caller.settings import CallerSettings
    from trainer.online_match_port import live_match_port
    from trainer.recorder import Recorder
    ctx.callouts = Callouts(out_dir)
    ctx.recorder = Recorder(out_dir)     # opens on demand, never at start
    ctx.caller = Caller(
        CallerSettings(out_dir),
        publish=lambda payload: bus.publish("call", payload),
        voice_ok=caller_routes.voice_installed,
        online=lambda: live_match_port(ctx) is not None,
        game=lambda: ctx.st.game,
        run_id=lambda: ctx.st.run_id,
        callout=ctx.callouts.stem)

    pipe = Pipeline(ctx)
    app.state.pipe = pipe               # __main__ drives its DecisionWorker off this

    from trainer.tournament.runner import TournamentRunner
    ctx.tournaments = TournamentRunner(ctx, pipe)

    # Optional plugins. Off → ctx.match_port stays None.
    # ui_extensions: a plugin may append {id, label, script, default_enabled}. GET /plugins/ui
    # serves that list. The page decides whether to load each same-origin script.
    from trainer.plugins import load as load_plugins
    ctx.match_port = None
    ctx.board_pair = None
    ctx.ui_extensions = []
    ctx.plugins = load_plugins(app, ctx, pipe)

    # Health, events and feedback a board sends on its own.
    # A board that cannot be opened remotely still has to explain itself:
    #  health   — alive or not, build, model, calibration, fps, disk, and camera
    #             geometry (whether one model can serve this board: RIG_FRAME.md)
    #  events   — the structured decision log (poll_throw / hold / ignore / takeout /
    #             error). This is what diagnoses a detection complaint.
    #  feedback — the human channel (POST /feedback)
    # Telemetry must never cost a throw. Health and events are fire-and-forget on a
    # daemon thread and are dropped on failure — they never enter the outbox, so they
    # cannot stall the throw queue, and a board that was offline does not upload the
    # whole gap when it returns. Feedback was typed by a person, so it goes through
    # the outbox and is retried.
    telemetry = None
    if submitter.configured:
        from trainer import send_consent
        from trainer.telemetry import Telemetry
        telemetry = Telemetry(submitter, rig_id=rig_id,
                              cal_dir=ctx.cal_root, cams=ctx.cams,
                              event_log=_elog_path, state_fn=lambda: pipe.game_view(),
                              data_dir=out_dir,
                              refiner_fn=lambda: (pipe.wire_refine.identity()
                                                  if getattr(pipe, "wire_refine", None) is not None else None),
                              redact=lambda events: send_consent.hide_people(ctx, events))
        if telemetry_start and telemetry.uploads:
            telemetry.start()

    ctx.telemetry = telemetry
    try:
        from trainer.telemetry import deb_version as _deb_version
        _app_version = _deb_version() or ""
    except Exception:
        _app_version = ""
    ctx.app_version = _app_version

    from trainer.bindings import Bindings, collapse_roster, rebuild_from_board, recover_from_stats
    from trainer import board_ids as _board_ids
    from trainer.guest import GuestStore
    ctx.bindings = bindings = Bindings(out_dir)    # one ID = one name
    roster.hidden = bindings.is_alias              # ...and one visible row
    if identity is not None and getattr(identity, "AVAILABLE", False):
        extra = []
        try:
            extra.extend(r["name"] for r in roster.recent(10_000))
        except Exception:
            pass
        try:
            extra.extend(stats.player_names() if stats is not None else [])
        except Exception:
            pass
        identity.migrate_key_files(out_dir, extra, ctx.elog)
    ctx.guests = GuestStore(  # guest passes, LAN only; a guest's identity stays on the board
        out_dir, rig_id,
        is_local=lambda n: _resident_name(n),
        has_key=lambda n: identity is not None and identity.load(out_dir, n) is not None,
        bound=bindings.npub_of, bound_name=bindings.display_of,
        provisional=lambda n: _board_ids.provisional(ctx, n), given_away=bindings.retired_name_of,
        retired=bindings.is_retired)
    from trainer import pass_end as _pass_end
    _pass_end.attach(ctx)
    # A board updated to this release (or restored): its key files and passes become bindings.
    try:
        rebuild_from_board(bindings, out_dir=out_dir, identity_mod=identity, guests=ctx.guests,
                           roster=ctx.roster, stats=ctx.stats, elog=ctx.elog)
        # ...and, once, from stats.db's play-time npubs: a key removed before the tombstone shipped
        recover_from_stats(bindings, ctx.stats, ctx.elog)
        # ...and an npub with several rows keeps its current one
        collapse_roster(bindings, ctx.roster, ctx.elog)
        if identity is not None and getattr(identity, "AVAILABLE", False):
            identity.migrate_key_files(out_dir, list(bindings.npubs()), ctx.elog)
    except Exception as e:  # noqa: BLE001 — never stop the board from starting over a rebuild
        ctx.elog("error", where="bindings_rebuild", err=str(e))
        if identity is not None and getattr(identity, "AVAILABLE", False):
            identity.migrate_key_files(out_dir, extra, ctx.elog)
    try:
        # ...then, once, every plain player gets a board-made Player ID
        from trainer.board_ids import drop_backed_up_words, mint_plain_players
        mint_plain_players(ctx)
        drop_backed_up_words(ctx)          # a backed-up ID keeps no words here
    except Exception as e:  # noqa: BLE001 — never stop the board from starting over it
        ctx.elog("error", where="identity_mint", err=type(e).__name__)

    # The board's owner and admins: admins.json, written once at the first start of v1
    # with the owner the update rule picks — after the bindings above, which it ranks by.
    from trainer import admins as _admins
    ctx.admins = _admins.Admins(out_dir)
    ctx.admin_gate = lambda request, action: _admins.plugin_gate(request, ctx, action)
    try:
        _admins.settle_owner(ctx)
    except Exception as e:  # noqa: BLE001 — never stop the board from starting over it
        ctx.elog("error", where="admins_settle", err=type(e).__name__)
    if ctx.admins.damaged():
        ctx.elog("admin_store_damaged")
    try:
        # ...and, once, the board's groups become memberships of its residents
        boards.migrate_memberships(ctx)
    except Exception as e:  # noqa: BLE001 — never stop the board from starting over it
        ctx.elog("error", where="group_members", err=type(e).__name__)

    def _resident_name(n) -> bool:
        """A local player's name: in the roster, holding a key, or with games in this board's history
        that are not a guest's (a resident removed from quick-pick kept their history)."""
        if ctx.roster.is_local(n) or (identity is not None and identity.load(out_dir, n) is not None):
            return True
        if ctx.player_is_guest(n):
            return False                           # that history is the guest's own
        norm = identity.normalize_player if identity is not None else (lambda s: str(s).strip().lower())
        try:
            return norm(n) in {norm(x) for x in ctx.stats.player_names()}
        except Exception:                          # stats offline: fail closed — ask for a board name
            return True
    route_modules = [review, calibrate, game, status, detect, throws, social, models,
                     identity_routes, guest_routes, tournament, events_routes, backup_routes,
                     caller_routes, callouts_routes, control_routes, photos_routes, big_photos, admin_routes]
    # plugin register() mounts its own routes before core modules.
    for m in route_modules:
        m.mount(app, ctx, pipe)

    # test-only reach-through for assertions that would otherwise need a route each. Production
    # code never reads it (the worker wiring uses app.state.pipe / app.state.ctx), so renaming
    # a key here can only break a test, never rig startup.
    app.state.test_hooks = {"st": st, "_rebaseline": pipe.rebaseline, "pipe": pipe,
                           "events": ctx.events}

    return app
