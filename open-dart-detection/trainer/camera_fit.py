"""The board notices a moved camera and says so (0.11.45).

Per round, per camera, the round's EMPTY-BOARD reference frame is scored against the calibration
the round runs under (`model.ring_fit.ring_on_band`, the worse of the double and treble ring — the
score `model.cal_fit` gates training with, ONE definition):

  not judged  board disc dark (mean gray inside 170 mm < DT_CAMFIT_DARK), rings out of frame (NaN),
              no frame, no calibration, no scorer. Neither pass nor fail: a streak neither breaks nor grows.
  fail        score < DT_CAMFIT_ABS, or score < baseline - DT_CAMFIT_REL (strict)
  baseline    median of the calibration's judged scores so far, capped at the first DT_CAMFIT_BASE_N
              (causal: the offline test used the first three for every round)
  alarm       DT_CAMFIT_PERSIST consecutive judged fails on one camera; LATCHED until the calibration
              id changes (the release-after-3-passes variant flapped on a camera at ~0.40)

The severe state: a latched camera that scoring really runs without —
DT_CAMFIT_SEVERE_DARTS darts in a row that Step 3 served with it withheld (note_scored, called by
Step 3 live on every dart it serves) — or whose last JUDGED ring score is under DT_CAMFIT_FLOOR (the
arm for a rig where Step 3 does not serve). It only tells: the latch, and so Step 3's withholding,
are unchanged, and a recalibration ends both.

The second message ("keeps moving"): a move event is a registration step (cv2.phaseCorrelate of the
board region) between consecutive non-dark references of one camera, >= DT_CAMFIT_STEP_MM at the
double ring, not counted when another camera stepped >= DT_CAMFIT_BUMP_MM at the same reference
(a whole-board bump). >= DT_CAMFIT_KEEPS_N events within DT_CAMFIT_KEEPS_DAYS on the same PHYSICAL
camera (azimuth within 30 degrees) say "tighten its mount".

CPU: the round-open hook only enqueues; one low-priority worker scores (~13 ms for three cameras
on a Pi 5) and registers (~56 ms); the 300 ms best-shift search runs once, when an alarm fires.
Nothing here runs on the decide path. State persists in <out-dir>/camera_fit/ (not the ramdisk).
"""
from __future__ import annotations

from typing import Any, TypedDict

import json
import os
import queue
import threading
import time
import weakref
from collections import OrderedDict

import numpy as np

from trainer import params

CHECKER = None              # weakref.ref to the live CameraFitChecker (throw_store.new_round calls it)
IDLE_S = 30.0
SAME_CAMERA_DEG = 30.0      # two azimuths this close are the same physical camera
EVENTS_KEEP_S = 30 * 86400.0
_ANG = np.radians(np.arange(0, 360, 2.0))
POSITIONS = ("right", "upper right", "top", "upper left", "left", "lower left", "bottom", "lower right")


# ---- pure image helpers ---------------------------------------------------------------------------

def ring_uv(H, r: float) -> np.ndarray:
    p = np.c_[r * np.cos(_ANG), r * np.sin(_ANG), np.ones_like(_ANG)] @ np.linalg.inv(np.asarray(H, float)).T
    return p[:, :2] / p[:, 2:]


def disc_gray(img, H) -> float:
    """Mean gray inside the 170 mm ring; NaN when the disc is not in the frame."""
    import cv2
    g = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    m = np.zeros(g.shape[:2], np.uint8)
    cv2.fillPoly(m, [ring_uv(H, 170.0).astype(np.int32)], 1)
    return float(g[m > 0].mean()) if m.any() else float("nan")


def judge_frame(img, H, spec=None, dark=None) -> dict:
    """{"s": score|None, "j": judged, "why": reason when not judged, "gray": disc gray}."""
    if img is None or H is None:
        return {"s": None, "j": False, "why": "no_frame"}
    try:
        from model.ring_fit import ring_on_band
    except ImportError:                      # a slim image without the scorer: unmeasured, never a pass
        return {"s": None, "j": False, "why": "no_scorer"}
    H = np.asarray(H, float)
    gray = disc_gray(img, H)
    if not gray == gray or gray < (params.CAMFIT_DARK if dark is None else dark):
        return {"s": None, "j": False, "why": "dark", "gray": None if gray != gray else round(gray, 1)}
    dbl, tre = ring_on_band(img, H, spec, 166.0), ring_on_band(img, H, spec, 103.0)
    if dbl != dbl or tre != tre:
        return {"s": None, "j": False, "why": "out_of_frame", "gray": round(gray, 1)}
    return {"s": round(min(dbl, tre), 4), "j": True, "gray": round(gray, 1)}


def shift_mm(H, dx: float, dy: float) -> float:
    """Median board-mm displacement at the double ring of a (dx, dy) pixel shift."""
    H = np.asarray(H, float)
    ang = np.radians(np.arange(0, 360, 10.0))
    P = np.c_[166 * np.cos(ang), 166 * np.sin(ang), np.ones_like(ang)]
    uv = P @ np.linalg.inv(H).T
    uv = uv[:, :2] / uv[:, 2:]
    q = np.c_[uv[:, 0] + dx, uv[:, 1] + dy, np.ones(len(uv))] @ H.T
    q = q[:, :2] / q[:, 2:]
    return float(np.median(np.linalg.norm(q - P[:, :2], axis=1)))


def best_shift(img, H) -> dict:
    """Where the rings fit best: +-40 px at 2 px, refined at 1 px. ~100 ms a
    camera on a Pi 5 — run it for the message when an alarm fires, never per round."""
    import cv2
    H = np.asarray(H, float)
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    mask = ((hsv[..., 1] > 90) & (hsv[..., 2] > 60)).astype(np.uint8)
    h, w = mask.shape
    ud, ut = ring_uv(H, 166.0), ring_uv(H, 103.0)

    def sc(uv, dx, dy):
        u, v = uv[:, 0] + dx, uv[:, 1] + dy
        ok = (u >= 0) & (u < w) & (v >= 0) & (v < h)
        return float(mask[v[ok].astype(int), u[ok].astype(int)].mean()) if ok.sum() >= 50 else float("nan")

    def both(dx, dy):
        a, b = sc(ud, dx, dy), sc(ut, dx, dy)
        return min(a, b) if a == a and b == b else -1.0
    best = (both(0, 0), 0, 0)
    for dx in range(-40, 41, 2):
        for dy in range(-40, 41, 2):
            s = both(dx, dy)
            if s > best[0] + 1e-9:
                best = (s, dx, dy)
    for dx in range(best[1] - 2, best[1] + 3):
        for dy in range(best[2] - 2, best[2] + 3):
            s = both(dx, dy)
            if s > best[0] + 1e-9:
                best = (s, dx, dy)
    return {"best": round(best[0], 3), "dx": best[1], "dy": best[2], "mm": round(shift_mm(H, best[1], best[2]), 1)}


def board_roi(H, shape, r: float = 185.0) -> tuple:
    uv = ring_uv(H, r)
    h, w = shape[:2]
    x0, y0 = np.clip(uv.min(0), 0, [w - 1, h - 1]).astype(int)
    x1, y1 = np.clip(uv.max(0), 0, [w - 1, h - 1]).astype(int)
    return int(x0), int(y0), int(x1), int(y1)


def phase_step(prev_gray, cur_gray, H) -> tuple:
    """(dx, dy, response) of the current board region against the previous reference's."""
    import cv2
    if prev_gray is None or cur_gray is None or prev_gray.shape != cur_gray.shape:
        return float("nan"), float("nan"), float("nan")
    x0, y0, x1, y1 = board_roi(H, cur_gray.shape)
    A = prev_gray[y0:y1, x0:x1].astype(np.float32)
    B = cur_gray[y0:y1, x0:x1].astype(np.float32)
    if A.size < 1000:
        return float("nan"), float("nan"), float("nan")
    win = cv2.createHanningWindow((A.shape[1], A.shape[0]), cv2.CV_32F)
    (dx, dy), resp = cv2.phaseCorrelate(A, B, win)
    return float(dx), float(dy), float(resp)


def position_words(az) -> str | None:
    """Where a camera sits around the board, seen from the oche (0 deg = right, 90 deg = top)."""
    if az is None or az != az:
        return None
    return POSITIONS[int(((float(az) + 22.5) % 360.0) // 45.0)]


def camera_label(cam, az=None) -> str:
    """'Camera 2 (lower left)': people count from one; the position is what survives a USB swap."""
    pos = position_words(az)
    return "Camera %d" % (int(cam) + 1) + (" (%s)" % pos if pos else "")


def az_dist(a: float, b: float) -> float:
    d = abs(float(a) - float(b)) % 360.0
    return min(d, 360.0 - d)


# ---- the rule (pure) ------------------------------------------------------------------------------

class DetectorState(TypedDict):
    """What the moved-camera detector keeps between restarts (state.json "detector")."""
    cal: Any                    # the calibration it measures against (an id from state.json)
    cams: dict[str, dict]       # per camera: {"base": [...], "streak": n, "moved": bool}


class Detector:
    """Per camera, per calibration: pass / fail / not judged, the baseline, the latched alarm."""

    def __init__(self, state: dict | None = None, abs_cut=None, rel_cut=None, base_n=None, persist=None):
        self.abs_cut = params.CAMFIT_ABS if abs_cut is None else abs_cut
        self.rel_cut = params.CAMFIT_REL if rel_cut is None else rel_cut
        self.base_n = params.CAMFIT_BASE_N if base_n is None else base_n
        self.persist = params.CAMFIT_PERSIST if persist is None else persist
        st = state if isinstance(state, dict) else {}
        self.state: DetectorState = {"cal": st.get("cal"), "cams": dict(st.get("cams") or {})}

    def reset(self, cal) -> list:
        """A new calibration: fresh state. Returns the cameras whose alarm it clears."""
        cleared = sorted(int(c) for c, v in self.state["cams"].items() if v.get("moved"))
        self.state = {"cal": cal, "cams": {}}
        return cleared

    def cam(self, cam) -> dict:
        return self.state["cams"].setdefault(str(cam), {"base": [], "streak": 0, "moved": False})

    def moved(self) -> list:
        return sorted(int(c) for c, v in self.state["cams"].items() if v.get("moved"))

    def observe(self, cal, cam, score, judged) -> dict:
        cleared = self.reset(cal) if cal != self.state["cal"] else []
        c = self.cam(cam)
        out = {"verdict": "not_judged", "alarm": False, "cleared": cleared, "base": None}
        if not judged or score is None or score != score:
            out["moved"] = c["moved"]
            return out
        if len(c["base"]) < self.base_n:
            c["base"].append(float(score))
        base = float(np.median(c["base"]))
        fail = score < self.abs_cut or score < base - self.rel_cut
        c["streak"] = c["streak"] + 1 if fail else 0
        out.update(verdict="fail" if fail else "pass", base=round(base, 4))
        if fail and not c["moved"] and c["streak"] >= self.persist:
            c["moved"] = True
            out["alarm"] = True
        out["moved"] = c["moved"]
        return out


class KeepsMoving:
    """Move events per physical camera, and the 'tighten its mount' verdict."""

    def __init__(self, events=None, announced=None, step_mm=None, bump_mm=None, n=None, days=None):
        self.events = [dict(e) for e in (events or []) if isinstance(e, dict)]
        self.announced = [dict(a) for a in (announced or []) if isinstance(a, dict)]
        self.step_mm = params.CAMFIT_STEP_MM if step_mm is None else step_mm
        self.bump_mm = params.CAMFIT_BUMP_MM if bump_mm is None else bump_mm
        self.n = params.CAMFIT_KEEPS_N if n is None else n
        self.days = params.CAMFIT_KEEPS_DAYS if days is None else days

    def add_round(self, ts: float, steps: dict, az: dict) -> list:
        """steps {cam: mm or None} at one reference; az {cam: azimuth}. Returns the events it adds."""
        new = []
        for cam, mm in steps.items():
            if mm is None or mm != mm or mm < self.step_mm:
                continue
            if any(o != cam and m is not None and m == m and m >= self.bump_mm for o, m in steps.items()):
                continue                                         # the board or the rig moved, not a mount
            a = az.get(cam)
            if a is None or a != a:
                continue
            e = {"ts": float(ts), "cam": int(cam), "az": round(float(a), 1), "mm": round(float(mm), 1)}
            self.events.append(e)
            new.append(e)
        self.events = [e for e in self.events if e["ts"] > ts - EVENTS_KEEP_S]
        return new

    def count(self, az, now: float) -> int:
        if az is None or az != az:
            return 0
        lo = now - self.days * 86400.0
        return sum(1 for e in self.events if lo < e["ts"] <= now and az_dist(e["az"], az) <= SAME_CAMERA_DEG)

    def fires(self, az, now: float) -> bool:
        return self.count(az, now) >= self.n

    def newly_announced(self, az, now: float) -> bool:
        """True once per physical camera per firing window (for the decision log)."""
        if not self.fires(az, now):
            return False
        lo = now - self.days * 86400.0
        if any(a["ts"] > lo and az_dist(a["az"], az) <= SAME_CAMERA_DEG for a in self.announced):
            return False
        self.announced = [a for a in self.announced if a["ts"] > now - EVENTS_KEEP_S]
        self.announced.append({"ts": float(now), "az": round(float(az), 1)})
        return True


# ---- the rig side: hook, worker, persistence, status ------------------------------------------------

def _atomic_write(path: str, text: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(text)
    os.replace(tmp, path)


class CameraFitChecker:
    """cal_fn() -> (calibration_id, {cam: H}, {cam: undistort spec}, {cam: azimuth}) | None."""

    def __init__(self, state_dir: str | None, cal_fn, elog=None, enabled: bool | None = None, live_id_fn=None,
                 cams=(0, 1, 2)):
        self.cams = tuple(cams)
        self.enabled = params.CAMFIT_ON if enabled is None else bool(enabled)
        #  -> the LIVE calibration id (st.calibration_id). Every reader compares the stored verdict
        # with it: an alarm raised under an older calibration says nothing about the one in use now
        # (a recalibration between games, a restart with an old state file). None = ask cal_fn.
        self._live_id_fn = live_id_fn
        self.state_dir = state_dir
        self._cal_fn = cal_fn
        self._elog = elog or (lambda *a, **k: None)
        self._q: queue.Queue = queue.Queue(maxsize=4)
        self._lock = threading.Lock()
        self._thread = None
        self.results: OrderedDict = OrderedDict()
        self.last: dict = {}                  # per cam: the last frame's reading (/status)
        self.prev_gray: dict = {}             # per cam: the previous non-dark reference, gray
        self.stats: dict[str, Any] = {"rounds": 0, "dropped": 0, "error": 0, "ms_p50": None}
        self._ms: list = []
        st = self._load()
        self.detector = Detector(st.get("detector"))
        self.keeps = KeepsMoving(st.get("events"), st.get("announced"))
        self.shift = {str(k): v for k, v in (st.get("shift") or {}).items()}
        self.prev_ts = {str(k): v for k, v in (st.get("prev_ts") or {}).items()}
        self._prev_from_disk: dict = {}
        self.last = {str(k): v for k, v in (st.get("last") or {}).items()}
        # per cam: the run of darts Step 3 served without it {"cal", "n", "since"}
        self.unused = {str(k): v for k, v in (st.get("unused") or {}).items() if isinstance(v, dict)}
        self.az: dict = {}

    # -- persistence (small, atomic; a corrupt file is fresh state) --
    def _path(self, name: str) -> str | None:
        return os.path.join(self.state_dir, name) if self.state_dir else None

    def _load(self) -> dict:
        p = self._path("state.json")
        if not p:
            return {}
        try:
            with open(p) as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self) -> None:
        p = self._path("state.json")
        if not p or self.state_dir is None:     # _path is None without a state_dir
            return
        try:
            os.makedirs(self.state_dir, exist_ok=True)
            _atomic_write(p, json.dumps({"v": 1, "detector": self.detector.state, "events": self.keeps.events,
                                         "announced": self.keeps.announced, "shift": self.shift, "prev_ts": self.prev_ts,
                                         "last": self.last, "unused": self.unused}))
        except OSError as e:
            self._elog("warn", where="camera_fit_save", err=str(e)[:200])

    def _prev(self, cam):
        """The previous non-dark reference of `cam`: in memory, else the copy on disk (a restart or a
        recalibration in between — most move events are across sessions)."""
        if cam in self.prev_gray:
            return self.prev_gray[cam]
        p = self._path("prev_cam%d.jpg" % cam)
        if p and os.path.exists(p):
            import cv2
            g = cv2.imread(p, cv2.IMREAD_GRAYSCALE)
            if g is not None:
                self.prev_gray[cam] = g
                self._prev_from_disk[cam] = float(self.prev_ts.get(str(cam)) or 0.0)
            return g
        return None

    def _keep_prev(self, cam, gray, ts) -> None:
        """Keep the reference in memory every round; write it to the data dir at most every
        DT_CAMFIT_SAVE_S (SD-card writes: ~100 KB a camera as JPEG)."""
        self.prev_gray[cam] = gray
        self._prev_from_disk.pop(cam, None)
        p = self._path("prev_cam%d.jpg" % cam)
        last = self.prev_ts.get(str(cam))
        if not p or self.state_dir is None or (last is not None and ts - float(last) < params.CAMFIT_SAVE_S):
            return
        try:
            import cv2
            os.makedirs(self.state_dir, exist_ok=True)
            ok, buf = cv2.imencode(".jpg", gray, [cv2.IMWRITE_JPEG_QUALITY, 90])
            if ok:
                tmp = p + ".tmp"
                with open(tmp, "wb") as f:
                    f.write(buf.tobytes())
                os.replace(tmp, p)
                self.prev_ts[str(cam)] = float(ts)
        except OSError:
            pass

    # -- the hook: never waits --
    def on_round(self, key: str, frames: dict, ts: float | None = None) -> None:
        if not self.enabled or not frames:
            return
        with self._lock:
            self.results[str(key)] = {"state": "pending"}
            while len(self.results) > 64:
                self.results.popitem(last=False)
        self._ensure_thread()
        try:
            self._q.put_nowait((str(key), dict(frames), time.time() if ts is None else ts))
        except queue.Full:
            self.stats["dropped"] += 1
            with self._lock:
                self.results[str(key)] = {"state": "dropped"}

    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=_worker, args=(weakref.ref(self), self._q),
                                                daemon=True, name="camera-fit")
                self._thread.start()

    def drain(self, timeout: float = 10.0) -> bool:
        t = time.time()
        while time.time() - t < timeout:
            if self._q.unfinished_tasks == 0:
                return True
            time.sleep(0.01)
        return False

    # -- the work (worker thread; tests and the replay call it directly) --
    def process(self, key: str, frames: dict, ts: float) -> dict:
        import cv2
        t0 = time.perf_counter()
        cal = None
        try:
            cal = self._cal_fn()
        except Exception as e:  # noqa: BLE001 — a broken calibration read is "not judged", never a pass
            self._elog("warn", where="camera_fit_cal", err=str(e)[:200])
        if not cal or not cal[0]:
            res = {"state": "done", "cal": None, "cams": {str(c): {"s": None, "j": False, "f": False, "m": False}
                                                          for c in self.cams}, "moved": [], "why": "no_calibration"}
            with self._lock:
                self.results[key] = res
            return res
        cal_id, Hs, specs, azs = cal
        self.az = {int(c): a for c, a in (azs or {}).items()}
        cams, alarms, cleared, steps = {}, [], [], {}
        for cam in self.cams:
            img, H = frames.get(cam), (Hs or {}).get(cam)
            j = judge_frame(img, H, (specs or {}).get(cam))
            v = self.detector.observe(cal_id, cam, j["s"], j["j"])
            cleared += v["cleared"]
            fail = v["verdict"] == "fail"
            cams[str(cam)] = {"s": j["s"], "j": j["j"], "f": fail, "m": bool(v["moved"])}
            if not j["j"]:
                cams[str(cam)]["why"] = j.get("why")
            rec = dict(self.last.get(str(cam)) or {})
            rec.update(score=j["s"], judged=j["j"], why=j.get("why"), fail=fail, ts=ts, base=v["base"])
            if j["j"]:
                rec["last_judged_ts"] = ts
                rec["judged_score"] = j["s"]      # the floor reads judged frames only
            self.last[str(cam)] = rec
            if v["alarm"]:
                alarms.append(cam)
            # registration against the previous non-dark reference (the keeps-moving events)
            if img is not None and H is not None and j.get("why") not in ("dark", "no_frame"):
                g = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
                prev = self._prev(cam)
                if prev is not None:
                    dx, dy, resp = phase_step(prev, g, H)
                    steps[cam] = shift_mm(H, dx, dy) if resp == resp and resp >= 0.3 else None
                    disk_ts = self._prev_from_disk.get(cam)
                    if disk_ts is not None and any(e["cam"] == cam and e["ts"] > disk_ts for e in self.keeps.events):
                        steps[cam] = None      # the saved copy predates a step already counted: not twice
                self._keep_prev(cam, g, ts)
        for c in sorted(set(cleared)):
            self.shift.pop(str(c), None)
            self.unused.pop(str(c), None)
            self._elog("camera_moved_cleared", cam=c, calibration_id=cal_id, reason="new_calibration")
        for cam in alarms:
            img, H = frames.get(cam), Hs.get(cam)
            try:
                bs = best_shift(img, H)
            except Exception as e:  # noqa: BLE001
                bs = {"err": str(e)[:100]}
            self.shift[str(cam)] = bs
            self._elog("camera_moved", cam=cam, label=camera_label(cam, self.az.get(cam)), calibration_id=cal_id,
                       score=cams[str(cam)]["s"], base=self.last[str(cam)].get("base"), shift_mm=bs.get("mm"),
                       round=key)
        new_events = self.keeps.add_round(ts, steps, self.az) if steps else []
        for e in new_events:
            if self.keeps.newly_announced(e["az"], ts):
                self._elog("camera_keeps_moving", cam=e["cam"], label=camera_label(e["cam"], e["az"]),
                           events=self.keeps.count(e["az"], ts), days=self.keeps.days)
        res = {"state": "done", "cal": cal_id, "cams": cams, "moved": self.detector.moved()}
        ms = (time.perf_counter() - t0) * 1000.0
        self._ms = (self._ms + [ms])[-200:]
        self.stats["rounds"] += 1
        self.stats["ms_p50"] = round(sorted(self._ms)[len(self._ms) // 2], 1)
        self._elog("camera_fit", round=key, calibration_id=cal_id, ms=round(ms, 1),
                   cams={c: {k: v for k, v in r.items() if k in ("s", "j", "f", "m", "why")} for c, r in cams.items()},
                   steps={str(c): (None if m is None else round(m, 1)) for c, m in steps.items()})
        with self._lock:
            self.results[key] = res
        self._save()
        return res

    # -- what the round's uploads carry, step 3 reads, /status shows --
    def _live_id(self):
        try:
            if self._live_id_fn is not None:
                return self._live_id_fn()
            cal = self._cal_fn()                 # no cheap getter: the calibration the checker judges with
            return cal[0] if cal else None
        except Exception:  # noqa: BLE001 — unknown live calibration: nothing stored applies to it
            return None

    def _current(self) -> bool:
        """The stored verdict describes the calibration in use right now."""
        live = self._live_id()
        return live is not None and live == self.detector.state.get("cal")

    def on_calibration(self, cal_id) -> None:
        """A calibration was saved or confirmed (routes/calibrate.sync_calibration): a new id clears
        every alarm at once — not at the next round's reference."""
        if not self.enabled or cal_id is None or cal_id == self.detector.state.get("cal"):
            return
        old = self.detector.state.get("cal")
        for c in self.detector.reset(cal_id):
            self._elog("camera_moved_cleared", cam=c, calibration_id=cal_id, previous=old, reason="new_calibration")
        self.shift, self.last, self.unused = {}, {}, {}
        self._save()

    def note_scored(self, withheld, ts: float | None = None) -> None:
        """Step 3 live served a dart without these cameras. A camera it used ends its run.
        In memory; the next round's save writes it (no SD-card write per dart)."""
        if not self.enabled:
            return
        ts = time.time() if ts is None else float(ts)
        live = self._live_id()
        out = {int(c) for c in (withheld or [])}
        with self._lock:
            for cam in self.cams:
                k = str(cam)
                r = self.unused.get(k)
                if cam not in out:
                    self.unused.pop(k, None)
                    continue
                if not r or r.get("cal") != live:
                    r = {"cal": live, "n": 0, "since": ts}
                r["n"] = int(r.get("n") or 0) + 1
                self.unused[k] = r

    def moved_cams(self) -> list:
        return self.detector.moved() if self.enabled and self._current() else []

    def stamp(self, key: str) -> dict:
        """context.camera_fit for the round's reference and darts. "pending" when the worker has not
        finished: the cameras already latched as moved are still named (known before the round)."""
        if not self.enabled:
            return {"state": "off"}
        with self._lock:
            r = self.results.get(str(key))
        live = self._live_id()
        if r and r.get("state") == "done":
            if r.get("cal") != live:            # judged under another calibration than the darts': unknown
                return {"state": "stale_calibration", "cal": live, "judged_cal": r.get("cal"), "moved": []}
            return {k: r[k] for k in ("state", "cal", "cams", "moved") if k in r}
        return {"state": (r or {}).get("state", "unknown"), "cal": live, "moved": self.moved_cams()}

    def status(self, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        moved = self.moved_cams()
        current = self._current()
        live = self._live_id()
        per = {}
        for cam in self.cams:
            rec = (self.last.get(str(cam)) or {}) if current else {}   # another calibration's reading: not shown
            az = self.az.get(cam)
            u = (self.unused.get(str(cam)) or {}) if cam in moved else {}
            if u.get("cal") != live:
                u = {}
            n = int(u.get("n") or 0)
            js = rec.get("judged_score", rec.get("score") if rec.get("judged") else None)
            far = cam in moved and js is not None and js < params.CAMFIT_FLOOR
            per[str(cam)] = {
                "label": camera_label(cam, az), "position": position_words(az),
                "azimuth": None if az is None else round(float(az), 1),
                "score": rec.get("score"), "judged": rec.get("judged"), "why": rec.get("why"),
                "fail": rec.get("fail"), "moved": cam in moved, "last_judged_ts": rec.get("last_judged_ts"),
                "shift_mm": (self.shift.get(str(cam)) or {}).get("mm") if current else None,
                "keeps_moving": bool(az is not None and self.keeps.fires(az, now)),
                "base": rec.get("base"), "unused_darts": n, "unused_since": u.get("since") if n else None,
                "severe": "unused" if n >= params.CAMFIT_SEVERE_DARTS else ("far_off" if far else None),
            }
        keeps = [int(c) for c, v in per.items() if v["keeps_moving"]]
        # Small on purpose: this rides every game view, and the hosted page's /status crosses a
        # 15 KiB tunnel. The worker's cost lives in the decision log (camera_fit ms) and .stats.
        return {"enabled": self.enabled, "calibration_id": live, "moved": moved,
                "keeps_moving": keeps, "severe": [int(c) for c, v in per.items() if v["severe"]], "cams": per}

    def health(self, now: float | None = None) -> dict:
        """The heartbeat's compact copy (detail.camera_fit)."""
        return compact(self.status(now))


def compact(s):
    """/status calibration.camera_fit -> the heartbeat's detail.camera_fit (None stays None)."""
    if not isinstance(s, dict):
        return None
    return {"cal": s.get("calibration_id"), "moved": s.get("moved"), "keeps_moving": s.get("keeps_moving"),
            "sev": s.get("severe"),
            "cams": {c: {"s": v.get("score"), "j": v.get("judged"), "m": v.get("moved"),
                         "lj": v.get("last_judged_ts"), "az": v.get("azimuth"), "mm": v.get("shift_mm")}
                     for c, v in (s.get("cams") or {}).items()}}


def _worker(ref, q) -> None:
    from trainer.perf import lower_thread_priority
    lower_thread_priority()                # never steals cycles from the detection path
    while True:
        try:
            item = q.get(timeout=IDLE_S)
        except queue.Empty:
            return
        try:
            owner = ref()
            if owner is not None:
                try:
                    owner.process(*item)
                except Exception as e:  # noqa: BLE001 — a check must never reach the board
                    owner.stats["error"] += 1
                    with owner._lock:
                        owner.results[item[0]] = {"state": "error"}
                    owner._elog("error", where="camera_fit", err="%s: %s" % (type(e).__name__, str(e)[:200]))
            del owner
        finally:
            q.task_done()


def on_round(round_dir, frames) -> None:
    """throw_store.new_round's hook: the round's reference frames, for the live checker if any."""
    chk = live()
    if chk is not None:
        try:
            chk.on_round(round_key(round_dir), frames)
        except Exception as e:  # noqa: BLE001 — a check must never stop a round from opening
            try:
                chk._elog("error", where="camera_fit_on_round", err="%s: %s" % (type(e).__name__, str(e)[:200]))
            except Exception:  # noqa: BLE001
                pass


def on_calibration(cal_id) -> None:
    """routes/calibrate.sync_calibration's hook: a saved / confirmed calibration clears the alarms."""
    chk = live()
    if chk is not None:
        try:
            chk.on_calibration(cal_id)
        except Exception as e:  # noqa: BLE001
            print("[camera_fit] reset on calibration failed: %s" % e, flush=True)


def safe_status(chk):
    """/status's reading, or None — a malformed state entry must never break the game view."""
    if chk is None:
        return None
    try:
        return chk.status()
    except Exception as e:  # noqa: BLE001
        print("[camera_fit] status unavailable: %s: %s" % (type(e).__name__, e), flush=True)
        return None


def live():
    ref = CHECKER
    return ref() if ref is not None else None


def stamp_for(round_dir):
    """context.camera_fit for a round's uploads; None when no checker runs (tests, tools)."""
    chk = live()
    return chk.stamp(round_key(round_dir)) if chk is not None else None


def round_key(round_dir) -> str:
    """'session-X/round-YYYY' — the key data/round_fit.json uses too."""
    p = str(round_dir).rstrip("/").split(os.sep)
    return "/".join(p[-2:])


def install(checker) -> None:
    global CHECKER
    CHECKER = weakref.ref(checker) if checker is not None else None


def cal_fn_for(ctx, cams=(0, 1, 2)):
    """The live calibration as the checker needs it, cached per calibration id."""
    cache: dict = {}

    def fn():
        cal_id = getattr(ctx.st, "calibration_id", None)
        if not cal_id:
            return None
        if cache.get("id") != cal_id:
            from calibration.frames import camera_azimuth_deg, composed, undistort_spec
            root = ctx.cal_root
            Hs, specs, azs = {}, {}, {}
            for c in cams:
                try:
                    Hs[c] = np.asarray(composed(root, c), float)
                    specs[c] = undistort_spec(root, c)
                    azs[c] = camera_azimuth_deg(root, c)
                except Exception:  # noqa: BLE001 — a camera without calibration is not judged
                    Hs[c], specs[c], azs[c] = None, None, None
            cache.clear()
            cache.update(id=cal_id, v=(cal_id, Hs, specs, azs))
        return cache["v"]
    return fn
