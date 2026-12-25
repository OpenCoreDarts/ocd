"""Run the dart training-game server. Usage:
    # Local / offline-only (default — no throws or images leave the board):
    python3 -m trainer --out-dir ~/trainer-data --port 8788 --player player

    # Optional: connect to a central service (enables throw uploads, Global leaderboards,
    # and OTA model updates; self-enrolls a rig token on first start):
    python3 -m trainer --out-dir ~/trainer-data --central-url https://ocdarts.com/dataset

    # Hand-provisioned rig token: pass DT_CENTRAL_TOKEN in the environment, never
    # --central-token on the command line (argv is visible in the process list).

Without --central-url (or without any resolvable token) it runs 100% local-only (no highscore
or throw upload). See _resolve_central_token for the --central-token / $DT_CENTRAL_TOKEN /
.central-token / open-enroll precedence.
"""
from __future__ import annotations

import argparse
import atexit
import faulthandler
import hashlib
import hmac
import os
import signal
import threading
import time

# Before cv2 is imported: OpenCV reads this cap at import time.
os.environ.setdefault("OPENCV_IO_MAX_IMAGE_PIXELS", "50000000")

import uvicorn

from trainer import capture
from trainer.backup import RESTORED_RIG_ID
from trainer.central_client import AlreadyEnrolled, CentralClient, Submitter
from trainer.outbox import Outbox
from trainer.params import env_flag, env_num
from trainer.routes.calibrate import sync_calibration
from trainer.server import create_app
from trainer.throw_source import ManualThrowSource, ModelThrowSource


def rig_id_is_auto(val: str) -> bool:
    """True when the configured value asks for a derived id rather than naming one."""
    return not val or val in ("auto", "rig", "autodarts-pi")


_RIG_ID_LABEL = b"open-core-darts/rig-id"


def _keyed_rig_id(mid: str) -> str:
    """App-specific id: HMAC-SHA256 of the machine id, first 12 hex digits."""
    digest = hmac.new(_RIG_ID_LABEL, mid.encode("utf-8"), hashlib.sha256).hexdigest()
    return "rig-" + digest[:12]


def _persist_rig_id(out_dir: str, rid: str) -> None:
    persist = os.path.join(out_dir, ".rig-id")
    try:
        os.makedirs(out_dir, exist_ok=True)
        with open(persist, "w") as f:
            f.write(rid)
    except OSError as e:
        print("[trainer] WARNING: could not save the new rig id %s to %s (%s). It will CHANGE "
              "on the next boot, and once this rig has enrolled, uploads under a new id are "
              "rejected (403) without any other sign. Make %s writable, or pass --rig-id."
              % (rid, persist, e, out_dir), flush=True)


def _resolve_rig_id(val: str, out_dir: str = "", machine_id_path: str = "/etc/machine-id") -> str:
    """Every rig must be UNIQUELY identifiable in the central dataset. An explicit value (a friendly name
    like 'alice-livingroom') always wins; otherwise derive a stable unique id from the machine's UUID
    (/etc/machine-id on systemd Linux), falling back to a generated UUID persisted in out-dir. So a rig is
    never accidentally unidentifiable or colliding on a shared default ('auto'/'rig'/'autodarts-pi').

    The id must be STABLE: a rig token is bound to its rig_id, so an id that changes between boots
    makes every upload 403 silently (the DT_RIG_ID trap). An empty .rig-id file is treated as
    missing (never returned as the id ""), and a persist failure is said out loud.
    A stored .rig-id is kept. A board that already has games keeps the id it enrolled with.
    A new board derives a keyed hash of the machine id."""
    if not rig_id_is_auto(val):
        return val
    # A key backup imported onto a new card names the id its token is bound to (trainer.backup
    # writes it). It outranks the machine id, which a new image always changes; an explicit
    # DT_RIG_ID above still wins.
    if out_dir:
        try:
            with open(os.path.join(out_dir, RESTORED_RIG_ID)) as f:
                restored = f.read().strip()
            if restored:
                return restored
        except OSError:
            pass
        try:
            with open(os.path.join(out_dir, ".rig-id")) as f:
                saved = f.read().strip()
            if saved:
                return saved
        except OSError:
            pass
    try:
        with open(machine_id_path) as f:
            mid = f.read().strip()
        if mid:
            # A board that already ran enrolled under the earlier slice of the machine id.
            # Changing that id would refuse every upload. Keep it, and store it.
            if out_dir and os.path.isfile(os.path.join(out_dir, "stats.db")):
                rid = "rig-" + mid[:12]
            else:
                rid = _keyed_rig_id(mid)
            if out_dir:
                _persist_rig_id(out_dir, rid)
            return rid
    except OSError:
        pass
    import uuid
    persist = os.path.join(out_dir, ".rig-id") if out_dir else ""
    rid = "rig-" + uuid.uuid4().hex[:12]
    if persist:
        _persist_rig_id(out_dir, rid)
    return rid


def _resolve_central_token(out_dir: str, explicit_token: str, central_url: str,
                            rig_id: str, status: dict | None = None) -> str:
    """Which token (if any) this board uploads with, in strict precedence:
    1. --central-token (hand-provisioned) — wins, always. Never re-enrolled,
       never overwritten, even if a stale .central-token file exists. Deprecated; see below.
    2. $DT_CENTRAL_TOKEN — the same hand-provisioned token, from the environment, not argv.
    3. <out_dir>/.central-token from a previous enrollment — reused, so a board never enrolls twice.
    4. Otherwise, if --central-url is set, enroll now and persist the result
       (mode 0600 — it is a live credential).
    5. Otherwise: local-only (empty string) — the same as no central configured at all.

    (1) and (2) are both hand-provisioned, so both outrank the enrolled cache: a stale
    enrollment must never shadow a token a person just installed.

    Pass the token via the config file, never argv. A value passed as
    `--central-token <value>` is visible in the process arguments. The environment
    is not. argv still wins so a board that has not moved yet keeps working; startup
    warns instead.

    Every failure path here returns "" rather than raising. Central being unreachable,
    409 (already enrolled), or any other error must never stop the board from starting.
    """
    if explicit_token:
        # Never print the token itself. Redaction has to cover both KEY=value and
        # --flag value.
        print("[central] Pass the token via the config file, never argv. "
              "A --central-token value is visible in the process arguments. "
              "Set DT_CENTRAL_TOKEN in /etc/ocd-core/config.env and drop the flag "
              "from DT_EXTRA.", flush=True)
        return explicit_token

    env_token = (os.environ.get("DT_CENTRAL_TOKEN") or "").strip()
    if env_token:
        return env_token

    token_path = os.path.join(out_dir, ".central-token")
    try:
        with open(token_path) as fh:
            cached = fh.read().strip()
        if cached:
            return cached
    except OSError:
        pass

    if not central_url:
        return ""

    try:
        resp = CentralClient(central_url, "").enroll(rig_id, label=rig_id)
    except AlreadyEnrolled:
        print("[central] rig_id '%s' is already enrolled but this rig has no token file -- it "
              "cannot re-enroll itself (trust-on-first-use never mints a second token); a human has "
              "to restore its key. Throws are QUEUED on this board until then." % rig_id, flush=True)
        if status is not None:
            # Said on the scoreboard (the REJECTING banner) and kept in the uploader as a lock.
            status["locked"] = (
                "central already has a board named '%s' and this card has no key for it. Restore "
                "the key from the old card or a key backup (Settings → Backup), or set a new "
                "DT_RIG_ID. Throws are kept on this board until then." % rig_id)
        return ""
    except Exception as e:
        print("[central] enrollment failed (%s) -- starting local-only" % e, flush=True)
        if status is not None:              # said on the status line, not only here
            status["unconnected"] = "sign-up failed: %s" % e
        return ""

    token = resp.get("token", "")
    if not token:
        print("[central] enroll response had no token -- starting local-only", flush=True)
        return ""

    try:
        os.makedirs(out_dir, exist_ok=True)
        # O_CREAT|O_WRONLY|O_TRUNC with mode 0o600 from the start -- a live credential must never
        # be created with mode 0o600 from the start, not written and then chmodded.
        fd = os.open(token_path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(token)
    except OSError as e:
        # NOT "will re-enroll next start": central mints a rig's token once (trust-on-first-use)
        # and answers a second enroll with 409, so a lost token means local-only from the next
        # restart until a human issues a new one. Say that while it can still be acted on.
        print("[central] !! enrolled but could NOT save the token to %s (%s). Uploads work for "
              "THIS run only: after the next restart this rig runs local-only until a human "
              "issues a new token (central never enrolls a rig_id twice). Fix the directory's "
              "permissions now." % (token_path, e), flush=True)
    return token


def _resolve_stage_dir(preferred: str, fallback: str) -> str:
    """Pick a WRITABLE staging dir for disposable data (frames, overlays, the event log).

    The ramdisk path is shared across users, so if the rig's service user ever changes, the dir
    exists but belongs to someone else: mkdir(exist_ok=True) succeeds and every write inside then
    fails. That is exactly the /opt bug in a new place, so probe writability and degrade instead:
    uid-suffixed ramdisk path -> the durable dir (SD).
    """
    for cand in (preferred, "%s-%d" % (preferred.rstrip("/"), os.getuid())):
        try:
            os.makedirs(cand, exist_ok=True)
            if os.access(cand, os.W_OK):
                return cand
        except OSError:
            pass
        print("[trainer] stage dir %s is not writable — trying the next one" % cand, flush=True)
    print("[trainer] no writable ramdisk — staging on %s (the SD card)" % fallback, flush=True)
    os.makedirs(fallback, exist_ok=True)
    return fallback


def bundled_model_version(weights_path: str) -> str:
    """The registry version of the model shipped in the deb, from the MODEL.json beside it
    (writes it at package time). "unknown" unless the file says
    the model IS the central stable head with that sha256: a build that fell back to the repo
    pin has no registry version, and a throw must never be stamped with a version it was not
    scored by — unknown is kept apart by training, a wrong stamp is trained on silently."""
    import hashlib
    import json
    try:
        with open(os.path.join(os.path.dirname(weights_path), "MODEL.json")) as f:
            meta = json.load(f)
        with open(weights_path, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
    except (OSError, ValueError):
        return "unknown"
    if meta.get("source") != "central stable head" or meta.get("sha256") != digest:
        return "unknown"
    return str(meta.get("version") or "unknown")


def serve_kwargs(config_cls, port: int, host: str = "127.0.0.1") -> dict:
    """uvicorn.Config kwargs, with the graceful-drain cap included only if this uvicorn
    knows it. Pure so it can be tested against a stand-in Config.

    Pass timeout_graceful_shutdown only when Config's signature has it. A missing
    parameter is a TypeError at startup, and a failed start hands the cameras back.
    A shutdown nicety must never be able to stop the board from starting. Omitting
    the parameter restores the previous drain behaviour. TimeoutStopSec on the unit
    is the backstop when a client holds a connection open.

    Pass proxy_headers=False when Config knows it. The board has no reverse proxy,
    and the PIN lockout is per client address: a forwarded header must not rewrite
    request.client.
    """
    kw = {"host": host, "port": port}
    try:
        import inspect
        params = inspect.signature(config_cls).parameters
    except (TypeError, ValueError):
        return kw                      # unreadable signature: omit it, never crash
    if "timeout_graceful_shutdown" in params:
        kw["timeout_graceful_shutdown"] = 2
    if "proxy_headers" in params:
        kw["proxy_headers"] = False
    return kw


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Dart training-game server")
    ap.add_argument("--out-dir", default=os.path.expanduser("~/trainer-data"))
    ap.add_argument("--port", type=int, default=8788)
    ap.add_argument("--host", default="127.0.0.1",
                    help="address to bind (default 127.0.0.1; the packaged board passes 0.0.0.0)")
    ap.add_argument("--settle-ms", type=int, default=400)
    ap.add_argument("--devices", default=capture.DEFAULT_DEVICE_SPEC)
    ap.add_argument("--central-url", default="", help="dataset service base URL (empty = local only)")
    ap.add_argument("--central-token", default="", help="DEPRECATED, leaks via ps -- set "
                    "DT_CENTRAL_TOKEN in the environment instead. Dataset write token "
                    "(hand-provisioned rigs; always wins over enrollment, never re-enrolled)")
    ap.add_argument("--player", default="anon", help="default player name")
    ap.add_argument("--rig-id", default="auto", help="this rig's id for the central dataset; "
                    "'auto' (default) derives a stable unique id from the machine UUID")
    ap.add_argument("--model-weights", default="", help="tipnet.onnx/.pt to auto-detect throws "
                    "(empty = manual tap only)")
    ap.add_argument("--no-monitor", action="store_true",
                    help="disable hands-free motion detection (use the manual Detect button)")
    ap.add_argument("--no-autodarts-control", action="store_true",
                    help="don't stop/start autodarts (dev machine)")
    args = ap.parse_args(argv)

    # split(":", 1) so device paths containing a colon (by-id/...usb-0c45:1915...) parse.
    devices = capture.parse_device_spec(args.devices)

    rig_id = _resolve_rig_id(args.rig_id, args.out_dir)   # unique-by-default for clean data attribution
    print("[trainer] rig-id: %s  player: %s" % (rig_id, args.player), flush=True)

    # Disposable data (frames, overlays, the event log) stages on a ramdisk: the microSD is slow and
    # wears out, and every one of these is either uploaded to central or regenerated on demand. The
    # outbox + highscores + calibration stay on --out-dir (the durable copy). DT_STAGE_DIR='' opts out.
    _stage_pref = os.environ.get("DT_STAGE_DIR", "/dev/shm/ocd-core")
    stage_dir = _resolve_stage_dir(_stage_pref, args.out_dir) if _stage_pref else args.out_dir
    os.makedirs(stage_dir, exist_ok=True)

    # OTA writes to a WRITABLE path (the deb's /opt model dir is root-owned, service runs as a
    # normal user); load from there once it exists, else fall back to the deb's bundled model.
    ota_path = os.path.join(args.out_dir, "tipnet.onnx") if args.model_weights else ""
    load_path = ota_path if (ota_path and os.path.exists(ota_path)) else args.model_weights
    # tolerate a missing model file (a fresh apt install ships no model): start manual-tap; if
    # central is set, the OTA poller downloads a model and hot-swaps it in.
    have_model = bool(load_path) and os.path.exists(load_path)

    # calibration lives in a WRITABLE dir (the deb's /opt calibration is root-owned). Seed it from
    # the bundled copy on first run; the in-app /calibrate button rewrites it and ModelThrowSource
    # reads it, so a re-calibrated board takes effect without touching the read-only package.
    cal_dir = os.path.join(args.out_dir, "calibration")
    from model.infer import CAL as bundled_cal
    def _have(d):
        return all(os.path.exists(os.path.join(d, "cam%d" % n, "calibration.json")) for n in (0, 1, 2))
    if not _have(cal_dir) and _have(bundled_cal):
        import shutil
        for n in (0, 1, 2):
            os.makedirs(os.path.join(cal_dir, "cam%d" % n), exist_ok=True)
            shutil.copy(os.path.join(bundled_cal, "cam%d" % n, "calibration.json"),
                        os.path.join(cal_dir, "cam%d" % n, "calibration.json"))
    if not _have(cal_dir):
        # No usable writable calibration. The old code set cal_dir=None to "fall back to the bundled
        # read-only calibration" — but the deb SHIPS NO SUCH THING (nfpm packages calibration/, the
        # python module, not data/calibration). So the fallback pointed at a missing file and the
        # process died in ModelThrowSource -> rig_geometry -> FileNotFoundError, before FastAPI ever
        # bound a port. ocd-dartswitch saw the exit and flipped the board back to autodarts.
        # That is a DEADLOCK: you must calibrate to start, and start to reach Calibrate. It bites a
        # brand-new rig, and it bit a board the moment a calibration attempt left cam0/cam1 missing
        # while cam2 succeeded and the process had already exited.
        # Degrade instead: run WITHOUT the model. The trainer serves, /calibrate works, and
        # ModelThrowSource.reload() already picks the geometry up live once a calibration lands —
        # no restart needed. Manual-tap scoring meanwhile, which is honest: with no calibration
        # there is no geometry to score with, and inventing one would silently mislabel every dart.
        missing = [n for n in (0, 1, 2)
                   if not os.path.exists(os.path.join(cal_dir, "cam%d" % n, "calibration.json"))]
        print("[trainer] NO USABLE CALIBRATION (missing cam%s) — starting in manual-tap mode. "
              "Open the trainer and press Calibrate; the model activates as soon as it succeeds."
              % ", cam".join(str(n) for n in missing), flush=True)
        cal_dir = None
        have_model = False

    if have_model:
        from trainer.model_sync import load_model
        throw_source, load_path = load_model(lambda p: ModelThrowSource(p, cal_dir=cal_dir),
                                             load_path, args.model_weights)
    else:
        throw_source = ManualThrowSource()
    if args.model_weights and not have_model:
        print("[trainer] no model file yet — manual-tap mode (OTA fetches one if --central-url is set)",
              flush=True)

    model_version = "unknown"
    if ota_path and load_path == ota_path:
        try:
            model_version = open(ota_path + ".version").read().strip() or "unknown"
        except OSError:
            pass
    if model_version == "unknown" and have_model and load_path == args.model_weights:
        # The model that came in the deb (no OTA model on this board yet): the package says
        # which registry version it is, so its throws are not stamped "unknown".
        model_version = bundled_model_version(load_path)

    # Resolve which token (if any) this rig uploads with: an explicit --central-token always wins
    # (our own hand-provisioned rigs); otherwise reuse a previously-enrolled token, or enroll now
    # (open -- no key needed). Every failure path is non-fatal -- see _resolve_central_token.
    central_status: dict = {}
    central_token = _resolve_central_token(args.out_dir, args.central_token,
                                            args.central_url, rig_id,
                                            central_status) if args.central_url else ""

    submitter = None
    if args.central_url and central_token:
        print("[central] uploading to central as %s" % rig_id, flush=True)
        submitter = Submitter(CentralClient(args.central_url, central_token), Outbox(args.out_dir),
                              rig_id=rig_id)
    elif args.central_url and central_status.get("locked"):
        print("[central] LOCKED: %s" % central_status["locked"], flush=True)
        submitter = Submitter(CentralClient(args.central_url, ""), Outbox(args.out_dir),
                              locked=central_status["locked"], rig_id=rig_id)
    else:
        print("[central] LOCAL ONLY (nothing will reach central)", flush=True)
        if args.central_url:                # an address is set, yet nothing uploads: say why on screen
            from trainer.central_client import NullCentral
            submitter = NullCentral()
            submitter.unconnected = central_status.get("unconnected") or "no key for the dataset"
    # Hands-free monitor (only with a model): it owns the cameras + is the capture source.
    monitor = None
    if args.model_weights and not args.no_monitor:
        from trainer.monitor import CameraMonitor
        # settle_s / cooldown_s tune the min gap between detected throws (default ~1s floor); lower
        # them (DT_SETTLE_S / DT_COOLDOWN_S) for faster succession, at the cost of false triggers.
        # How often each camera COMPUTES motion, independent of the FSM tick. Unset = the 0.8.0
        # cadence, which aliases to 15 Hz against 30fps arrivals and drops half of every camera's
        # frames. `DT_MOTION_SAMPLE_HZ=0` computes on every delivered frame.  Opt-in on purpose:
        # sampling faster shrinks each reading, so DT_MOTION_THRESH must be re-derived on a real
        # board first before changing the shipped default.
        # DT_BURST_KEEP=1 (test kit): keep the raw frames behind every saved
        # picture, to test "keep the camera's own JPEGs" and what the median does. Off by default.
        from trainer import frames_io
        _canary = frames_io.log_canary(lambda m: print(m, flush=True))   # does this machine decode JPEGs as recorded?
        from trainer import params as _params
        _store = _params.resolve_frame_store(_params.FRAME_STORE, _canary)
        if _store != _params.FRAME_STORE:
            print("[frames] the JPEG decoder failed its canary: storing the lossless picture instead of "
                  "the cameras' JPEGs (set DT_FRAME_STORE=picture to silence this)", flush=True)
            _params.FRAME_STORE = _store
        if _params.FRAME_STORE == "jpeg3":
            print("[frames] storing camera pictures as the cameras' own JPEGs (DT_FRAME_STORE=jpeg3); "
                  "a camera that hands over pixels keeps the lossless picture", flush=True)
        if env_flag("DT_BURST_KEEP"):
            from trainer import burst_ledger
            burst_ledger.LEDGER = burst_ledger.BurstLedger(os.path.join(args.out_dir, "debug", "bursts"))
            print("[bursts] keeping raw bursts -> %s" % burst_ledger.LEDGER.dir, flush=True)
        import threading as _threading
        _worker_kick = _threading.Semaphore(0)   # monitor _emit -> instant worker wake
        monitor = CameraMonitor(
            devices,
            kick=_worker_kick,
            shadow_states=_params.SHADOW_RECONCILE,   # the segment chain only feeds the shadow reconcile
            settle_s=env_num("DT_SETTLE_S", 0.25),
            cooldown_s=env_num("DT_COOLDOWN_S", 1.0),
            # DT_NEARMISS_DUMP=1: record the seconds around near-misses (and some darts) to compare
            debug_dir=(os.path.join(args.out_dir, "debug", "nearmiss")
                       if env_flag("DT_NEARMISS_DUMP") else None),
            driver=os.environ.get("DT_TRIGGER", "maxcam"),
            motion_sample_hz=env_num("DT_MOTION_SAMPLE_HZ", None),
            # Default OFF since 0.7.51: the per-frame warp on the capture path collapses fps under
            # thermal load (cam0 8–20fps in-game on a high temperature rig). The
            # shadow may only re-ship once the composite is off the frame path (decimated or async).
            composite_on=env_flag("DT_COMPOSITE"),
            composite_hz=env_num("DT_COMPOSITE_HZ", None),   # coupled to thresh_b: one Hz per soak
            composite_thresh=env_num("DT_COMPOSITE_THRESH", 139, int),  # provisional; re-cut later
        )
        monitor.start()
        capture_fn = monitor.snapshot
    else:
        def capture_fn():
            return capture.capture_frames(devices, settle_ms=args.settle_ms)

    control = not args.no_autodarts_control
    if control:
        capture.stop_autodarts()
        atexit.register(capture.start_autodarts)   # backstop for hard exits

    app = create_app(
        out_dir=args.out_dir,
        capture_fn=capture_fn,
        throw_source=throw_source,
        submitter=submitter,
        default_player=args.player,
        rig_id=rig_id,
        monitor=monitor,
        stage_dir=stage_dir,
        async_save=True,                # encode+write off the hot path (low-priority bg thread)
        model_version=model_version,
        calibrate_out_root=cal_dir,     # in-app /calibrate writes here (writable), throw_source reads it
        batch_review=env_flag("DT_BATCH_REVIEW"),
        scoring_devices=capture.scoring_device_paths(devices),
    )
    # A key backup import may only move the id when it was derived, never over a configured one.
    app.state.ctx.rig_id_auto = rig_id_is_auto(args.rig_id)
    if submitter is not None and not central_status.get("locked"):
        # Every start: prove the player keys to central, ahead of any queued upload — central files a
        # player's uploads under their ID only for a board that signed for it. Only now does the
        # sender know who said yes to sending.
        submitter.prove_identities()

    # The rig scores without a browser. DecisionWorker ticks pipe.decide_once(); /poll
    # becomes a reader while the worker is attached (see routes/detect.py). Not started inside
    # create_app — tests drive decide_once() synchronously.
    from trainer.worker import DecisionWorker
    _pipe = app.state.pipe
    _ctx = app.state.ctx
    _worker = DecisionWorker(_ctx, _pipe, interval=0.4,
                             kick=(_worker_kick if monitor is not None else None))
    if monitor is not None:
        monitor.bus = _ctx.events     # FSM thread publishes realtime advisory cues
    _ctx.decision_worker = _worker
    _worker.start()
    atexit.register(lambda: _worker.stop())
    print("[trainer] decision worker started (board scores without a client)", flush=True)

    # At startup (after Submitter built), enqueue current cal snapshot idempotently.
    # This + the same helper after /calibrate and /calibrate/orientation means central always sees
    # cals before stamped throws. One guard for all three: only a CONFIGURED central (no
    # --central-url -> NullCentral, configured=False -> nothing to post).
    try:
        sync_calibration(_ctx, "startup")
    except Exception as e:
        print("[trainer] startup calibration push (best-effort):", e, flush=True)

    # Drift check: at startup the board is empty and no game is running — the ideal moment to ask
    # "does the calibration still describe this rig?" (a bumped camera / rehung board shows up as a
    # per-cam degree delta). Backgrounded: the solve takes a few seconds and must not delay serving.
    # Read-only — it never writes the live calibration. Result lands in /status.calibration.drift.
    # RETIRED by default in 0.11.45: it ran once, often in a dark room, stopped at the first camera it
    # could not fit, and its OK was never refreshed. The moved-camera check (trainer/camera_fit.py)
    # judges every round's reference, per camera, and its result carries its own time.
    # DT_DRIFT_STARTUP=1 brings the startup check back; /calibrate/drift stays as the on-demand button.
    if env_flag("DT_DRIFT_STARTUP", default=False):
        def _startup_drift():
            # The cameras' auto-exposure needs ~½ min after the devices are opened: measured on the
            # rig, cam2 fit 27.7mm reproj at 5s but 8.6mm once warm — an early check is INCONCLUSIVE,
            # not wrong (it refuses to judge a bad capture), but it is useless. So wait, and retry:
            # a dart left in the board also reads inconclusive, and it may get pulled a minute later.
            delay = env_num("DT_DRIFT_DELAY_S", 45.0)
            tries = env_num("DT_DRIFT_TRIES", 3, int)
            for attempt in range(1, tries + 1):
                time.sleep(delay if attempt == 1 else 60.0)
                try:
                    d = app.state.drift_check()
                except Exception as e:
                    print("[drift] check failed (best-effort):", e, flush=True)
                    return
                if not d.get("ok"):
                    print("[drift] inconclusive (%d/%d): %s" % (attempt, tries, d.get("reason")),
                          flush=True)
                    continue                     # bad capture / darts in the board -> try again
                if d["needs_recalibration"]:
                    print("[drift] ** RECALIBRATE ** live board is %.1f° off the calibration in use "
                          "(per-cam %s, warn >%.1f°)" % (d["max_deg"], d["per_cam_deg"], d["warn_deg"]),
                          flush=True)
                else:
                    print("[drift] calibration still matches the board (max %.1f°, per-cam %s, "
                          "reproj %s)" % (d["max_deg"], d["per_cam_deg"], d["reproj_mm"]), flush=True)
                return
            print("[drift] gave up after %d inconclusive attempts — pull the darts and POST "
                  "/calibrate/drift to check on demand" % tries, flush=True)
        threading.Thread(target=_startup_drift, daemon=True).start()

    # OTA: poll the registry for a newer model, download + hot-swap when idle (no apt). Uses the
    # RESOLVED token (explicit, reused, or freshly enrolled) -- not args.central_token, which is
    # empty for a rig that just self-enrolled.
    # DT_MODEL_PIN=1 freezes the installed weights (local live A/B); throws still upload.
    if args.model_weights and args.central_url and central_token:
        from trainer.model_sync import ModelSync, model_pin_enabled
        poll_s = env_num("DT_MODEL_POLL_S", 900.0)
        _ctx = app.state.ctx
        sync = ModelSync(args.central_url, central_token, ota_path,
                         on_ready=app.state.set_pending_model,
                         make_source=lambda p: ModelThrowSource(p, cal_dir=cal_dir),
                         interval_s=poll_s, pinned=model_pin_enabled(),
                         pref=_ctx.model_pref)
        _ctx.model_sync = sync      # /models/select wakes it instead of waiting out the interval
        sync.start()
        # Field A/B: off on a stable install; on when the board's apt source lists the beta
        # component. DT_FIELDAB=1 forces on, DT_FIELDAB=0 forces off. Same registry endpoints
        # and token as OTA.
        from trainer.fieldab_client import FieldabClient, fieldab_enabled
        if fieldab_enabled():
            fc = FieldabClient(args.central_url, central_token, rig_id,
                               make_source=lambda p: ModelThrowSource(p, cal_dir=cal_dir),
                               cache_dir=os.path.join(args.out_dir, "fieldab-models"),
                               pref=_ctx.model_pref, pinned=model_pin_enabled(),
                               interval_s=poll_s)
            _ctx.fieldab = fc
            fc.start()

    # Stack dump on demand: `sudo kill -USR1 <pid>` while a stop is hung dumps every thread
    # into the journal (90 s SIGKILL with zero log lines of our own).
    faulthandler.enable(all_threads=True)
    try:
        faulthandler.register(signal.SIGUSR1, all_threads=True)
    except (RuntimeError, ValueError, OSError):
        pass

    # Cap graceful drain at 2 s when this uvicorn knows the parameter.
    # A missing parameter is a TypeError at startup, and a failed start
    # hands the cameras back, so the parameter is probed rather than passed
    # unconditionally. Clients that hold a connection open are cut at the
    # unit's TimeoutStopSec.
    config = uvicorn.Config(app, **serve_kwargs(uvicorn.Config, args.port, host=args.host))
    server = uvicorn.Server(config)
    # Announce the board on the LAN (control API) for exactly as long as
    # this process serves. Never able to stop the board from starting.
    from trainer.control.announce import Announcer
    from trainer.board_name import board_name
    announcer = Announcer(args.port, board_name(rig_id))
    try:
        announcer.start()
    except Exception:
        pass
    try:
        server.run()
    finally:
        announcer.stop()
        print("[trainer] stopping cameras / worker…", flush=True)
        if monitor:
            monitor.stop()
        try:
            _worker.stop()
        except Exception:
            pass
        if control:
            capture.start_autodarts()


if __name__ == "__main__":
    main()
