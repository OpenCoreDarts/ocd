"""Calibration routes: /board-geometry, /calibrate, drift check and orientation
confirm/preview/autodetect - mounted by trainer.server.create_app."""
import contextlib
import functools
import json
import os
import shutil
import tempfile
import time
from typing import Any, NamedTuple, Optional

from fastapi import HTTPException, Request, Response
from fastapi.responses import FileResponse

from calibration.frames import calibration_id, has_calibration
from trainer import admins as adm
from trainer import calib_attempt as attempt
from trainer import orientation_suggest, params
from trainer.pipeline.calib import enough_wires
from trainer.schemas import OrientationReq


def _num(v, default: float) -> float:
    """A gate input as a number. Missing, None or unparseable is `default` — and every caller
    passes a default that FAILS its check, so an incomplete report is rejected, never waved
    through (and never a TypeError halfway through /calibrate, before the rollback)."""
    if v is None:
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _camera_acceptable(c: dict) -> bool:
    """Is one camera's calibration good enough to go live?

    Two independent families of criterion, and the second one is the point:

    * FIT quality — reproj / wire count / no invented correspondences. These come from the
      solver, and reproj in particular is the solver's own objective, so a fit that is
      internally consistent on the WRONG features still scores well.
    * RING placement — of 20 wire crossings per ring, how many actually separate two colours.
      Nothing in the solve optimises this, so it is a genuine held-out check on whether the
      projected rings sit on the metal.

    A calibration went live with cam2 at 10.14 mm — inside the 12.0 mm bar — whose
    triple ring had NINE of 20 crossings sitting inside a bed. Fit criteria alone cannot see that.
    A camera with no ring report is rejected rather than waved through.

    The checks themselves live in `camera_reject_reason` — one source of truth, so the gate and
    the sentence that explains it can never disagree.
    """
    return camera_reject_reason(c) is None


def camera_reject_reason(c: dict) -> dict | None:
    """Why this camera failed the live gate; None if it passes. THE gate (`_camera_acceptable`
    is just `is None` of this).

    A geometrically excellent residual (1.6 mm) was rejected
    because wires were short, and the 422 still said "need reproj ≤ 12 mm and
    all 20 wires". The player asked why 20 wires matter when there are three
    cameras. Each camera solves its own homography; the other two cannot fill
    in this camera's missing spokes. This function names the failing check so
    the pane can say that, instead of the generic line.

    Missing / None fields fail closed (see `_num`): no reproj reads as huge, no wire count as
    zero, an unknown interpolated count as too many, no flip count as zero.
    """
    cam = c.get("cam")
    if not c.get("ok"):
        return {"cam": cam, "code": c.get("code") or "solver_failed",
                "text": (c.get("error") or "this camera's solver failed")}
    reproj = c.get("reproj_mm")
    if _num(reproj, 1e9) > params._CAL_MAX_REPROJ_MM:
        return {"cam": cam, "code": "reproj",
                "text": ("reproj %s mm is over the %s mm bar — the fit itself is "
                         "wrong, not just incomplete"
                         % (reproj, params._CAL_MAX_REPROJ_MM))}
    wires = int(_num(c.get("wires"), 0))
    if not enough_wires(wires, c.get("rings_gate"), c.get("wire_colors")):
        return {"cam": cam, "code": "wires",
                "text": ("reproj %smm is fine, but this camera only saw %d of %d "
                         "wires%s. The other cameras cannot fill those in — each "
                         "camera solves its own view, and missing spokes leave "
                         "the unseen half free to warp. Pull anything crossing "
                         "the spider (dart, cable, bracket) and retry."
                         % (reproj, wires, params._CAL_MIN_WIRES, _unconfirmed(c, wires)))}
    if _num(c.get("interp"), 99) > params._CAL_MAX_INTERP:
        return {"cam": cam, "code": "interp",
                "text": ("reproj %smm looks fine, but the solver invented %s "
                         "wire(s) it could not see — that is a guessed "
                         "correspondence, not a measurement"
                         % (reproj, c.get("interp", "an unknown number of")))}
    rings = c.get("rings_gate")
    if not isinstance(rings, dict) or not rings:
        return {"cam": cam, "code": "no_ring_report",
                "text": "no ring-placement report — cannot confirm the rings sit on the metal"}
    for name in ("triple_outer", "double_outer"):
        r = rings.get(name)
        label = name.split("_")[0]
        if not isinstance(r, dict):
            return {"cam": cam, "code": "no_ring_report",
                    "text": "missing %s ring report" % label}
        # Strong-majority geometric confirmation: enough crossings separate two colours.
        flips = int(_num(r.get("flips"), 0))
        if flips < params._CAL_MIN_RING_FLIPS:
            return {"cam": cam, "code": "ring_flips",
                    "text": ("%s ring only confirmed %d/20 crossings on the metal "
                             "(need %d) — the projected ring is off the spider, "
                             "not a missing-wire problem"
                             % (label, flips, params._CAL_MIN_RING_FLIPS))}
        # A crossing sitting confidently inside a coloured bed = the ring clipped the double there.
        # Unreadable white/black crossings abstain (see _CAL_MAX_COLORED_SAME); older reports
        # without the field fall back to raw "same", which is stricter, not looser.
        colored_same = r.get("colored_same", r.get("same"))
        if int(_num(colored_same, 1e9)) > params._CAL_MAX_COLORED_SAME:
            return {"cam": cam, "code": "ring_in_bed",
                    "text": ("%s ring sits inside a coloured bed at %s crossing(s) "
                             "— off the metal, even if reproj looks fine"
                             % (label, colored_same))}
    return None


def _unconfirmed(c: dict, wires: int) -> str:
    """Why the rest of the picture did not make up for the missing wires, for the log and the 422 body."""
    if wires < params._CAL_MIN_WIRES_CONFIRMED:
        return ""
    colors = c.get("wire_colors") or {}
    return ", and the rest does not confirm it (rings: %s; wire colours: triple %s/20 double %s/20; need %d)" % (
        _ring_summary(c), colors.get("triple", "?"), colors.get("double", "?"), params._CAL_CONFIRM_FLIPS)


def _ring_summary(c: dict) -> str:
    """'triple 19/20 double 17/20 (3 unreadable)' for the log and the 422 body. Reports flips
    (crossings that confirm the ring is on the metal) and, when present, how many non-flips sit
    inside a coloured bed vs are merely unreadable — the distinction the gate turns on."""
    rings = c.get("rings_gate")
    if not isinstance(rings, dict) or not rings:
        return "no ring report"
    out = []
    for name in ("triple_outer", "double_outer"):
        r = rings.get(name) or {}
        flips = r.get("flips", "?")
        s = "%s %s/20" % (name.split("_")[0], flips)
        cs = r.get("colored_same")
        if cs:
            s += " (%d in a bed)" % int(cs)
        out.append(s)
    return " ".join(out)


def _asked_k(request: Request, cam: int, current) -> int:
    """The rotation the page asks to see for this camera (?k0=, ?k1=, ...), else the current one."""
    asked = request.query_params.get("k%d" % cam)
    try:
        return int(current if asked is None else asked)
    except ValueError:
        raise HTTPException(status_code=422, detail="k%d is not a number" % cam) from None


def _require_empty_board(st) -> None:
    """409 unless the board is empty and nothing is pending — every route that captures the
    board for geometry, or changes the geometry, needs it. Re-calibrating against a dart-occluded
    board corrupts ring/wire detection; confirming a new orientation mid-visit relabels every
    sector under darts already in the board."""
    if st.game is not None and not st.game.is_over and st.throw_in_visit > 0:
        raise HTTPException(status_code=409,
                            detail="board not empty (visit in progress) — pull darts first")
    if st.pending is not None:
        raise HTTPException(status_code=409, detail="a throw is pending — finish it first")


def _recompute_calibration_id(st, root, cams, where, elog) -> None:
    """Every throw is stamped with st.calibration_id, so after a geometry write it must
    describe the NEW calibration. If it cannot be computed, the old id would quietly stamp
    throws with a calibration they were not captured under — so it becomes None (the
    'calibration unknown' state startup also uses) and the failure is logged.

    The same holds when a camera's calibration.json is missing: the old id no longer describes
    the geometry on disk, and an 'unknown' throw is kept apart by training (reclassify's legacy
    rounds, field_replay's skip) while a wrongly-stamped one is silently trained on — pick whatever yields better-qualified training data."""
    if not has_calibration(root, cams):
        if st.calibration_id is not None:
            st.calibration_id = None
            elog("error", where="calibration_id_" + where, err="calibration incomplete on disk")
            print("[trainer] calibration incomplete after %s -- new throws are stamped 'unknown' "
                  "until every camera is calibrated" % where, flush=True)
        return
    try:
        st.calibration_id = calibration_id(root, cams)
    except Exception as e:
        st.calibration_id = None
        elog("error", where="calibration_id_" + where, err=str(e))
        print("[trainer] could not recompute the calibration id after %s (%s) -- new throws "
              "are stamped 'unknown' until it is fixed" % (where, e), flush=True)


def sync_calibration(ctx, where: str) -> None:
    """After a calibration write (or at startup): recompute st.calibration_id, then post every
    camera's JSON to central under that id, so central always holds a calibration before any
    throw stamped with it. Recompute always happens; the post only with a configured central
    (NullCentral is `configured=False`) and a known id. Never raises — best-effort upload."""
    _recompute_calibration_id(ctx.st, ctx.cal_root, ctx.cams, where, ctx.elog)
    _announce_calibration(ctx, where)


def _announce_calibration(ctx, where: str) -> None:
    """Everything that goes by st.calibration_id, once it is right."""
    st, root = ctx.st, ctx.cal_root
    # a new calibration clears the moved-camera alarms at once (0.11.45), not at the next round
    from trainer import camera_fit
    camera_fit.on_calibration(st.calibration_id)
    submitter = ctx.submitter
    if submitter is None or not getattr(submitter, "configured", False):
        return
    if st.calibration_id is None or not has_calibration(root, ctx.cams):
        return
    try:
        cams = {}
        for n in ctx.cams:
            with open(os.path.join(root, "cam%d" % n, "calibration.json")) as f:
                cams[str(n)] = json.load(f)
        submitter.post_calibration({"rig_id": ctx.rig_id, "calibration_id": st.calibration_id,
                                    "cams": cams})
    except Exception as e:
        ctx.elog("error", where="calibration_enqueue_" + where, err=str(e))
        print("[trainer] %s calibration enqueue non-fatal: %s" % (where, e), flush=True)


def _serve_calibration(ctx, where: str) -> bool:
    """After a calibration write: the live homographies and st.calibration_id change together, no dart is
    decided in between (it would be scored on one calibration and stamped with the other). Then the model
    a board without a calibration could not load, the composite (fix B), and central.
    Returns whether a model scores on the new geometry."""
    st = ctx.st
    reloaded = failed = False
    with st.scoring_lock:
        if hasattr(st.throw_source, "reload"):
            try:
                st.throw_source.reload()
                reloaded = True
            except Exception as e:
                failed = True
                ctx.elog("error", where=where + "_reload", err=str(e))
                print("[trainer] %s reload failed: %s" % (where, e), flush=True)
        _recompute_calibration_id(st, ctx.cal_root, ctx.cams, where, ctx.elog)
        if failed:
            st.calibration_id = None     # it scores on the old geometry, the files hold the new one: unknown
    if has_calibration(ctx.cal_root, ctx.cams):
        reloaded = ctx.first_calibration() or reloaded
    ctx.wire_composite()
    _announce_calibration(ctx, where)
    return reloaded


# ---- POST /calibrate, one step per function -------------------------------------------------

def _gate_limits() -> dict:
    return {"max_reproj_mm": params._CAL_MAX_REPROJ_MM,
            "min_wires": params._CAL_MIN_WIRES,
            "max_interp": params._CAL_MAX_INTERP,
            "min_ring_flips": params._CAL_MIN_RING_FLIPS,
            "max_colored_same": params._CAL_MAX_COLORED_SAME}


def _snapshot_calibration(out_root) -> Optional[str]:
    """Copy the live calibration aside before an accepted one replaces it: one rolling .prev, so the step
    back always exists."""
    if not os.path.isdir(out_root):
        return None
    backup = str(out_root).rstrip("/") + ".prev"
    shutil.rmtree(backup, ignore_errors=True)
    shutil.copytree(out_root, backup)
    return backup


def _failure_report(cam, error, code=None, wires=None) -> dict:
    """The report of a camera the solver has no answer for."""
    rep = {"cam": cam, "ok": False, "error": error}
    if code:
        rep["code"] = code
    if wires is not None:
        rep["wires"] = wires
    return rep


def _with_hint(rep, frame) -> dict:
    hint = attempt.picture_hint(attempt.picture_facts(frame))
    if hint:
        rep["hint"] = hint
    return rep


def _with_picture_facts(rep, frame) -> dict:
    """What is plainly wrong with a failed camera's picture, and the numbers behind it: they are all somebody who
    helps gets to see when the picture stays on the board."""
    import cv2
    from calibration.rings import ring_diagnostics
    return {**_with_hint(rep, frame), "diag": {**attempt.picture_facts(frame),
                                               **ring_diagnostics(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))}}


#: The pictures a camera can show, the most telling first: the solved board, else what the camera saw, then what the
#: solver found in it.
OVERLAYS = ("stage3_blueprint", "stage0_picture", "stage2_wires", "stage1_rings")


class _Try(NamedTuple):
    """What one picture of one camera gave, in its own folder: calibration.json and the pictures of the solve."""
    report: dict
    folder: str
    frame: Any          # BGR

    @property
    def passes(self) -> bool:
        return _camera_acceptable(self.report)

    @property
    def rank(self) -> tuple:
        """How close it came. Between tries that all fail, the page hears about the closest."""
        return self.passes, bool(self.report.get("ok")), int(_num(self.report.get("wires"), 0))


def _solve_cameras(solve, frames, cams, work, overlay_root, done, live, more) -> list:
    """Solve every camera into `work` and report on each: what the gate, the log and the 422 read.

    A camera whose picture does not pass gets more chances, all by the same rule, until one passes: its result of an
    earlier attempt (`done`) and the picture the live view called good (`live`), while its picture shows that nothing
    has moved since; then further pictures from `more()`. A camera that passes is added to `done`."""
    until = time.monotonic() + params.CAL_PICTURES_S
    folder = functools.partial(tempfile.mkdtemp, dir=work)
    best = {cam: _first_try(solve, cam, frames.get(cam), folder, done.get(cam), live) for cam in cams}
    taken = 1
    while taken < params.CAL_PICTURES and time.monotonic() < until:
        missing = [cam for cam in cams if best[cam].frame is not None and not best[cam].passes]
        if not missing:
            break
        frames = more(taken)
        taken += 1
        for cam in missing:
            if frames.get(cam) is not None:
                best[cam] = max(best[cam], _try(solve, cam, frames[cam], folder()), key=lambda t: t.rank)
                best[cam].report["pictures"] = taken
    return [_settle(cam, best[cam], work, overlay_root, done) for cam in cams]


def _try(solve, cam, frame, folder) -> _Try:
    import cv2
    from calibration.io_util import save_overlay
    img_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)   # detection expects RGB; frames are BGR
    try:
        res = solve(img_rgb, cam, out_root=folder, overlay_root=folder)
        rep = {
            "cam": cam, "ok": True,
            "reproj_mm": round(res["reproj_error_mm"], 1),
            "wires": res["wires"]["n_detected"],
            "interp": res["wires"].get("n_interpolated", 0),
            "orientation_resolved": res["orientation"]["resolved"],
            # held-out placement check — see _camera_acceptable
            "rings_gate": res.get("rings_gate"),
            "wire_colors": res.get("wire_colors"),
            "ring_fit": _ring_fit(frame, folder, cam),
        }
    except Exception as e:
        rep = _failure_report(cam, str(e), getattr(e, "code", None), getattr(e, "wires", None))
        save_overlay(cam, "stage0_picture", frame, is_bgr=True, root=folder)
    return _Try(rep, folder, frame)


def _first_try(solve, cam, frame, folder, earlier, live) -> _Try:
    """This press's own picture, else what is known from before about a camera that has not moved since."""
    if frame is None:
        return _Try(_failure_report(cam, "no frames", "no_picture"), folder(), None)
    fresh = _try(solve, cam, frame, folder())
    if fresh.passes:
        return fresh
    kept = _keep(earlier, cam, frame, folder())
    if kept is not None:
        return kept
    seen = live.pop(cam, None)
    if seen is not None:
        shown = _try(solve, cam, seen, folder())
        found = attempt.remember(shown.folder, cam, shown.report, seen) if shown.passes else None
        if found is not None and attempt.unmoved(found.picture, attempt.grey(frame), found.H):
            shown.report["from_live"] = True
            return shown
    return fresh


def _keep(earlier, cam, frame, folder) -> Optional[_Try]:
    """The earlier result of a camera whose fresh one does not pass, when it still describes this picture."""
    if earlier is None or not attempt.unmoved(earlier.picture, attempt.grey(frame), earlier.H):
        return None
    import cv2
    from calibration.align_blueprint import project_model_overlay
    from calibration.io_util import save_overlay
    os.makedirs(os.path.dirname(attempt.cal_path(folder, cam)), exist_ok=True)
    with open(attempt.cal_path(folder, cam), "w") as f:
        f.write(earlier.calibration)
    save_overlay(cam, "stage3_blueprint", project_model_overlay(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB), earlier.H),
                 root=folder)
    return _Try({**earlier.report, "kept": True, "ring_fit": _ring_fit(frame, folder, cam)}, folder, frame)


def _settle(cam, best: _Try, work, overlay_root, done) -> dict:
    """The camera's final report, its calibration in `work` and its pictures where the page looks for them."""
    shots = os.path.join(overlay_root, "cam%d" % cam)
    shutil.rmtree(shots, ignore_errors=True)       # never the picture of an earlier attempt
    made = os.path.join(best.folder, "cam%d" % cam)
    if os.path.isdir(os.path.join(made, "overlays")):
        shutil.copytree(os.path.join(made, "overlays"), os.path.join(shots, "overlays"))
    rep = best.report
    if best.passes:
        if os.path.isfile(attempt.cal_path(best.folder, cam)):      # without it attempt.install refuses the attempt
            os.makedirs(os.path.dirname(attempt.cal_path(work, cam)), exist_ok=True)
            shutil.copyfile(attempt.cal_path(best.folder, cam), attempt.cal_path(work, cam))
        if not rep.get("kept"):
            fresh = attempt.remember(work, cam, rep, best.frame)
            if fresh is not None:
                done[cam] = fresh
    elif best.frame is not None:
        rep = _with_picture_facts(rep, best.frame)
    rep["overlays"] = [n for n in OVERLAYS if os.path.isfile(os.path.join(shots, "overlays", n + ".png"))]
    return rep


def _ring_fit(frame, out_root, cam):
    """Share of the projected rings on the board's coloured bands (model.ring_fit); None if it cannot be
    measured: slim images ship no model.ring_fit, and an unmeasured fit must never read as a good one."""
    try:
        import numpy as np
        from calibration.frames import composed, undistort_spec
        from model.ring_fit import score_camera
        s = score_camera([frame], np.asarray(composed(str(out_root), cam), float), undistort_spec(str(out_root), cam))
        return None if s != s else round(s, 3)
    except Exception as e:
        print("[trainer] ring fit unavailable for cam%s: %s" % (cam, type(e).__name__), flush=True)
        return None


def fit_clean(cams_report) -> bool:
    """Nothing to look at on the result page: the UI may go straight on to confirming orientation."""
    from model.ring_fit import BROKEN_BELOW
    return bool(cams_report) and all(
        c.get("ok") and not c.get("interp") and c.get("ring_fit") is not None and c["ring_fit"] >= BROKEN_BELOW
        for c in cams_report)


def _safe_fit_clean(cams_report) -> bool:
    try:
        return fit_clean(cams_report)
    except ImportError:
        return False


def _log_gate(elog, accept, cams_report, limits) -> None:
    """Log the per-camera numbers. They used to exist ONLY in the 422 body, so once the player
    closed the pane nothing was recoverable — diagnosing a player's rig meant pulling their overlay
    PNGs and measuring them by hand. Now a rejection is answerable from the log."""
    elog("calibrate", accept=accept, cams=cams_report, limits=limits)
    for c in cams_report:
        print("[trainer] calibrate cam%s ok=%s reproj=%s wires=%s interp=%s rings=[%s] -> %s"
              % (c.get("cam"), c.get("ok"), c.get("reproj_mm"), c.get("wires"),
                 c.get("interp"), _ring_summary(c),
                 "accept" if _camera_acceptable(c) else "REJECT"), flush=True)


def _reject_detail(had_previous, cams_report, limits) -> dict:
    """The 422 body the calibrate pane reads. Attaches each failing camera's `why`. `had_previous`: the board has a
    calibration and goes on with it; without one it cannot score yet."""
    bad = [c for c in cams_report if not _camera_acceptable(c)]
    for c in cams_report:
        why = camera_reject_reason(c)
        if why is not None:
            c["why"] = why
    which = "; ".join(
        "cam%s: %s" % (c.get("cam"),
                       (c.get("why") or {}).get("text")
                       or c.get("error")
                       or "reproj %smm, %s" % (c.get("reproj_mm"), _ring_summary(c)))
        for c in bad)
    return {
        "error": "calibration rejected — %s. %s" % (
            "kept the previous calibration" if had_previous else "this board has no calibration yet", which),
        "had_previous": had_previous,
        # NB "max_interpolated" (not the log's "max_interp") — this key is part of the
        # 422 contract the UI reads; renaming it silently breaks the pane.
        "limits": {**limits, "max_interpolated": params._CAL_MAX_INTERP},
        "cams": cams_report}


@contextlib.contextmanager
def writing_calibration(ctx):
    """One at a time: a second press, an orientation confirmed or a backup restored meanwhile is refused.
    The short wait is for a model that is just coming in (ctx.maybe_swap_model)."""
    if not ctx.calibration_lock.acquire(timeout=1.0):
        raise HTTPException(status_code=409, detail="A calibration is running. Wait until it is done.")
    try:
        yield
    finally:
        ctx.calibration_lock.release()


def mount(app, ctx, pipe):
    st = ctx.st
    monitor = ctx.monitor
    stage = ctx.stage
    calibrate_capture, cams = ctx.calibrate_capture, ctx.cams
    _calib_cache = ctx.calib_cache
    _done_cams: dict[int, attempt.Done] = {}      # cameras that passed in an attempt another camera failed
    _live_good: dict[int, Any] = {}               # the last picture the live view called good, per camera
    _elog = ctx.elog
    _orientation_unconfirmed = pipe.orientation_unconfirmed
    _drift_check_and_store = pipe.drift_check_and_store

    @app.get("/board-geometry")
    def board_geometry():
        """Return the dartboard geometry (ring radii + sector angles, in mm) the UI draws, plus the
        radius beyond which a tap is a label only (the model's input extent): the UI says so."""
        from trainer.pipeline.score import board_geometry_view
        return board_geometry_view(ctx.st)

    def _awake(fn):
        """Camera standby: a calibration request wakes sleeping cameras, waits for them, and
        holds them awake while it runs (the timer cannot fire, the cameras button is refused)."""
        @functools.wraps(fn)
        def wrapped(*a, **k):
            with pipe.cameras_busy("calibrating"):
                return fn(*a, **k)
        return wrapped

    @app.get("/calibrate/live/{cam}.jpg")
    @_awake
    def calibrate_live(cam: int):
        """Live view of ONE camera with the CURRENT solve drawn on it — the fix loop after a
        rejection. detect_rings/wires + the blueprint run on the latest frame; when it locks, the
        rings are drawn on the metal and `x-cal-ok: 1` with the reproj + ring counts in headers.
        When it does not lock (a badly-aimed or dark camera) the RAW frame is returned instead, so
        the player can still see what the camera sees while moving it — never a blank feed.

        Heavier than /camera/{cam}.jpg (it solves per call). Safe because it is only polled while
        the player is on the calibrate pane on an idle board, and the pane waits for each image
        before requesting the next, so it self-throttles to whatever the Pi can manage.
        """
        if monitor is None:
            raise HTTPException(status_code=404, detail="no monitor")
        fr = monitor.latest(cam) if hasattr(monitor, "latest") else {}
        f = fr.get(cam)
        if f is None:
            raise HTTPException(status_code=503, detail="no frame from cam%d yet" % cam)
        import cv2
        rgb = cv2.cvtColor(f, cv2.COLOR_BGR2RGB)
        vis = f                                  # BGR fallback = the raw frame
        hdr = {"Cache-Control": "no-store", "x-cal-ok": "0",
               "x-cal-reproj-mm": "", "x-cal-rings": "",
               "x-cal-why": "", "x-cal-hint": "", "x-cal-wires": ""}
        # overlays to the ramdisk (never the pinned data dir); a live view must not mutate the SD.
        live_ovl = os.path.join(stage, "calib-live")
        try:
            from calibration.align_blueprint import align_blueprint, project_model_overlay
            from calibration.wire_color_check import check_homography_colors, ring_gate_summary, wire_color_flips
            bp = align_blueprint(rgb, cam=cam, try_pnp=False, overlay_root=live_ovl)
            if bp.get("ok"):
                colors = check_homography_colors(bp["work_image"], bp["H"])
                cam_report = {
                    "cam": cam, "ok": True, "reproj_mm": round(bp["reproj_mm"], 1),
                    "wires": bp.get("n_wires", 0), "interp": 0,
                    "rings_gate": ring_gate_summary(colors.get("rings") or {}),
                    "wire_colors": wire_color_flips(colors.get("radial") or {}),
                }
                passes = _camera_acceptable(cam_report)
                if passes:
                    _live_good[cam] = f              # counts on the next press on Calibrate
                vis = cv2.cvtColor(project_model_overlay(bp["work_image"], bp["H"]),
                                   cv2.COLOR_RGB2BGR)
                hdr["x-cal-ok"] = "1" if passes else "0"
                hdr["x-cal-reproj-mm"] = "%.1f" % bp["reproj_mm"]
                hdr["x-cal-rings"] = _ring_summary(cam_report)
            else:
                cam_report = _failure_report(cam, str(bp.get("why")), bp.get("code"), bp.get("n_wires"))
            why = camera_reject_reason(cam_report)
            if why is not None:
                hdr["x-cal-why"] = why["code"]
                hdr["x-cal-hint"] = _with_hint(cam_report, f).get("hint", "")
            hdr["x-cal-wires"] = str(cam_report.get("wires", ""))
        except Exception as e:                   # the live view must never 500 mid-adjustment
            print("[trainer] calibrate live cam%s solve failed: %s" % (cam, e), flush=True)
        ok, buf = cv2.imencode(".jpg", vis, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
        if not ok:
            raise HTTPException(status_code=500, detail="encode failed")
        return Response(content=buf.tobytes(), media_type="image/jpeg", headers=hdr)

    @app.get("/calibrate/overlay/{cam}/{stage_name}")
    def calibrate_overlay(cam: int, stage_name: str):
        """The per-camera calibration overlay: the solved board (stage3), what that camera saw (stage0), and
        the rings (stage1) or wires (stage2) found in it.

        These have been written on EVERY calibrate — including failures — since autocalibrate
        existed, straight to the ramdisk, and then discarded unseen. A rejected calibration told the
        player "cam2 reproj 14.4mm" and nothing else, so there was no way to tell a defocused
        lens from a bracket across the board from a black frame. Without the overlay the
        player cannot tell those cases apart.

        Ramdisk-backed and overwritten by the next attempt — this is a diagnostic view of the last
        run, never a stored artefact.
        """
        if stage_name not in OVERLAYS:
            raise HTTPException(status_code=404, detail="unknown overlay")
        p = os.path.join(stage, "calib-overlays", "cam%d" % cam, "overlays", stage_name + ".png")
        if not os.path.isfile(p):
            raise HTTPException(status_code=404, detail="no overlay — run a calibration first")
        return FileResponse(p, media_type="image/png",
                            headers={"Cache-Control": "no-store"})

    @app.post("/calibrate")
    def calibrate(request: Request):
        """On-demand board re-calibration: grab+average
        empty-board frames per camera, re-derive each camera's board-plane homography, write
        the new calibration.json where the model reads, then reload the live homographies.

        Only valid on an EMPTY board: if a game is mid-visit (darts already thrown) the board
        isn't empty, so we refuse — re-calibrating against a dart-occluded board would corrupt
        the ring/wire detection."""
        adm.require_admin(request, ctx, "calibrate")
        with writing_calibration(ctx), pipe.cameras_busy("calibrating"):
            return _calibrate_awake()

    def _more_pictures(n: int) -> dict:
        """The n-th further picture of the same empty board. Single pictures and averaged ones take turns: where one
        kind misses a wire by a hair, the other often has it."""
        if n % 2 and ctx.calibrate_single is not None:
            return ctx.calibrate_single()
        return calibrate_capture()

    def _calibrate_awake():
        _require_empty_board(st)
        from calibration.autocalibrate import calibrate_camera_from_image
        # never default to the source data/cal or bundled read-only; use writable
        out_root = ctx.cal_root
        had_previous = has_calibration(out_root, cams)
        if monitor is not None:
            monitor.suppress(2.0)               # the hand leaving won't fire a throw
        frames = calibrate_capture()            # {cam: BGR uint8 mean}
        os.makedirs(stage, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="calib-", dir=stage) as work:
            cams_report = _solve_cameras(
                calibrate_camera_from_image, frames, cams, work,
                os.path.join(stage, "calib-overlays"),   # debug only: ramdisk, not the SD
                _done_cams, _live_good, _more_pictures)

            # quality gate: a poor fit (high reproj / too few wires / any interpolated wire) must NOT
            # replace a working calibration, and must not become a board's first one either: such a board
            # has no history to disagree with it. One camera that does not pass refuses the whole attempt.
            accept = bool(cams_report) and all(_camera_acceptable(c) for c in cams_report)
            limits = _gate_limits()
            _log_gate(_elog, accept, cams_report, limits)
            if not accept:
                raise HTTPException(status_code=422, detail=_reject_detail(had_previous, cams_report, limits))
            backup = _snapshot_calibration(out_root)
            orientation_suggest.keep_confirmed(out_root, cams)
            _calib_cache.pop("suggested", None)
            attempt.install(work, out_root, cams)
        _done_cams.clear()
        _live_good.clear()

        reloaded = _serve_calibration(ctx, "calibration")
        if st.game is None or st.game.is_over:
            # The empty board as a camera saw it before it was moved: the next game would find its
            # empty board "not empty" and wait for a pull. That game takes a new picture.
            st.empty_anchor = None
        st.drift = None                  # the frame just changed — any prior drift reading is void
        # The solve just overwrote the human-confirmed orientation with an auto-detected one.
        # Until it is re-confirmed the board scores a whole sector off — say so, loudly.
        unconf = _orientation_unconfirmed()
        if unconf:
            print("[trainer] ** CONFIRM BOARD ORIENTATION ** — /calibrate reset it to autodetect on "
                  "cam%s; scoring is a sector off until you confirm it in the UI"
                  % ",".join(str(c) for c in unconf), flush=True)
        return {"ok": True, "reloaded": reloaded, "cams": cams_report, "backup": backup,
                "calibration_id": st.calibration_id,
                "orientation_confirmed": not unconf,
                "fit_clean": _safe_fit_clean(cams_report),
                "next": ("find the 20 now: calibrating starts it from a guess, "
                         "and until you confirm it every score can be a whole field off"
                         if unconf else "")}

    @app.post("/calibrate/drift")
    def calibrate_drift(request: Request):
        """Check whether the live board still matches the calibration in use (empty board needed).

        A calibration check: on a PIN board an admin approves it before the empty-board
        check and before the cameras wake. The startup check calls drift_check directly."""
        adm.require_admin(request, ctx, "calibrate")
        with pipe.cameras_busy("calibrating"):
            _require_empty_board(st)
            return _drift_check_and_store()

    @app.post("/calibrate/verify")
    def calibrate_verify(request: Request):
        """Named-landmark check: re-detect bull + wire∩ring on a live empty board, map
        through the *shipped* composed H, score vs the rigid board model, and compare
        cams. Stronger than drift (which only reports angular frame delta) and stronger
        than overlay vibes — still not a stuck-dart ground truth.

        Empty board required (same gate as /calibrate/drift). Does not write calibration.
        A calibration check: on a PIN board an admin approves it before the empty-board
        check, before the cameras wake, and before a capture.
        """
        adm.require_admin(request, ctx, "calibrate")
        with pipe.cameras_busy("calibrating"):
            return _calibrate_verify_awake()

    def _calibrate_verify_awake():
        _require_empty_board(st)
        root = ctx.cal_root
        if not has_calibration(root, cams):
            raise HTTPException(status_code=404,
                                detail="no calibration on this rig yet — run Calibrate first")
        if monitor is not None:
            monitor.suppress(2.0)
        frames = calibrate_capture()
        from calibration.landmarks import verify_calibration
        report = verify_calibration(root, frames, cams=cams)
        _elog("calibrate_verify",
              verdict=report.get("verdict"),
              calibration_id=report.get("calibration_id"),
              summary=report.get("summary"))
        return report

    app.state.drift_check = _drift_check_and_store   # __main__ runs one at startup (board is empty)

    @app.post("/calibrate/orientation")
    def set_orientation(req: OrientationReq, request: Request):
        """Confirm/adjust the board orientation per camera: store the confirmed sector-rotation k
        (which spoke is the 20) into each camera's calibration.json (orientation.source='confirmed')
        and hot-reload. The autodetect only proposes; this human-confirmed value is authoritative and
        is what load_homographies() uses, so it retires the global OFF for this rig."""
        adm.require_admin(request, ctx, "calibrate_orientation")
        with writing_calibration(ctx), pipe.cameras_busy("calibrating"):
            return _set_orientation_awake(req)

    def _set_orientation_awake(req: OrientationReq):
        # Same guard as /calibrate and /calibrate/drift: this is a geometry change.
        # Confirming a new k mid-visit relabels every sector under darts already in
        # the board — the loudest possible scoring discontinuity.
        _require_empty_board(st)
        cal_root = ctx.cal_root
        pending = []
        for cam, k in req.cams.items():
            p = os.path.join(cal_root, "cam%d" % int(cam), "calibration.json")
            if not os.path.exists(p):
                raise HTTPException(status_code=404, detail="no calibration for cam%s" % cam)
            try:
                with open(p) as f:
                    cal = json.loads(f.read())
            except (OSError, ValueError):
                raise HTTPException(status_code=422,
                                    detail="calibration for cam%s cannot be read" % cam)
            if not isinstance(cal, dict):
                raise HTTPException(status_code=422,
                                    detail="calibration for cam%s cannot be read" % cam)
            pending.append((int(cam), int(k) % 20, p, cal))
        applied = {}
        for cam, k, p, cal in pending:
            cal["orientation"] = {**(cal.get("orientation") or {}),
                                  "k": k, "source": "confirmed", "resolved": True}
            os.replace(attempt.write_beside(p, json.dumps(cal, indent=2)), p)
            applied[cam] = k
        _elog("orientation", applied=applied, suggested=_calib_cache.get("suggested"))
        reloaded = _serve_calibration(ctx, "orientation")      # a geometry change too
        return {"ok": True, "applied": applied, "reloaded": reloaded,
                "calibration_id": st.calibration_id,
                "orientation_confirmed": not _orientation_unconfirmed()}

    @app.get("/calibrate/orientation/preview")
    @_awake
    def orientation_preview(request: Request, fresh: int = 0):
        """Per-camera empty board warped to the canonical top-down frame, at each cam's current
        orientation k — or an overridden k via ?k<camera>= for the live rotate-preview. The captured
        frames are cached so a turn re-warps instantly without re-grabbing the cameras (?fresh=1 recaptures).
        The UI overlays a FIXED numbering ring (20 at top); the player rotates each board until its
        sectors sit under the numbers, then Confirm POSTs the chosen k."""
        import base64

        import cv2
        import numpy as np
        from calibration.canonical import warp_camera_to_canonical
        from calibration.orientation import apply_rotation
        from calibration.frames import unconfirmed_k
        EXTENT, SIZE = 236.0, 560     # far wider than the model's 178 mm: the whole printed number ring shows
        cal_root = ctx.cal_root
        if fresh or not _calib_cache.get("frames"):
            _calib_cache["frames"] = calibrate_capture()
        frames = _calib_cache["frames"]
        shown = {}
        for cam in cams:
            f = frames.get(cam)
            if f is None:
                continue
            cal = json.loads(open(os.path.join(cal_root, "cam%d" % cam, "calibration.json")).read())
            raw = np.array(cal["homography"], float).reshape(3, 3)
            ori = cal.get("orientation") or {}
            cur = ori["k"] if ori.get("source") == "confirmed" and ori.get("k") is not None else unconfirmed_k(cam)
            k = _asked_k(request, cam, cur) % 20
            ud = cal.get("undistort") if (cal.get("pixel_space") or "raw") == "undistorted" else None
            w = warp_camera_to_canonical(f, apply_rotation(raw, k), extent_mm=EXTENT, size_px=SIZE,
                                         undistort_spec=ud)
            ok, buf = cv2.imencode(".jpg", w)
            shown[cam] = {"k": k, "jpeg_b64": base64.b64encode(buf.tobytes()).decode() if ok else None}
        return {"cams": shown, "extent_mm": EXTENT, "size_px": SIZE}

    @app.post("/calibrate/orientation/autodetect")
    def orientation_autodetect(request: Request):
        """Where the 20 is, per camera, as far as the board can tell by itself (trainer.orientation_suggest): the page
        starts there, and the player confirms. A camera without an answer is missing from `proposed`."""
        adm.require_admin(request, ctx, "calibrate_orientation")
        with pipe.cameras_busy("calibrating"):
            _calib_cache["frames"] = calibrate_capture()      # fresh, shared with the preview
            found = orientation_suggest.suggest(_calib_cache["frames"], ctx.cal_root, cams)
        _calib_cache["suggested"] = found
        _elog("orientation_suggested", cams=found)
        return {"proposed": found}
