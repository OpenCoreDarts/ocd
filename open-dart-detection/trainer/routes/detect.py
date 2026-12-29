"""Detection routes: /detect (forced), /poll (hands-free loop incl. takeout/dispute
verdicts) and /motion.jpg - mounted by trainer.server.create_app."""

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, Response

from trainer.online_match_port import live_match_port, notify_match_port
from trainer.pipeline import pause
from trainer.pipeline.dart import Dart
from trainer.pipeline.events import dispute_unanswered


def stamp_dirty(st, dirty: bool, page: str | None = None) -> None:
    """The /poll side-effects a hosted client must reproduce (board.http):
    contact for freeze detection, and the takeout-commit gate — a dirty crosshair edit defers
    a pending takeout (pipeline.decide's pending_takeout branch).

    `page` says which open page is asking. Only the page that set the hold releases it: every
    other page polls quietly, and that must not end a correction half made on this one. A page
    that goes away is covered by the hold's own time limit (params._SAVE_FIRST_MAX_S)."""
    import time as _time
    st.client_contact_ts = _time.time()
    if dirty:
        st.crosshair_dirty_ts = _time.time()
        st.crosshair_dirty_by = page
    elif st.crosshair_dirty_by == page:
        st.crosshair_dirty_ts = None


def mount(app, ctx, pipe):
    st = ctx.st
    batch_review, capture_fn, monitor = ctx.batch_review, ctx.capture_fn, ctx.monitor
    _elog, _signals, _maybe_swap_model = ctx.elog, ctx.signals, ctx.maybe_swap_model
    _maybe_fieldab = ctx.maybe_apply_fieldab
    _touch = ctx.touch
    _prev_frames, _hold, _commit = pipe.prev_frames, pipe.hold, pipe.commit
    _commit_held, _begin_visit, _write_anchor = pipe.commit_held, pipe.begin_visit, pipe.write_anchor
    _reconcile, _game_view = pipe.reconcile, pipe.game_view
    _cal_root = ctx.cal_root
    _h_cache = {}          # {(calibration_id, cam): H or None}

    def _overlay_h(cam):
        """The COMPOSED homography for one camera, cached per calibration_id.

        composed() (not the raw `homography` field) is the documented load path — it applies
        the confirmed-orientation rotation, same as model.infer.load_homographies. The drawn
        model is 18°-periodic so raw vs composed happens to look identical TODAY; use composed
        anyway, because the day the overlay gains a number or a label the raw path becomes a
        sector-off lie with no visible warning.

        Keyed on st.calibration_id, which is recomputed on every calibration write and at
        startup — the same trigger ctx.wire_composite rewires the composite on.
        """
        import os
        from calibration.frames import composed
        key = (st.calibration_id, cam)
        if key in _h_cache:
            return _h_cache[key]
        p = os.path.join(_cal_root, "cam%d" % cam, "calibration.json")
        if not os.path.exists(p):
            _h_cache[key] = None
            return None
        try:
            H = composed(_cal_root, cam)
        except Exception:
            # Corrupt/unreadable: do NOT cache — a transient read must not pin "no cal" forever.
            return None
        _h_cache[key] = H
        return H

    def _overlay_undistort(cam):
        """Undistort spec when the cal was solved in undistorted pixel space, else None."""
        import os
        from calibration.frames import undistort_spec
        p = os.path.join(_cal_root, "cam%d" % cam, "calibration.json")
        if not os.path.exists(p):
            return None
        return undistort_spec(_cal_root, cam)

    # "Detect now" holds or commits under the scoring lock, like the motion path (decide_once):
    # hold() checks the card has room, previews, then appends, and a motion hold in between made a
    # 4-dart card the pull dropped (test_review_lock). Only the hold / commit:
    # the capture and the model call above it stay outside, so the board never waits on them.
    def _hold_locked(*a, **k):
        with st.scoring_lock:
            return _hold(*a, **k)

    def _commit_locked(*a, **k):
        with st.scoring_lock:
            return _commit(*a, **k)

    @app.post("/detect")
    def detect():
        """Force a detection now (manual fallback): capture, run the model, and commit the
        dart. With no model, hold frames for a manual tap + Save (/throw)."""
        if st.game is None or st.round_dir is None:
            raise HTTPException(status_code=409, detail="start a game first")
        if pause.is_paused(st):
            # a hand is at the board on purpose (trainer/pipeline/pause.py): nothing to look for
            raise HTTPException(status_code=409, detail="detection is paused — tap Resume first")
        # visit_cap, not a constant 3: a bull-off round is two darts.
        # Same darts-down derivation as the settle gate (sum of committed + held slots;
        # bull-off bounce rethrows do not occupy a slot).
        _cap = int(st.visit_cap or 3)
        darts_now = pipe.darts_down_now()
        if st.game.is_over or darts_now >= _cap:
            raise HTTPException(status_code=409, detail="visit full — pull darts")
        # Camera standby: a forced capture wakes sleeping cameras and waits for them (never a
        # stale frame). Outside scoring_lock — a wake takes seconds.
        if pipe.ensure_cameras("detect") != "on":
            raise HTTPException(status_code=503, detail="the cameras are not ready")
        mp = live_match_port(ctx)
        if mp is not None and not mp.allows_scoring():
            # This used to 409 "not your turn" and drop the dart.
            # "Detect now" is the player saying a dart IS in the board — the same physical
            # fact the motion path parks. Refusing it here lost the dart
            # AND left every later proposal diffing against a board one dart short. Park it
            # through the same buffer, so it plays into the visit when the turn comes back.
            _elog("online_not_my_turn", where="detect")
            notify_match_port(ctx, "match_port_turn_signal", "on_turn_signal", "out_of_turn",
                              port=mp)
            n_before, n_early = pipe.park_out_of_turn(capture_fn())
            _touch()
            return {"committed": False, "waiting_turn": True,
                    "parked": n_early > n_before, "pending_early": n_early,
                    "out_of_turn": dict(st.out_of_turn_last or {})}
        sig = _signals(emitted=False)
        _elog("detect_forced", **sig)   # a forced capture: A-driver may have missed
        st.recheck_dart = None      # the dart the after-pull check saw is the one read here
        from trainer.pipeline import pull_window_shadow
        pull_window_shadow.pair_close(pipe, reason="detect_forced")
        frames = capture_fn()
        if not frames:
            raise HTTPException(status_code=503,
                                detail="no picture from the cameras. Tap the dart on the board.")
        prev = _prev_frames()
        # The same scoring stack as a dart thrown in turn and an early one (localise_dart): live
        # Step 3, or geometry first (0.9.149) racing the model, then the refiner and the shadows.
        from trainer.pipeline.decide import localise_dart
        d, _why, info = localise_dart(pipe, frames, prev)
        # Detect now is the player saying a dart IS in the board, so a real no-position dart
        # (motion missed it, confidence above 0) still holds. A live Step 3 no_start / no-evidence
        # MISS comes back as a LocalisedDart with confidence 0.0 — holding that invents a phantom
        # (peak 0 after an early dart was flushed; prev_frames already
        # contained the held dart). Fail closed: refuse the hold, keep the frames for a tap.
        peak_a = sig.get("peak_a")
        zero_motion = peak_a is not None and int(peak_a) == 0
        conf = float(d.confidence or 0.0) if d is not None else 0.0
        phantom = (d is not None and zero_motion and conf == 0.0
                   and (bool(d.no_position) or d.contact_mm is None))
        if d is None or phantom:
            already_held = bool(
                zero_motion and st.held and (
                    (st.out_of_turn_last or {}).get("outcome") == "played"
                    or any((h.get("arb") or {}).get("out_of_turn") for h in st.held)))
            if phantom:
                _elog("detect_declined", reason="no_new_dart", peak_a=int(peak_a),
                      confidence=round(conf, 4), no_position=bool(d.no_position),
                      n_held=len(st.held), already_held=already_held, source=d.source)
            elif already_held:
                _elog("detect_declined", reason="already_held", peak_a=int(peak_a),
                      n_held=len(st.held), source=info.get("source"))
            st.pending = frames
            out = {"committed": False, "proposal": {"contact_mm": None, "source": info.get("source")}}
            if already_held:
                out["already_held"] = True
            return out
        # no_position: the dart is real but unplaceable — unless geometry answered, commit it like a
        # bounce (confirmed None -> sector-less MISS) while KEEPING the model's point as evidence.
        npos, served = d.no_position, d.contact_mm
        if batch_review:
            return {"committed": False, **_hold_locked(frames, served, d.source, **d.hold_kwargs())}
        return {"committed": True, "contact_mm": None if npos else served,
                **_commit_locked(frames, Dart(confirmed=None if npos else served,
                                       proposed=served, source=d.source,
                                       confidence=d.confidence, no_position=npos,
                                       miss_mass=d.miss_mass, arb=d.arb,
                                       proposal_frames=d.proposal_frames,
                                       after_pause=pause.take_after_pause(st)))}

    @app.get("/poll")
    def poll(dirty: bool = False, page: str | None = None):
        """Hands-free: report scoring state / drive the pipeline when no worker is running.

        Decision path lives in pipe.decide_once(). With a DecisionWorker running
        (__main__ only), this route is a READER — it must not call decide_once (two drivers
        would double-score). Without a worker (tests, tools), it still drives the tick so
        the existing suite stays green.
        """
        stamp_dirty(st, dirty, page[:64] if page else None)
        worker = getattr(ctx, "decision_worker", None)
        if worker is None:
            _maybe_fieldab()
            _maybe_swap_model()
            return pipe.decide_once(dirty=dirty)
        # Worker owns the loop — LEAN quiet-tick envelope only (same shape decide_once uses when
        # nothing happened). Spreading **_game_view() here put `held` on EVERY poll; the UI treats
        # `held!==undefined` as "a dart just landed" and zoomReset()s — which undoes a crosshair
        # zoom within one 400ms tick (0.7.58). Catch-up is the client's rev-gap
        # path: when rev moves it fetches /status for the full view.
        cams = monitor.camera_health() if monitor is not None else {}
        if monitor is None or st.game is None or st.round_dir is None or st.game.is_over:
            lean = {"event": False, "rev": st.rev, "disputed": st.disputed,
                    "dispute_unanswered": dispute_unanswered(st),
                    "anchor_suspect": st.anchor_suspect}
            if cams:
                lean["cameras"] = cams
            return lean
        return {"event": False, "rev": st.rev, "motion": monitor.motion, "fps": monitor.fps(),
                "disputed": st.disputed, "dispute_unanswered": dispute_unanswered(st),
                "anchor_suspect": st.anchor_suspect, "cameras": cams}

    def _no_frame(cam: int) -> HTTPException:
        """No picture, and what the cameras are doing: a camera that sleeps or starts is not a broken one."""
        return HTTPException(status_code=503, detail="no frame from cam%d yet" % cam,
                             headers={"X-Camera-State": pipe.camera_state()})

    @app.get("/camera/{cam}.jpg")
    def camera_jpg(cam: int):
        """One camera's CURRENT raw frame, unannotated.

        Two jobs. For the player: a live look at what each camera actually sees — focus, framing,
        a black feed, a bracket in shot — which /motion.jpg could never give because it is cam0-only
        and draws motion on top. For diagnosis: unmodified pixels. The calibration overlays are the
        raw frame with rays and dots painted on, so tuning a wire detector against them means tuning
        against your own annotations.

        Read-only and cheap: monitor.latest() copies one already-captured frame. No device is opened,
        so this is safe to poll while a game is running.
        """
        if monitor is None:
            raise HTTPException(status_code=404, detail="no monitor")
        pipe.view_lease("camera_view")        # keeps awake cameras awake; never wakes them
        fr = monitor.latest(cam)
        f = fr.get(cam)
        if f is None:
            raise _no_frame(cam)
        import cv2
        ok, buf = cv2.imencode(".jpg", f, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
        if not ok:
            raise HTTPException(status_code=500, detail="encode failed")
        return Response(content=buf.tobytes(), media_type="image/jpeg",
                        headers={"Cache-Control": "no-store"})

    @app.get("/camera/{cam}/overlay.jpg")
    def camera_overlay_jpg(cam: int):
        """One camera's current frame with the SAVED calibration drawn on it.

        The difference from /calibrate/live/{cam}.jpg is the whole point: that one runs a
        FRESH solve and answers "could we calibrate from here?"; this one draws the geometry
        the rig is scoring with RIGHT NOW, and answers "did this camera move?". Rings off the
        metal = it moved. No solving, so it is cheap enough to poll during a game.

        Per-camera failure only: a missing or unreadable cam1 cal must still leave cam0 and
        cam2 drawing, so the load is caught per request-for-one-cam and degrades to the raw
        frame with x-cal: none — never a blank feed.

        Homography is composed() (not raw), cached per st.calibration_id — see _overlay_h.
        """
        if monitor is None:
            raise HTTPException(status_code=404, detail="no monitor")
        pipe.view_lease("camera_view")
        fr = monitor.latest(cam)
        f = fr.get(cam)
        if f is None:
            raise _no_frame(cam)
        import cv2
        vis, cal_state = f, "none"                    # BGR fallback = the raw frame
        try:
            H = _overlay_h(cam)
            if H is not None:
                from calibration.align_blueprint import project_model_overlay
                work = f
                spec = _overlay_undistort(cam)
                if spec is not None:                  # H expects undistorted pixels
                    from calibration.undistort import undistort_image
                    work = undistort_image(f, spec)
                vis = cv2.cvtColor(
                    project_model_overlay(cv2.cvtColor(work, cv2.COLOR_BGR2RGB), H),
                    cv2.COLOR_RGB2BGR)
                cal_state = "saved"
        except Exception as e:                        # a viewer must never 500 mid-look
            print("[trainer] overlay cam%s failed: %s" % (cam, e), flush=True)
        ok, buf = cv2.imencode(".jpg", vis, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
        if not ok:
            raise HTTPException(status_code=500, detail="encode failed")
        return Response(content=buf.tobytes(), media_type="image/jpeg", headers={
            "Cache-Control": "no-store", "x-cal": cal_state,
            "x-calibration-id": str(st.calibration_id or ""),
        })

    @app.get("/motion.jpg")
    def motion_jpg():
        """Live cam0 motion-debug frame (changed pixels in red) as a JPEG, for threshold tuning."""
        if monitor is None:
            raise HTTPException(status_code=404, detail="no monitor")
        pipe.view_lease("motion_view")
        j = monitor.debug_jpeg()
        if j is None:
            raise HTTPException(status_code=503, detail="no frame yet")
        return Response(content=j, media_type="image/jpeg",
                        headers={"Cache-Control": "no-store"})

    # ---- camera standby: the button (trainer screen, ocd-dartswitch page, OCD app) ---------------
    # JSON content type required, like ocd-dartswitch's /api/mode: a cross-site form post can never
    # turn a board's cameras on or off.

    def _json_only(request: Request) -> None:
        if not request.headers.get("content-type", "").lower().startswith("application/json"):
            raise HTTPException(status_code=415, detail="Content-Type: application/json required")

    @app.post("/cameras/sleep")
    def cameras_sleep(request: Request):
        """Cameras off now. Refused (409) during a game, a held visit, a calibration or a seated
        online match; a picture viewed a moment ago never refuses it."""
        _json_only(request)
        why = pipe.request_sleep()
        if why is not None:
            return JSONResponse(status_code=409, content={
                "detail": "a game is on" if why in ("game", "held", "online") else "calibrating",
                "reason": why, **pipe.camera_status()})
        return pipe.camera_status()

    # ---- pause detection (trainer/pipeline/pause.py) ----------------------
    # The board's own screen, the hosted page (bridge allowlist) and the app: a hand at the board on
    # purpose scores nothing. JSON only, like the camera buttons.

    @app.post("/detection/pause")
    def detection_pause(request: Request):
        """Stop all verdicts until Resume. 409 without a game in play."""
        _json_only(request)
        why = pipe.pause_detection()
        if why is not None:
            raise HTTPException(status_code=409, detail={
                "no_game": "no game in play", "no_detection": "this board has no dart detection",
            }.get(why, "the game is over"))
        return _game_view()

    @app.post("/detection/resume")
    def detection_resume(request: Request):
        """Read the board once it keeps still, then score again (or ask to clear it). Returns at
        once; detection_pause.state goes checking -> gone (or back to paused with an `ask`)."""
        _json_only(request)
        if pipe.resume_detection() is not None:
            raise HTTPException(status_code=409, detail="detection is not paused")
        return _game_view()

    @app.post("/cameras/wake")
    def cameras_wake(request: Request):
        """Cameras on (also "Try again" after a failed wake). Returns at once; camera_state goes
        waking -> on (or failed)."""
        _json_only(request)
        pipe.ensure_cameras("button", wait=False)
        return pipe.camera_status()
