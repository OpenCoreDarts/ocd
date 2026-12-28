"""The rig's status and diagnostics surface: /status, /perf, /client/resume, /debug,
/feedback, /telemetry/health, plus the static pages (/, /modes, /changelog, /checkout-chart,
/theme.css, /fonts.css and /fonts/) and the unhandled-exception handler - mounted by trainer.server.create_app. Also installs the
plugin-facing ctx.status_view / ctx.stamp_dirty hooks."""
import base64
import json
import os
import re
import time
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

from trainer import perf, send_consent
from trainer.schemas import ClientResume, ClientShown, FeedbackReq

# A plugin script URL: same-origin, under /plugins/, no scheme and no parent segments.
_UI_SCRIPT = re.compile(r"^/plugins/[A-Za-z0-9_./-]+$")
_UI_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# Where a report goes from a board that has no server to send it to: the page names the same address (#fb-offline).
REPORT_URL = "https://github.com/opencoredarts/ocd/discussions"
_STATIC = Path(__file__).resolve().parent.parent / "static"
# the copy the UI build makes: an installed board has no ui/ folder
_FONTS = _STATIC / "fonts"
_FONT_FILES = {
    "atkinson-hyperlegible-latin-400-italic.woff2",
    "atkinson-hyperlegible-latin-400.woff2",
    "atkinson-hyperlegible-latin-700.woff2",
    "bungee-400-latin-ext.woff2",
    "bungee-400-latin.woff2",
}


def mount(app, ctx, pipe):
    trainer_ctx = ctx               # the feedback route names its report `ctx`
    st = ctx.st
    submitter, monitor, rig_id = ctx.submitter, ctx.monitor, ctx.rig_id
    batch_review, telemetry = ctx.batch_review, ctx.telemetry
    _elog, _elog_path = ctx.elog, ctx.elog_path
    _app_version = ctx.app_version
    _preview, _game_view = pipe.preview, pipe.game_view
    # The board's last reports, so a quick snap from the tablet can be finished on a PC.
    from trainer.feedback_history import SHOT_MAX, FeedbackHistory
    from trainer.routes import feedback_followup
    from trainer.board_mic import MAX_CLIP_BYTES, BoardMic, audio_kind
    feedback_history = FeedbackHistory(ctx.out_dir)
    board_mic = BoardMic(ctx.out_dir)
    attach = getattr(submitter, "attach_feedback_history", None)
    if attach is not None:
        attach(feedback_history)
    feedback_followup.mount(app, ctx, feedback_history, board_mic)

    def _voice_note(req: FeedbackReq) -> str | None:
        """The report's voice note as base64: the browser's recording, or the clip the board's
        own microphone made. Checked like central checks it, so a bad clip fails here, at once."""
        import base64
        if req.board_mic:
            data = board_mic.take()
            if data is None:
                raise HTTPException(status_code=409, detail="no voice note recorded on the board")
            return base64.b64encode(data).decode()
        if not req.audio_b64:
            return None
        try:
            data = base64.b64decode(req.audio_b64, validate=True)
        except ValueError:
            raise HTTPException(status_code=400, detail="voice note is not base64")
        if len(data) > MAX_CLIP_BYTES:
            raise HTTPException(status_code=413, detail="voice note too long")
        if audio_kind(data) is None:
            raise HTTPException(status_code=415, detail="voice note is not webm, ogg, wav or mp4 audio")
        return req.audio_b64

    def _client_seen():
        """Stamp that a game-loop client talked to us. Prefer a one-line call at the top of
        game-loop routes (not middleware) so health checks / static never look like a tablet."""
        st.client_contact_ts = time.time()

    @app.get("/perf")
    def perf_report():
        """Where the milliseconds go, per stage (DT_PERF=1 to record; dormant otherwise).

        `enabled: false` is returned explicitly — an empty report must never be misread as
        "nothing is slow" when the truth is "nobody turned it on". Workflow: set DT_PERF=1 in
        /etc/ocd-core/config.env, restart, throw a stint, read this, remove the line."""
        return perf.report()

    @app.post("/perf/client")
    async def perf_client(request: Request):
        """Client-side timings from the tablet, batched, behind the SAME DT_PERF switch.

        The server stages cannot see where the jank actually is — the browser on a weak tablet.
        Two sources arrive here: the rAF drag meter (tagged with the active pan driver, which the
        gear-pane string never was) and PerformanceObserver longtask/INP entries, which carry the
        attribution the frame counter cannot.

        Always 200: perf.record_* no-ops when disabled, so the client needs no special case, and a
        telemetry endpoint must never be able to break play. Unknown modes/kinds are dropped by the
        recorders — these values come from a browser, so the keys are whitelisted."""
        try:
            body = await request.json()
        except ValueError:
            body = None
        b = body if isinstance(body, dict) else {}
        drags = b.get("drags")
        traces = b.get("traces")
        obs = b.get("obs")
        for d in (drags if isinstance(drags, list) else [])[:50]:
            if not isinstance(d, dict):
                continue
            try:
                perf.record_drag(str(d.get("mode", "")), int(d.get("frames", 0)),
                                 int(d.get("jank", 0)), float(d.get("worst_ms", 0.0)),
                                 float(d.get("lag_p50", 0.0)), float(d.get("lag_p95", 0.0)),
                                 float(d.get("lag_worst", 0.0)), int(d.get("beds", 0)),
                                 int(d.get("polls", 0)), int(d.get("idles", 0)))
            except (TypeError, ValueError, OverflowError, AttributeError):
                pass                       # one malformed row must not drop the batch
        for t in (traces if isinstance(traces, list) else [])[:12]:
            if not isinstance(t, dict):
                continue
            try:
                perf.record_trace(str(t.get("mode", "")), float(t.get("dur_ms", 0.0)),
                                  t.get("frames") or [], t.get("marks") or [],
                                  t.get("longtasks") or [])
            except (TypeError, ValueError, OverflowError, AttributeError):
                pass
        for o in (obs if isinstance(obs, list) else [])[:200]:
            if not isinstance(o, dict):
                continue
            try:
                perf.record_obs(str(o.get("kind", "")), float(o.get("ms", 0.0)),
                                str(o.get("name", "")))
            except (TypeError, ValueError, OverflowError, AttributeError):
                pass
        return {"enabled": perf.ON}

    @app.post("/perf/reset")
    def perf_reset():
        """Zero the samples — lets one stint be measured without the warm-up in it."""
        perf.reset()
        return perf.report()

    def _status_view() -> dict:
        """The /status envelope, callable off-route.

        In batch review this must be the PREVIEW, exactly like /poll: mid-visit the truth the user is
        looking at is "170 minus the darts already in the board", and st.game hasn't seen those yet.
        Returning the live game here meant a page reload mid-visit showed the score as it was BEFORE
        the visit, and no checkout suggestion (a route out of 170 in the 2 darts left doesn't exist,
        so the slots just went blank).

        The relayed read (live_lane's board.view) must return exactly this — the hosted UI is the
        same code reading the same envelope. Calling pipe.game_view() instead would skip the
        batch-review preview and show a mid-visit score from before the visit."""
        # Age BEFORE stamping so the first /status of a session reports None (nobody was here yet).
        age = (None if st.client_contact_ts is None
               else round(time.time() - st.client_contact_ts, 1))
        _client_seen()
        # Under the scoring lock: a pull commits the held darts one by one (a capture each on the
        # Pi) after emptying `held`; read in between, the screen flicked back to the score from
        # before the visit (Bob's 27 / Bermuda / solo ATC). Waiting for the
        # commit to finish is the whole fix — the view is then always a finished state.
        with st.scoring_lock:
            v = _preview() if batch_review else _game_view()
        v["version"] = _app_version              # the UI auto-reloads when this changes (deploy under a stale tab)
        v["last_client_contact_age_s"] = age
        # Events and hints the DecisionWorker produced but no /poll envelope delivered.
        # Client rev-gap catch-up calls announce(events) so leg toasts / game_over copy still fire.
        if st.ui_events:
            v["events"] = list(st.ui_events)
            v["events_rev"] = int(st.ui_events_rev)
        for k, val in (st.ui_hints or {}).items():
            if k not in v:
                v[k] = val
        # Board camera. The paths are configuration, so they are here
        # while the cameras sleep. `on` lasts only as long as the local camera helper keeps pushing.
        v["scoring_devices"] = list(ctx.scoring_devices)
        fresh = ctx.board_camera_on and (time.time() - ctx.board_camera_at) < 10.0
        v["board_camera"] = "on" if fresh else "off"
        return v

    ctx.status_view = _status_view
    from trainer.routes.detect import stamp_dirty as _sd
    # The relayed page is one page of its own: a page open on the board's own network must not
    # release its hold, nor it theirs.
    ctx.stamp_dirty = lambda dirty: _sd(st, bool(dirty), "relay")

    @app.get("/status")
    def status():
        """Current session/game snapshot: mode, player, score state, model + outbox status."""
        return _status_view()

    @app.get("/plugins/ui")
    def plugin_ui_extensions():
        """Same-origin UI add-ons registered by plugins. Not part of /status."""
        exts = []
        for item in getattr(ctx, "ui_extensions", None) or ():
            if not isinstance(item, dict):
                continue
            eid = str(item.get("id") or "").strip()
            script = str(item.get("script") or "").strip()
            if not _UI_ID.match(eid) or not _UI_SCRIPT.match(script) or ".." in script:
                continue
            exts.append({
                "id": eid,
                "label": str(item.get("label") or eid),
                "script": script,
                "default_enabled": bool(item.get("default_enabled", True)),
            })
        return {"extensions": exts}

    @app.post("/local/board-camera")
    async def board_camera_push(request: Request):
        """The local board-camera helper on this Pi says whether the board camera is publishing.

        Loopback only, same shape as POST /caller/pi-status. The trainer does not
        poll that helper; a push older than 10 seconds reads as off.
        """
        host = request.client.host if request.client is not None else None
        if host not in ("127.0.0.1", "::1"):
            raise HTTPException(status_code=403, detail="board-camera is local only")
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=422, detail="board-camera must be json") from None
        if not isinstance(body, dict) or set(body) != {"on"} or not isinstance(body["on"], bool):
            raise HTTPException(status_code=422, detail="board-camera must be {on: bool}")
        ctx.board_camera_on = body["on"]
        ctx.board_camera_at = time.time()
        return Response(status_code=204)

    @app.post("/client/resume")
    def client_resume(req: ClientResume):
        """The UI came back from being hidden/frozen, after `gap_s` of silence.

        Logged rig-side ON PURPOSE: a console line in a tablet browser is invisible to
        us, and this is the signal that tells us whether the silence was the
        OS freezing the tab. It rides the event log, so it lands in feedback packs."""
        _client_seen()
        _elog("client_resume", gap_s=round(float(req.gap_s), 1))
        return {"ok": True}

    @app.post("/client/shown")
    def client_shown(req: ClientShown):
        """The UI has PAINTED a new dart (two animation frames after it rendered it).

        Logged with the RIG's clock, beside the throw's poll_throw (motion_at = the dart arriving,
        landed_at = at rest) and hold, so the decision log holds landing -> visible per dart.
        A fire-and-forget measurement: it never changes state. From the hosted page
        too (the bridge allows exactly this /client route): there the report crossed the internet,
        and `rtt_ms` (its previous round trip, measured on the tablet) lets the analysis place
        the paint at receipt - rtt/2. `relayed`: the opponent's dart
        in an online match, which reached the screen through the hub and never met this board's
        detection — the analysis keeps it apart."""
        _client_seen()
        _elog("client_shown", held_n=req.held_n, rev=req.rev, hosted=req.hosted,
              paint_ms=req.paint_ms, rtt_ms=req.rtt_ms, **({"relayed": True} if req.relayed else {}))
        return {"ok": True}

    @app.get("/debug")
    def debug_page():
        """HTML page that live-refreshes /motion.jpg — the motion-tuning debug view."""
        if monitor is None:
            return JSONResponse({"detail": "no monitor"}, status_code=404)
        return HTMLResponse(
            "<!doctype html><body style='margin:0;background:#000;text-align:center'>"
            "<img id=v style='width:100%;max-width:900px;image-rendering:pixelated'>"
            "<script>setInterval(()=>document.getElementById('v').src='/motion.jpg?'+Date.now(),150)"
            "</script></body>")

    # --- observability: a rig we cannot SSH into has to tell us when it breaks -------------------
    @app.exception_handler(Exception)
    async def _unhandled(request, exc):
        """An unhandled error is written to the decision log and counted, because the board's
        own log may be the only place it can be read. The response is a generic 500.
        """
        import traceback
        tb = traceback.format_exc()
        _elog("error", where=str(request.url.path), exc=repr(exc)[:300], traceback=tb[-2000:])
        if telemetry is not None:
            telemetry.errors += 1
        print("[trainer] UNHANDLED %s on %s\n%s" % (type(exc).__name__, request.url.path, tb),
              flush=True)
        return JSONResponse({"detail": "internal error"}, status_code=500)

    @app.post("/feedback")
    def feedback(req: FeedbackReq, request: Request):
        """"Something's wrong" — from the person at the board, with evidence attached.

        Ships their screen, what the UI was showing, AND the rig's own context (health + the recent
        decision log), so a report arrives as evidence instead of as "it was weird earlier". Goes via
        the outbox: a human typed it, so unlike telemetry it is retried rather than dropped.

        A fresh install has no central configured — `submitter` is then `NullCentral`, whose
        post_feedback() is a no-op that throws the report away. Claiming success there is worse than
        having no button (the person walks away thinking their bug report went somewhere), so detect
        the sentinel and say so plainly instead of queuing nothing and lying about it."""
        from trainer import admins as adm
        adm.require_admin(request, trainer_ctx, "feedback_send")
        text = req.text.strip()
        if not text and not req.quick and not (req.audio_b64 or req.board_mic):
            # Words or an explicit quick snap: an empty Send is a slip, not a report.
            raise HTTPException(status_code=400, detail="say what went wrong, or send a quick snap")
        if not submitter.configured:
            _elog("feedback_no_central", text=req.text[:200], has_screenshot=bool(req.screenshot_b64))
            return {"ok": False, "queued": False, "no_central": True, "report_url": REPORT_URL,
                    "detail": "this board is not connected to ocdarts.com (DT_CENTRAL_URL is empty) — feedback cannot be sent"}
        # Gather each piece of evidence INDEPENDENTLY: one of them failing must not take the others
        # down with it. (It did: on a freshly restarted rig the event log does not exist yet, the
        # read raised FileNotFoundError, and the whole context — health included — was replaced by
        # one error string. The report you most want is the one from a rig that just misbehaved.)
        ctx = {"client": req.client or {}, "recent_events": []}
        try:
            if telemetry is not None:
                ctx["health"] = telemetry.health()
        except Exception as e:
            ctx["health_error"] = str(e)[:200]
        try:
            if os.path.exists(_elog_path):                    # absent until the first event: not an error
                with open(_elog_path) as f:
                    for line in f.readlines()[-60:]:          # the last moments before they complained
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            ctx["recent_events"].append(json.loads(line))
                        except ValueError:
                            continue                          # a half-written line must not lose the rest
        except Exception as e:
            ctx["events_error"] = str(e)[:200]
        try:
            # The board's own view of a match it is in: whose turn it believes it is, what it
            # waits on, its journal position, the bull-off pulls, the outbox. A stuck match
            # is unreadable without it. public_status() carries no seat token.
            port = getattr(trainer_ctx, "match_port", None)
            if port is not None and port.live():
                ctx["online"] = port.public_status()
        except Exception as e:
            ctx["online_error"] = str(e)[:200]
        player = (req.player or st.player or "").strip()
        audio_b64 = _voice_note(req)
        if req.screenshot_b64:
            try:
                shot = base64.b64decode(req.screenshot_b64, validate=True)
            except ValueError:
                shot = b""
            if len(shot) > SHOT_MAX:
                raise HTTPException(status_code=413, detail="screenshot too large")
        entry = feedback_history.add(note=text, player=player, screenshot_b64=req.screenshot_b64,
                                     has_audio=audio_b64 is not None, status="queued")
        ref = entry["ref"]
        ctx["quick"] = bool(req.quick)
        payload = send_consent.clean_report(trainer_ctx, {
            "rig_id": rig_id, "player": player, "ref": ref, "text": text[:8000], "context": ctx})
        if req.screenshot_b64:
            payload["screenshot_b64"] = req.screenshot_b64
        if audio_b64 is not None:
            payload["audio_b64"] = audio_b64
        _elog("feedback", text=req.text[:200], has_screenshot=bool(req.screenshot_b64), ref=ref,
              quick=bool(req.quick), voice=audio_b64 is not None)
        try:
            submitter.post_feedback(payload)
        except Exception as e:
            raise HTTPException(status_code=503, detail="could not queue feedback: %s" % e)
        held = getattr(submitter, "rejected", "") or ""
        if held:
            # Queued, not sent: central refuses this board until its key is fixed. Say so, rather
            # than "sent" (not true yet) or "no central" (there is one; it is the key).
            return {"ok": True, "queued": True, "held": held, "ref": ref,
                    "screenshot": bool(req.screenshot_b64)}
        return {"ok": True, "queued": True, "ref": ref, "screenshot": bool(req.screenshot_b64)}

    @app.get("/telemetry/health")
    def telemetry_health(request: Request):
        """The heartbeat this rig would send — so you can see it without waiting 10 minutes."""
        from trainer import admins as adm
        adm.require_admin(request, trainer_ctx, "telemetry_health")
        if telemetry is None:
            return {"ok": False, "reason": "telemetry not configured (no central)"}
        return telemetry.health()

    @app.get("/")
    def index():
        """Serve the trainer single-page web UI (static index.html)."""
        idx = _STATIC / "index.html"
        if not idx.exists():
            return JSONResponse({"detail": "index.html not built yet"}, status_code=404)
        return FileResponse(idx)

    @app.get("/modes")
    def modes_overview():
        """Human-readable overview of every game mode (linked from the start screen)."""
        page = _STATIC / "modes.html"
        if not page.exists():
            return JSONResponse({"detail": "modes.html missing"}, status_code=404)
        return FileResponse(page)

    @app.get("/changelog")
    def changelog():
        """Player-facing release notes (linked from the app)."""
        page = _STATIC / "changelog.html"
        if not page.exists():
            return JSONResponse({"detail": "changelog.html missing"}, status_code=404)
        return FileResponse(page)

    @app.get("/checkout-chart")
    def checkout_chart():
        """Every checkout and setup the board suggests."""
        page = _STATIC / "checkout-chart.html"
        if not page.exists():
            return JSONResponse({"detail": "checkout-chart.html missing"}, status_code=404)
        return FileResponse(page)

    @app.get("/theme.css")
    def theme_css():
        """Design tokens for all themes — linked by /modes and /changelog; the SPA inlines its own copy."""
        page = _STATIC / "theme.css"
        if not page.exists():
            return JSONResponse({"detail": "theme.css missing"}, status_code=404)
        return FileResponse(page, media_type="text/css")

    @app.get("/fonts.css")
    def fonts_css():
        """Self-hosted faces for the static pages. The SPA inlines its own copy."""
        src = _STATIC / "fonts.css"
        if not src.exists():
            return JSONResponse({"detail": "fonts.css missing"}, status_code=404)
        css = src.read_text(encoding="utf-8").replace('url("./fonts/', 'url("/fonts/')
        return Response(css, media_type="text/css")

    @app.get("/fonts/{name}")
    def font_file(name: str):
        """One board face. Unknown names are refused so the route cannot walk the disk."""
        if name not in _FONT_FILES:
            return JSONResponse({"detail": "unknown font"}, status_code=404)
        page = _FONTS / name
        if not page.exists():
            return JSONResponse({"detail": "font missing"}, status_code=404)
        return FileResponse(page, media_type="font/woff2")
