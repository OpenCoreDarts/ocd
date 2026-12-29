"""Step 3 (DT_STEP3, TipNet v2 step 3): CoarseVoteFinder -> PerCamTipNet -> WireRefiner.

The path without the old model (Stage 3 fast path + classical fallback):
  1. `CoarseVoteFinder` (~8 ms board-plane diff voting, zero TipNet v1, zero classical geometry)
     proposes top-2 candidate start points; `PerCamTipNet` (`data/percam_tipnet.onnx`) confirms the
     true peak directly on ~93% of darts without waiting for classical geometry at all.
  2. Only when `PerCamTipNet` rejects both coarse peaks (~7%) does the path fall back to classical
     geometry's `start_point` (its answer, else agreeing tip ends, else scattered tip ends). On a
     scattered `tips_any` start where `PerCamTipNet` rejects the median, individual on-board camera
     tip-ends (`r <= 210 mm`) are probed before scoring `MISS`.
  3. Per-calibration radial bias is applied to `PerCamTipNet`'s tip point, and `WireRefiner` picks
     the field with the old model's hints switched off (`hints=False`).

Three modes (`DT_STEP3`):
  off     disabled (reverts to legacy TipNet v1 + geometry + WireRefiner).
  shadow  runs on a worker thread at lowest priority AFTER the dart was decided and stamps
          `arb["step3"]`. Nothing served changes. `arb["refiner"]` is untouched.
  live    (default) serves Stage 3 synchronously as the primary detector (skips TipNet v1 and starts
          classical geometry lazily only on the ~7% fallback), with automatic fail-safe fallback on
          error or missing geometry. Set `DT_STEP3=shadow` or `off` to revert.

Stamp: state, mode, start (coarse | geom | tips_agree | tips_any | tips_probe | none), coarse_ms,
geom_ms, step3 (the detector's field), field, name (the field the path would score / scored), p,
served (the field the board proposed), ms / prep_ms / model_ms. The no-position MISS exit adds
tips_probed (tip ends probed one by one) and board_peak (the coarse vote's best score inside the double
ring, None without a finder). A maintainer tool reads the stamp.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

import math
import os
import queue
import threading
import time
import weakref
from collections import deque

from trainer import params

if TYPE_CHECKING:
    import numpy as np

MODES = ("off", "shadow", "live")
IDLE_S = 10.0              # the worker leaves after this long without a dart (and comes back with the next)
AGREE_MM = 15.0            # the tip-end rule the arbiter serves with (DT_GEOM_ARB_TIP_AGREE_MM)
TIPS_PROBE_MAX_R_MM = 210.0  # max radius for probing individual camera tip-ends on tips_any
BOARD_R_MM = 170.0           # the double ring's outer wire: past it a dart scores MISS


def parse_mode(raw: str | None, default: str = "live") -> str:
    v = (raw or "").strip().lower()
    if not v:
        return default
    if v in MODES:
        return v
    print("[step3] DT_STEP3=%r is not one of %s — using %s" % (raw, "/".join(MODES), default), flush=True)
    return default


def start_point(est, phi: float, bias: float, agree_mm: float = AGREE_MM) -> tuple[np.ndarray | None, str]:
    """(board point (2), source) without the old model: geometry's answer, radially shifted as it is
    served; else the median of the tip ends that agree (two within `agree_mm`); else of all of them;
    else (None, "none"). THE one derivation: model.eval_no_tipnet_replay calls it too."""
    import numpy as np
    from model.infer import to_board_mm
    from trainer.pipeline.geom_arbiter import _radial_shift, tip_set
    if est is not None and getattr(est, "answered", False) and getattr(est, "tip_mm", None) is not None:
        g = to_board_mm(est.tip_mm, phi) if phi else np.asarray(est.tip_mm, float)
        p = _radial_shift({"x": float(g[0]), "y": float(g[1])}, bias)
        return np.array([p["x"], p["y"]]), "geom"
    tips = tip_set(est, phi, bias) if est is not None else []
    if not tips:
        return None, "none"
    pts = np.array([[t["x"], t["y"]] for t in tips])
    med = np.median(pts, axis=0)
    near = pts[np.linalg.norm(pts - med, axis=1) <= agree_mm]
    if len(near) >= 2:
        return np.median(near, axis=0), "tips_agree"
    return med, "tips_any"


class Step3Shadow:
    def __init__(self, mode: str, model_path: str, refiner_path: str, geometry_fn, elog,
                 wait_geometry_s: float = 2.0, session_factory=None, refiner_factory=None,
                 margin_mm: float = 3.0, threads: int = 2,
                 cam_vert: bool | None = None, cam_vert_deadzone_deg: float | None = None):
        self.mode = mode if mode in MODES else "off"
        self.model_path, self.refiner_path = model_path, refiner_path
        self._geometry_fn = geometry_fn    #  -> (H_board {cam: px->board mm}, Ud) | None
        self._elog = elog
        self.wait_geometry_s = float(wait_geometry_s)
        self.margin_mm = max(0.0, float(margin_mm))
        self._threads = max(1, int(threads)) if self.mode == "live" else 1
        self._cam_vert = cam_vert
        self._cam_vert_deadzone_deg = cam_vert_deadzone_deg
        self._session_factory, self._refiner_factory = session_factory, refiner_factory
        self._wc = None
        self._net = self._ref = None
        self._coarse_cache: dict = {}
        self._q: queue.Queue = queue.Queue(maxsize=8)
        self._thread = None
        self._lock = threading.Lock()
        self._ms = deque(maxlen=200)
        self.stats: dict[str, Any] = {"mode": self.mode, "model": None, "n": 0, "ok": 0, "differs": 0, "no_start": 0,
                      "dropped": 0, "error": 0, "ms_p50": None, "geom_ms_p50": None}
        self._geom_ms = deque(maxlen=200)
        #  -> cameras the moved-camera check has flagged (trainer.camera_fit); their frames are left
        # out of the coarse vote, the per-camera tip and the refiner crops, and the stamp says so.
        self.withheld_fn = None
        # (withheld cameras) -> None: told on every dart Step 3 LIVE served (an empty list too), so the
        # moved-camera check knows scoring ran without a camera. Shadow tells nothing.
        self.scored_fn = None
        if self.mode != "off":
            self._check()

    def _disable(self, why: str) -> None:
        print("[step3] off: %s" % why, flush=True)
        self.mode = self.stats["mode"] = "off"
        self.stats["off_reason"] = why

    def _check(self) -> None:
        try:
            import importlib
            self._wc = importlib.import_module("model.wire_crops")
        except ImportError as e:
            self._disable("model.wire_crops is not installed (%s)" % e)
            return
        if self._session_factory is None:
            for p in (self.model_path, self.refiner_path):
                if not os.path.isfile(p):
                    self._disable("no model file at %s" % p)
                    return
        print("[step3] %s, model %s" % (self.mode, self.model_path), flush=True)

    @property
    def enabled(self) -> bool:
        return self.mode != "off" and self._wc is not None

    @property
    def is_live(self) -> bool:
        return self.mode == "live" and self.enabled

    def status(self) -> dict:
        return dict(self.stats)

    # -- the decide side: one enqueue, nothing waits --------------------------------------------
    def submit(self, frames, prev_frames, arb, served_mm, arbiter, job, no_position: bool = False) -> None:
        """Shadow-only: call after the dart is decided. `arb` gets its `step3` key now (a later
        fill replaces the value, the dict never grows from another thread). A no-position dart is
        served as a miss."""
        if self.mode != "shadow" or not self.enabled or arb is None or prev_frames is None:
            return
        from trainer.field_mass import FIELD_NAMES, MISS_FIELD, field_of
        if no_position:
            served = MISS_FIELD
        else:
            served = (field_of(float(served_mm["x"]), float(served_mm["y"]))
                      if served_mm and served_mm.get("x") is not None else None)
        arb["step3"] = {"state": "pending", "served": served,
                        "served_name": FIELD_NAMES[served] if served is not None else None}
        self.stats["n"] += 1
        self._ensure_thread()
        try:
            self._q.put_nowait((frames, prev_frames, arb, arbiter, job))
        except queue.Full:
            arb["step3"] = {**arb["step3"], "state": "dropped"}
            self.stats["dropped"] += 1

    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                # the worker holds only a weak reference and leaves after IDLE_S without work, so a
                # discarded pipeline (every test client) is not pinned by its thread (the CI fd lesson)
                self._thread = threading.Thread(target=_worker, args=(weakref.ref(self), self._q),
                                                daemon=True, name="step3-shadow")
                self._thread.start()

    def _run_item(self, item) -> None:
        try:
            self._one(*item)
        except Exception as e:  # noqa: BLE001 — a shadow must never reach the board
            item[2]["step3"] = {**item[2].get("step3", {}), "state": "error",
                                "err": "%s: %s" % (type(e).__name__, e)}
            self.stats["error"] += 1
            self._elog("error", where="step3", err=str(e)[:200])

    def _sessions(self):
        with self._lock:
            if self._net is None:
                if self._session_factory is not None:
                    refiner_factory = self._refiner_factory
                    if refiner_factory is None:     # tests inject the two stubs as a pair
                        raise TypeError("session_factory needs a refiner_factory")
                    self._net, self._ref = self._session_factory(self.model_path), refiner_factory(self.refiner_path)
                else:
                    wc = self._wc
                    if wc is None:          # only reached while enabled, which needs it
                        raise RuntimeError("model.wire_crops is not loaded")
                    self._net = wc.PerCamORT(self.model_path, threads=self._threads)
                    self._ref = wc.WireRefinerORT(self.refiner_path, threads=self._threads)
                    meta = self._net.sess.get_modelmeta().custom_metadata_map or {}
                    self.stats["model"] = meta.get("version") or os.path.basename(self.model_path)
            return self._net, self._ref

    def _coarse_finder(self, cal_key, H_board, Ud, frames):
        import numpy as np
        f0 = next((frames[c] for c in sorted(H_board) if frames.get(c) is not None), None)
        if f0 is None:
            return None
        hw = (int(f0.shape[0]), int(f0.shape[1]))
        h_sig = tuple((c, np.asarray(H_board[c], float).tobytes() if H_board[c] is not None else b"")
                      for c in sorted(H_board))
        key = (cal_key, hw, h_sig)
        finder = self._coarse_cache.get(key)
        if finder is None:
            if len(self._coarse_cache) >= 2:
                self._coarse_cache.clear()
            wc = self._wc
            if wc is None:                  # only reached while enabled, which needs it
                raise RuntimeError("model.wire_crops is not loaded")
            finder = wc.CoarseVoteFinder(H_board, Ud, frame_hw=hw)
            self._coarse_cache[key] = finder
        return finder

    def _cam_vert_cfg(self) -> tuple[bool, float]:
        en = bool(params.CAM_VERT) if self._cam_vert is None else bool(self._cam_vert)
        dz = (float(params.CAM_VERT_DEADZONE_DEG) if self._cam_vert_deadzone_deg is None
              else float(self._cam_vert_deadzone_deg))
        return en, max(0.0, dz)

    def _run_percam(self, frames, prev_frames, H_board, Ud, p0, net, *, p0_multiview: bool = False):
        """(point | None, usable views, model ms, certainty per crop row, turn per crop row). A row
        without a picture has certainty 0; the refiner's crops have the same rows."""
        import numpy as np
        wc = self._wc
        if wc is None:                      # only reached while enabled, which needs it
            raise RuntimeError("model.wire_crops is not loaded")
        cv_en, cv_dz = self._cam_vert_cfg()
        cr = wc.extract_cam_vert_crops(frames, prev_frames, H_board, p0, Ud,
                                       crop_size=wc.PERCAM_IN_SIZE, enabled=cv_en, deadzone_deg=cv_dz)
        views = [r for r in range(len(cr["cams"])) if cr["cam_meta"][r, 0] > 0.5]
        if not views:
            return None, 0, 0.0, None, cr.get("cam_angles")
        x = np.stack([wc.percam_input(cr["cur_crops"][c], cr["prev_crops"][c], cr["cam_meta"][c, 1:3])
                      for c in views])
        t2 = time.perf_counter()
        tip, _, conf = net.predict(x)
        ms = (time.perf_counter() - t2) * 1000.0
        pt = wc.percam_point(tip, conf, views, cr["origins"], cr["H_boards"], p0=p0, p0_multiview=p0_multiview)
        by_row = np.zeros(len(cr["cams"]))
        by_row[views] = np.asarray(conf, float)
        return pt, len(views), ms, by_row, cr.get("cam_angles")

    def _probe_tips_any(self, frames, prev_frames, H_board, Ud, tips, net):
        """Probe individual on-board camera tip-ends when the scattered tips_any median is rejected."""
        import numpy as np
        best_pt = best_conf = None
        best_score = -1.0
        total_ms = 0.0
        cams = 0
        last_angles = None
        for t in _probeable(tips):
            tp = np.array([float(t["x"]), float(t["y"])], dtype=np.float64)
            pt, c_n, m_ms, conf, c_ang = self._run_percam(frames, prev_frames, H_board, Ud, tp, net,
                                                          p0_multiview=False)
            total_ms += m_ms
            cams = max(cams, c_n)
            if c_ang is not None:
                last_angles = c_ang
            if pt is not None and conf is not None:
                sc = float(np.asarray(conf)[np.asarray(conf) >= 0.5].sum())
                if sc > best_score:
                    best_score = sc
                    best_pt, best_conf = pt, conf
        return best_pt, cams, total_ms, last_angles, best_conf

    def _evaluate(self, frames, prev_frames, arbiter, cal_key, job, start_geom_fn=None) -> dict:
        """Shared Stage-3 scoring core for both shadow and live modes. A camera flagged as moved
        (withheld_fn) is absent from every per-camera step: its tip point would be read through a
        calibration that no longer describes it. The classical 3-line path (job) is untouched."""
        withheld = []
        if self.withheld_fn is not None:
            try:
                withheld = sorted(int(c) for c in (self.withheld_fn() or []))
            except Exception:  # noqa: BLE001 — a broken check withholds nothing, as before it existed
                withheld = []
        if withheld:
            frames = {c: f for c, f in frames.items() if c not in withheld}
            prev_frames = {c: f for c, f in prev_frames.items() if c not in withheld}
        ev = self._evaluate_core(frames, prev_frames, arbiter, cal_key, job, start_geom_fn)
        if withheld:
            ev["withheld"] = withheld
        return ev

    def _evaluate_core(self, frames, prev_frames, arbiter, cal_key, job, start_geom_fn=None) -> dict:
        import numpy as np
        from trainer.field_mass import FIELD_NAMES, MISS_FIELD, field_of
        from trainer.pipeline.geom_arbiter import _radial_shift, tip_set
        geom = self._geometry_fn()
        if geom is None:
            return {"state": "no_geometry"}
        H_board, Ud = geom
        net, ref = self._sessions()
        bias = float(arbiter.bias_status(cal_key)["bias_mm"]) if arbiter is not None else 0.0

        t1 = time.perf_counter()
        model_ms = 0.0
        wait_ms = 0.0
        coarse_ms = None
        geom_ms = None
        est = None
        phi = 0.0
        tips: list = []
        src = "none"
        p3 = None
        raw_pt = None
        cams = 0
        cam_angles = None
        # cameras whose tip the per-camera model was sure of (conf >= 0.5, percam_point's
        # min_conf) for the point served. A "coarse" start can rest on ONE camera: the vote
        # scores one camera at its clip above min_score, and percam_point takes a single strong
        # view — so an early dart needs this count, not the start label.
        strong_cams = 0
        conf = None                 # per crop row, for the point served

        # 1. Stage-3 fast path (~93% of darts): CoarseVoteFinder -> PerCamTipNet (zero classical wait!)
        finder = self._coarse_finder(cal_key, H_board, Ud, frames)
        if finder is not None:
            tc = time.perf_counter()
            top2 = finder.locate_topk(frames, prev_frames, k=2)
            coarse_ms = round((time.perf_counter() - tc) * 1000.0, 1)
            for cand_pt, _ in top2:
                pt, cams, m_ms, conf, cam_angles = self._run_percam(frames, prev_frames, H_board, Ud, cand_pt, net,
                                                                    p0_multiview=True)
                model_ms += m_ms
                if pt is not None:
                    strong_cams = _n_strong(conf)
                    raw_pt = pt
                    sh = _radial_shift({"x": float(pt[0]), "y": float(pt[1])}, bias)
                    p3 = np.array([sh["x"], sh["y"]], dtype=np.float64)
                    src = "coarse"
                    break

        # 2. Classical geometry fallback (~7% of darts where PerCam rejected both coarse peaks)
        if p3 is None:
            tw = time.perf_counter()
            if job is None and start_geom_fn is not None:
                job = start_geom_fn()
            if job is not None and getattr(job, "thread", None) is not None:
                job.done.wait(self.wait_geometry_s)
                if job.done.is_set() and job.err is None:
                    est, phi = job.est, float(job.phi or 0.0)
                    geom_ms = round(float(job.ms), 1) if job.ms is not None else None
            wait_ms = (time.perf_counter() - tw) * 1000.0
            if geom_ms is not None:
                self._geom_ms.append(geom_ms)
                self.stats["geom_ms_p50"] = round(sorted(self._geom_ms)[len(self._geom_ms) // 2], 1)
            p0, src = start_point(est, phi, bias)
            if p0 is None:
                return {"state": "no_start", "start": src, "coarse_ms": coarse_ms, "geom_ms": geom_ms,
                        "job_reason": getattr(job, "reason", None)}
            tips = tip_set(est, phi, bias) if est is not None else []
            pt, cams, m_ms, conf, cam_angles = self._run_percam(frames, prev_frames, H_board, Ud, p0, net,
                                                                p0_multiview=(src in ("geom", "tips_agree")))
            model_ms += m_ms
            if pt is not None:
                strong_cams = _n_strong(conf)
                raw_pt = pt
                sh = _radial_shift({"x": float(pt[0]), "y": float(pt[1])}, bias)
                p3 = np.array([sh["x"], sh["y"]], dtype=np.float64)
            elif src in ("geom", "tips_agree"):
                p3 = p0
            else:
                # probe individual on-board camera tip-ends before calling MISS
                pr_pt, pr_cams, pr_ms, pr_ang, conf = self._probe_tips_any(frames, prev_frames, H_board, Ud,
                                                                           tips, net)
                model_ms += pr_ms
                cams = max(cams, pr_cams)
                if pr_ang is not None:
                    cam_angles = pr_ang
                if pr_pt is not None:
                    raw_pt = pr_pt
                    sh = _radial_shift({"x": float(pr_pt[0]), "y": float(pr_pt[1])}, bias)
                    p3 = np.array([sh["x"], sh["y"]], dtype=np.float64)
                    src = "tips_probe"
                else:
                    # Scattered tips_any AND PerCam rejected median + individual tips -> MISS.
                    # Stamped with what was looked at: the tip ends probed (0 = every one lay past
                    # TIPS_PROBE_MAX_R_MM) and the coarse vote's best score inside the double ring,
                    # which tells a dart-shaped change on the board from a dart stuck outside the
                    # scoring area. Serves nothing.
                    board_peak = _board_peak(finder, frames, prev_frames)
                    ms = max(0.0, (time.perf_counter() - t1) * 1000.0 - wait_ms)
                    wc_m = self._wc
                    cv_deg = wc_m.cam_vert_stamp(cam_angles) if wc_m is not None else None
                    return {"state": "ok", "start": src, "coarse_ms": coarse_ms, "geom_ms": geom_ms,
                            "p3": None, "raw_pt": None, "step3": MISS_FIELD, "field": MISS_FIELD,
                            "name": FIELD_NAMES[MISS_FIELD], "p": None, "cams": cams, "strong_cams": 0,
                            "tips_probed": len(_probeable(tips)), "board_peak": board_peak,
                            "ms": round(ms, 1), "model_ms": round(model_ms, 1),
                            "prep_ms": round(max(0.0, ms - model_ms), 1), "wait_ms": round(wait_ms, 1),
                            **({"cam_vert_deg": cv_deg} if cv_deg is not None else {})}

        step3_field = field_of(float(p3[0]), float(p3[1]))
        wc = self._wc
        if wc is None:                      # only reached while enabled, which needs it
            raise RuntimeError("model.wire_crops is not loaded")
        cv_en, cv_dz = self._cam_vert_cfg()
        summ = wc.stage1_summary((float(p3[0]), float(p3[1])), dot_mm=None, hints=False,
                                 geom_answered=(src == "geom"), est=est, tips=tips)
        rc = wc.extract_cam_vert_crops(frames, prev_frames, H_board, summ["p0_mm"], Ud,
                                       crop_size=wc.MODEL_IN_SIZE, enabled=cv_en, deadzone_deg=cv_dz)
        cv_deg = wc.cam_vert_stamp(rc.get("cam_angles")) or wc.cam_vert_stamp(cam_angles)
        field, p = step3_field, None
        ref_pick, gated, gate_rule = None, False, None
        thresh = float(params.WIRE_REFINER_MIN_P)
        if (rc["cam_meta"][:, 0] > 0.5).any():
            t3 = time.perf_counter()
            inputs = wc.refiner_inputs_from_summary(summ, rc)
            takes = getattr(ref, "n_views", None)
            if takes is not None:                   # more cameras than the model takes: the clearest ones
                inputs = wc.fit_views(inputs, takes, clarity=conf)
            out = ref.predict(inputs)
            model_ms += (time.perf_counter() - t3) * 1000.0
            k = int(out["probs"].argmax())
            f = int(summ["cands_k6"][k])
            if f >= 0:
                ref_pick, p = f, round(float(out["probs"][k]), 3)
                # the live refiner's rule (wire_refine.py): a change of field below
                # the probability that applies is stamped, not taken. A miss moved onto
                # the board needs the stricter onto-board floor. The ungated pick stays
                # in `ref_field` so old rows stay comparable.
                from trainer.pipeline.wire_refine import change_gated
                gated, gate_rule, thresh = change_gated(
                    step3_field, f, p, float(params.WIRE_REFINER_MIN_P),
                    float(params.WIRE_REFINER_MIN_P_ONTO_BOARD))
                field = step3_field if gated else f
        dist_stamp = {}
        if ref_pick is not None and p3 is not None and p is not None:
            # Shadow: log what a distance check would decide. The probability gate above still serves.
            from trainer import field_dist
            dist_stamp = field_dist.safe_shadow_stamp(
                float(p3[0]), float(p3[1]), int(ref_pick), p, step3_field,
                float(params.WIRE_REFINER_DIST_MM), thresh)
        ms = max(0.0, (time.perf_counter() - t1) * 1000.0 - wait_ms)
        return {"state": "ok", "start": src, "coarse_ms": coarse_ms, "geom_ms": geom_ms,
                "p3": p3, "raw_pt": raw_pt, "step3": step3_field, "field": field, "name": FIELD_NAMES[field],
                "ref_field": ref_pick, "gated": gated,
                **({"gate": gate_rule} if gated else {}),
                **({"cam_vert_deg": cv_deg} if cv_deg is not None else {}),
                "p": p, "cams": cams, "strong_cams": strong_cams, "ms": round(ms, 1),
                "model_ms": round(model_ms, 1),
                "prep_ms": round(max(0.0, ms - model_ms), 1), "wait_ms": round(wait_ms, 1),
                **dist_stamp}

    def _one(self, frames, prev_frames, arb, arbiter, job) -> None:
        stamp = dict(arb.get("step3") or {})
        cal_key = getattr(job, "cal_key", None)
        ev = self._evaluate(frames, prev_frames, arbiter, cal_key, job)
        state = ev["state"]
        if state == "no_geometry":
            arb["step3"] = {**stamp, "state": "no_geometry"}
            return
        if state == "no_start":
            stamp.update(start=ev["start"], coarse_ms=ev["coarse_ms"], geom_ms=ev["geom_ms"])
            if ev.get("withheld"):
                stamp["withheld"] = ev["withheld"]
            arb["step3"] = {**stamp, "state": "no_start"}
            self.stats["no_start"] += 1
            return
        res = {**stamp, **{k: v for k, v in ev.items() if k not in ("p3", "raw_pt")}}
        arb["step3"] = res
        self.stats["ok"] += 1
        if stamp.get("served") is not None and res["field"] != stamp["served"]:
            self.stats["differs"] += 1
        self._ms.append(float(res["ms"]))
        self.stats["ms_p50"] = round(sorted(self._ms)[len(self._ms) // 2], 1)
        self._elog("step3", **{k: v for k, v in res.items()})

    def score_live(self, frames, prev_frames, arbiter, cal_key=None, start_geom_fn=None):
        """Synchronous primary scoring for `DT_STEP3=live`. Returns `(served_mm, arb, no_position,
        confidence)` or `None` when unavailable/errored so the caller falls back to legacy propose."""
        if not self.is_live or frames is None or prev_frames is None:
            return None
        from trainer.field_mass import FIELD_NAMES, MISS_FIELD
        from trainer.pipeline.wire_refine import place_in_field
        self.stats["n"] += 1
        try:
            ev = self._evaluate(frames, prev_frames, arbiter, cal_key, job=None, start_geom_fn=start_geom_fn)
        except Exception as e:  # noqa: BLE001 — fail-safe: fall back to legacy path
            self.stats["error"] += 1
            self._elog("error", where="step3_live", err=str(e)[:200])
            return None
        state = ev["state"]
        if state == "no_geometry":
            return None
        if state == "no_start" and ev.get("job_reason") == "no_geometry":
            return None
        self._tell_scored(ev.get("withheld") or [])
        if state == "no_start":
            self.stats["no_start"] += 1
            stamp = {"mode": "live", "state": "no_start", "start": ev["start"],
                     "coarse_ms": ev["coarse_ms"], "geom_ms": ev["geom_ms"],
                     "served": MISS_FIELD, "served_name": FIELD_NAMES[MISS_FIELD]}
            if ev.get("withheld"):
                stamp["withheld"] = ev["withheld"]
            self._elog("step3", **stamp)
            return None, {"estimator": "step3", "step3": stamp}, True, 0.0
        p3 = ev["p3"]
        field = int(ev["field"])
        step3_field = int(ev["step3"])
        if p3 is None:
            served, npos = None, True
        else:
            base = {"x": float(p3[0]), "y": float(p3[1])}
            served = place_in_field(base, field, margin_mm=self.margin_mm) if field != step3_field else base
            npos = False
        stamp = {"mode": "live", "served": field, "served_name": FIELD_NAMES[field],
                 **{k: v for k, v in ev.items() if k not in ("p3", "raw_pt")}}
        raw_pt = ev.get("raw_pt")
        arb = {"estimator": "step3", "cal": cal_key, "step3": stamp}
        if raw_pt is not None:
            arb["step3_raw_mm"] = {"x": round(float(raw_pt[0]), 2), "y": round(float(raw_pt[1]), 2)}
        self.stats["ok"] += 1
        self._ms.append(float(stamp["ms"]))
        self.stats["ms_p50"] = round(sorted(self._ms)[len(self._ms) // 2], 1)
        self._elog("step3", **stamp)
        # The refiner's probability where it ran. Without one: a dart WITH a point (no usable crop
        # for the refiner) keeps 1.0 as before; the no-evidence MISS (scattered tip ends, every one
        # rejected, no point at all) is 0.0 like no_start above. It was 1.0, so a dart nothing was
        # seen of was held and stored as a sure miss (an S18 the player then corrected).
        if stamp.get("p") is not None:
            conf = float(stamp["p"])
        else:
            conf = 0.0 if p3 is None else 1.0
        return served, arb, npos, conf

    def _tell_scored(self, withheld) -> None:
        if self.scored_fn is None:
            return
        try:
            self.scored_fn(list(withheld))
        except Exception as e:  # noqa: BLE001 — a listener must never stop a dart
            self._elog("warn", where="step3_scored_fn", err=str(e)[:200])

    def drain(self, timeout: float = 5.0) -> bool:
        """Tests: wait until the queue is empty and the last job is stamped."""
        t = time.time()
        while time.time() - t < timeout:
            if self._q.unfinished_tasks == 0:
                return True
            time.sleep(0.01)
        return False


def _probeable(tips) -> list:
    """The tip ends probed one by one: on or near the board (r <= TIPS_PROBE_MAX_R_MM)."""
    return [t for t in tips if math.hypot(float(t["x"]), float(t["y"])) <= TIPS_PROBE_MAX_R_MM]


def _board_peak(finder, frames, prev_frames) -> float | None:
    """The coarse vote's best score inside the double ring (r <= BOARD_R_MM), or None without a
    finder. Its ceiling is 76 (each camera's map is capped at 40); a dart on the board scores near
    it, a dart stuck in the number ring or the surround does not reach it inside the double."""
    import numpy as np
    if finder is None:
        return None
    score = finder.score_map(frames, prev_frames)
    inside = (finder.gx * finder.gx + finder.gy * finder.gy) <= BOARD_R_MM * BOARD_R_MM
    return round(float(np.where(inside, score, 0.0).max()), 1)


def _n_strong(conf) -> int:
    """How many cameras' tips the per-camera model was sure of (percam_point's min_conf)."""
    import numpy as np
    return 0 if conf is None else int((np.asarray(conf, dtype=float) >= 0.5).sum())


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
                owner._run_item(item)
            del owner
        finally:
            q.task_done()
