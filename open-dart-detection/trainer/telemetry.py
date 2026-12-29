"""Health, events and feedback a board sends on its own.

A board that cannot be opened remotely still has to explain itself:

  health   — alive or not, build, model, calibration, fps, disk, and camera
             geometry (whether one model can serve this board: RIG_FRAME.md)
  events   — the structured decision log (poll_throw / hold / ignore / takeout /
             error). This is what diagnoses a detection complaint.
  feedback — the human channel (POST /feedback)

Telemetry must never cost a throw. Health and events are fire-and-forget on a
daemon thread. A failed post does not advance the cursor: the lines are replayed
oldest-first (up to 32 batches on the following ticks) and they never enter the
outbox, so they can never stall the throw queue. Feedback was typed by a person,
so it goes through the outbox and is retried.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
from pathlib import Path

from trainer.params import env_flag
from trainer.perf import lower_thread_priority

HEALTH_PERIOD_S = 600.0      # a beat every 10 min; the ABSENCE of beats is the alarm
EVENT_PERIOD_S = 60.0        # ship the decision log every minute
EVENT_BATCH = 400            # cap per post (central also caps); older lines wait for the next batch
VERSION_FILE = "/opt/ocd-core/VERSION"


def deb_version() -> str:
    try:
        return Path(VERSION_FILE).read_text().strip()
    except OSError:
        return "dev"


def camera_geometry(cal_dir: str, cams=(0, 1, 2)) -> dict:
    """Where this rig's cameras actually are — azimuths, the gaps between them, and each one's fit
    quality. The gaps are the thing that decides whether one model can serve two rigs, so they belong
    in the health beat rather than being reconstructed from a calibration blob after the fact."""
    out: dict = {}
    try:
        from calibration.frames import camera_azimuth_deg
        az = {str(c): round(camera_azimuth_deg(cal_dir, c), 1) for c in cams}
        out["azimuth_deg"] = az
        s = sorted(az.values())
        out["gaps_deg"] = [round((s[(i + 1) % len(s)] - s[i]) % 360.0, 1) for i in range(len(s))]
    except Exception as e:
        out["azimuth_error"] = str(e)[:200]
    reproj, wires, interp = {}, {}, {}
    for c in cams:
        try:
            with open(os.path.join(cal_dir, "cam%d" % c, "calibration.json")) as f:
                d = json.load(f)
            reproj[str(c)] = round(float(d.get("reproj_error_mm", -1)), 1)
            w = d.get("wires") or {}
            wires[str(c)] = w.get("n_detected")
            interp[str(c)] = w.get("n_interpolated")
        except Exception:
            continue
    out["reproj_mm"], out["wires"], out["interpolated"] = reproj, wires, interp
    return out


def _wire_refiner(st: dict) -> dict:
    """The second-look model's identity from the pipeline's status: mode (off/shadow/serve), model
    id, beside TipNet's model_version. Anything missing or malformed reads as off — a board without a refiner (a
    slim image) must still beat."""
    wr = st.get("wire_refiner") if isinstance(st, dict) else None
    if not isinstance(wr, dict):
        return {"mode": "off", "model": None}
    mode = wr.get("mode") if wr.get("mode") in ("off", "shadow", "serve") else "off"
    return {"mode": mode, "model": (str(wr["model"]) if wr.get("model") else None)}


def _camera_fit_compact(status):
    try:
        from trainer.camera_fit import compact
        return compact(status)
    except Exception:  # noqa: BLE001 — telemetry must not be the thing that takes a rig down
        return None


class Telemetry:
    """Owns the two background reporters. `state_fn` returns the live /status-ish dict; keeping the
    server's internals out of here means telemetry can never reach into the hot path."""

    def __init__(self, submitter, rig_id: str, cal_dir: str, event_log: str,
                 state_fn, started_ts: float | None = None, data_dir: str = ".", refiner_fn=None,
                 redact=None, cams=(0, 1, 2)):
        self.submitter = submitter
        self.cams = tuple(cams)
        # WireRefine.identity() (mode, model) or None; without it the beat reads the
        # refiner out of state_fn's `wire_refiner` (whose model stays None until the first dart)
        self.refiner_fn = refiner_fn
        # Takes the players whose games stay on the board out of a batch of events. None sends as logged.
        self.redact = redact
        self.rig_id = rig_id
        self.cal_dir = cal_dir
        self.event_log = event_log
        self.state_fn = state_fn
        self.started = started_ts or time.time()
        self.data_dir = data_dir
        # Unset follows the central: on when this object exists (the server builds it only then).
        # DT_TELEMETRY=0 keeps the object, so /telemetry/health still answers, and uploads nothing.
        self.uploads = env_flag("DT_TELEMETRY", default=True)
        self.errors = 0                 # since the last beat -> a spike is visible in the fleet view
        self._cursor_path = Path(event_log).parent / ".telemetry_cursor"
        self._stop = threading.Event()

    # --- health ---------------------------------------------------------------------------------
    @staticmethod
    def _thermal() -> tuple:
        """(temp_c, throttled) — SoC temperature and the sticky throttle word.

        Temperature comes from sysfs, not vcgencmd: no subprocess on the beat path, and a
        machine without that node reports None. The throttle word has no sysfs equivalent,
        so it uses vcgencmd when present — bit 0 means throttled now, bit 16 means it has
        throttled since boot. Every failure path returns None so a beat never raises.
        """
        temp = None
        try:
            with open("/sys/class/thermal/thermal_zone0/temp") as f:
                temp = round(int(f.read().strip()) / 1000.0, 1)
        except (OSError, ValueError):
            pass
        throttled = None
        try:
            import subprocess
            out = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True,
                                 text=True, timeout=2)
            if out.returncode == 0 and "=" in out.stdout:
                throttled = out.stdout.strip().split("=", 1)[1]      # e.g. "0x0" / "0x50000"
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        return temp, throttled

    def health(self) -> dict:
        st = {}
        try:
            st = self.state_fn() or {}
        except Exception as e:
            st = {"state_error": str(e)[:200]}
        raw_cal = st.get("calibration")
        cal = raw_cal if isinstance(raw_cal, dict) else {}
        try:
            free_gb = round(shutil.disk_usage(self.data_dir).free / 1e9, 1)
        except OSError:
            free_gb = 0.0
        temp_c, throttled = self._thermal()
        try:
            ident = self.refiner_fn() if self.refiner_fn is not None else None
        except Exception:
            ident = None
        wire_refiner = _wire_refiner({"wire_refiner": ident} if isinstance(ident, dict) else st)
        try:
            import onnxruntime as _ort
            ort_version = _ort.__version__
            # "deps" = the packaged build from ocd-core-deps, telemetry compiled out;
            # "system" = whatever pip or apt put on the board. The PyPI wheel works for development.
            ort_from = "deps" if _ort.__file__.startswith("/usr/lib/ocd-core/pydeps/") else "system"
        except Exception:
            ort_version = ort_from = None
        return {
            "rig_id": self.rig_id, "ts": time.time(),
            "version": deb_version(),
            "ort": ort_version, "ort_from": ort_from,   # onnxruntime version, or None if not importable —
                                               # rigs drift apart silently on an unpinned install
            "temp_c": temp_c,                 # SoC temperature (None off a Pi)
            "throttled": throttled,           # vcgencmd word; bit16 = throttled since boot
            "model_version": st.get("model_version") or "",
            # the second-look model beside TipNet: {"mode": off|shadow|serve, "model"}
            "wire_refiner": wire_refiner,
            "channel_order": st.get("channel_order") or "",
            "calibration_id": cal.get("id") or "",
            "uptime_s": round(time.time() - self.started, 1),
            "free_gb": free_gb,
            "outbox_pending": int(st.get("outbox_pending") or 0),
            "errors_since": self.errors,
            # Camera standby: no rate while the cameras are off or starting — central's fps
            # distributions (rig_stats) would read a sleeping board's zeros as slow cameras.
            "fps": ({} if st.get("camera_state") in ("asleep", "waking") else st.get("fps") or {}),
            "cameras": camera_geometry(self.cal_dir, self.cams),
            # The WATCHDOG's own verdict, not just the raw rate: ok | low | half_rate | no_frames,
            # plus how often each camera has latched and how often we re-opened it. `fps` alone
            # cannot express "this camera has STOPPED" — a dead camera latches its counter at the
            # last good value and reads as healthy. A headless board may have no SSH access, so if
            # this does not ride the heartbeat, nobody can ever see it.
            "cam_health": st.get("cameras") or {},
            "detail": {
                # Central stores `detail` but not the top-level `ort` / `ort_from` (its
                # /v1/rig-health reads the fields it knows and drops the rest), so the runtime a
                # rig really runs rides here too: "deps" = the packaged build from
                # ocd-core-deps, telemetry compiled out; "system" = whatever pip or apt
                # put on the board. The PyPI wheel works for development.
                "ort": ort_version, "ort_from": ort_from,
                # likewise the refiner: an old central keeps it here, a new one also in its columns
                "wire_refiner": wire_refiner,
                "orientation_confirmed": cal.get("orientation_confirmed"),
                "drift": cal.get("drift"),
                # the moved-camera check (0.11.45), compact; `drift` above keeps its shape
                "camera_fit": _camera_fit_compact(cal.get("camera_fit")),
                "mode": st.get("mode"),
                "throws_in_session": st.get("throws_in_session"),
                "has_model": st.get("has_model"),
                "batch": st.get("batch"),
            },
        }

    def beat(self) -> bool:
        """One heartbeat. Never raises: telemetry must not be the thing that takes a rig down.

        A submitter WITHOUT post_health means "no telemetry sink here" (test stubs, offline
        rigs) — skip silently. The noisy fallback print once raced interpreter shutdown from a
        leaked beat thread in CI (stdout-lock abort AFTER 1260 tests passed) — a
        missing method is a configuration, not an error."""
        if not self.uploads:
            return False
        fn = getattr(self.submitter, "post_health", None)
        if fn is None:
            return False
        try:
            fn(self.health())
            self.errors = 0
            return True
        except Exception as e:
            print("[telemetry] health beat failed (ignored): %s" % e, flush=True)
            return False

    # --- the decision log -----------------------------------------------------------------------
    def _cursor(self) -> int:
        try:
            return int(self._cursor_path.read_text().strip())
        except (OSError, ValueError):
            return 0

    def ship_events(self) -> int:
        """Post the decision-log lines written since the last cursor. The cursor only advances on a
        SUCCESSFUL post, so a spell offline replays rather than silently losing the very window that
        explains a complaint.

        Batches of at most EVENT_BATCH are shipped oldest-first; the cursor advances only past
        lines that were actually posted. Older lines wait for the next batch. A backlog is not
        skipped: a months-long sampling A/B needs every commit/rescue line.
        """
        if not self.uploads:
            return 0
        try:
            p = Path(self.event_log)
            if not p.exists():
                return 0
            total = 0
            # Catch up after offline spells without sitting on one tick forever.
            for _ in range(32):
                n = self._ship_one_batch(p)
                if n <= 0:
                    break
                total += n
            return total
        except Exception as e:
            print("[telemetry] event ship failed (will retry): %s" % e, flush=True)
            return 0

    def _ship_one_batch(self, p: Path) -> int:
        start = self._cursor()
        size = p.stat().st_size
        if size < start:                      # log rotated/truncated -> start over
            start = 0
        if size <= start:
            return 0
        events = []
        end = start
        with p.open("r") as f:
            f.seek(start)
            while len(events) < EVENT_BATCH:
                line = f.readline()
                if not line:
                    break
                end = f.tell()
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(json.loads(line))
                except ValueError:
                    continue
        if not events:
            # only whitespace / bad lines between cursor and EOF — advance past them
            self._cursor_path.write_text(str(end))
            return 0
        if self.redact is not None:
            events = self.redact(events)      # a failure sends nothing: the batch waits
        self.submitter.post_events({"rig_id": self.rig_id,
                                    "session_id": Path(self.event_log).stem,
                                    "events": events})
        self._cursor_path.write_text(str(end))    # only on success; only past what we shipped
        return len(events)

    # --- the loop -------------------------------------------------------------------------------
    def start(self):
        if not self.uploads:
            return self

        def run():
            lower_thread_priority()               # never steal CPU from detection
            if self._stop.wait(5.0):              # let the app finish coming up
                return
            self.beat()
            last_health = time.time()
            while not self._stop.wait(EVENT_PERIOD_S):
                self.ship_events()
                if time.time() - last_health >= HEALTH_PERIOD_S:
                    self.beat()
                    last_health = time.time()
        threading.Thread(target=run, daemon=True, name="telemetry").start()
        return self

    def stop(self):
        self._stop.set()
