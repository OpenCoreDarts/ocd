"""The wire refiner: a second look at the dart's field (DT_WIRE_REFINER).

Stage 1 (geometry, else the head backed by the cameras' tip ends) names a point. The refiner cuts
a small native-resolution picture around that point from every camera, before and after the dart,
and picks among the fields around it (model.wire_crops). It reads the real wires in the picture, so
it is right where a calibration that sits a few millimetres off puts the point on the wrong side
of a wire. On the 2,163 throws recorded after its training data ended it named the right field on
99.40 % against 95.84 % for what the boards answered live (three seeds, the same 13 throws wrong).

Three modes:
  off     nothing is computed.
  shadow  the answer is computed on its own thread and stamped beside the dart; nothing served
          changes and the decide path waits for nothing but the six small picture crops.
  serve   the decide waits for the answer until DT_WIRE_REFINER_DEADLINE_MS; where the refiner
          names another field with at least DT_WIRE_REFINER_MIN_P the served point moves into it. A change from a miss
          onto the board needs DT_WIRE_REFINER_MIN_P_ONTO_BOARD. A late answer serves stage 1
          and is stamped when it lands, so nothing is replaced after it was shown.

The stamp is `arb["refiner"]`: the field before and after, the probability, whether it was served,
and the time it took (pictures and model apart). `estimator` / `label_source` stay stage 1's, so
every reader of the arm and reading A/Bs can still score what stage 1 said on its own
(`base_field`, `base_mm`). An install without the model file, without onnxruntime or without
model.wire_crops (a slim image) turns the refiner off with one printed line.
"""
from __future__ import annotations

from typing import Any

import threading
import time
from collections import deque

MODES = ("off", "shadow", "serve")


def is_miss_field(field: int) -> bool:
    """A miss is any field the board scores 0 outside the double ring."""
    from trainer.field_mass import MISS_FIELD
    return int(field) == int(MISS_FIELD)


def change_threshold(first_field: int, ref_field: int, min_p: float,
                     min_p_onto_board: float) -> tuple[float, str]:
    """The probability a field change must reach, and the rule that set it.

    A change from a miss onto the board uses the stricter onto-board threshold; every
    other change uses min_p. The rule name is `onto_board` or `min_p`.
    """
    if (int(first_field) != int(ref_field)
            and is_miss_field(first_field) and not is_miss_field(ref_field)):
        return float(min_p_onto_board), "onto_board"
    return float(min_p), "min_p"


def change_gated(first_field: int, ref_field: int, p, min_p: float,
                 min_p_onto_board: float) -> tuple[bool, str | None, float]:
    """Whether a refiner field change is held back. Returns (gated, rule or None, threshold)."""
    thresh, rule = change_threshold(first_field, ref_field, min_p, min_p_onto_board)
    if int(first_field) == int(ref_field) or p is None:
        return False, None, thresh
    if float(p) < thresh:
        return True, rule, thresh
    return False, None, thresh


def parse_mode(raw: str | None, default: str = "shadow") -> str:
    """A typo in config.env must not flip the board: an unknown value keeps the default."""
    v = (raw or "").strip().lower()
    if not v:
        return default
    if v in MODES:
        return v
    print("[wire_refine] DT_WIRE_REFINER=%r is not one of %s — using %s" % (raw, "/".join(MODES), default),
          flush=True)
    return default


def place_in_field(base: dict, field: int, margin_mm: float = 3.0, dot: dict | None = None) -> dict:
    """Where the dart is drawn after the refiner named another field. The refiner picks a field,
    not a position, so the point is a guess: the model's own point when that already lies in the
    field, else stage 1's point moved the shortest way into the field and then `margin_mm` further
    in. Half a millimetre inside the wire (the bare snap) drew the dot on the wire, which read as
    the old field although the score was right."""
    import math
    from trainer.field_mass import field_of, snap_into_field
    if dot and field_of(float(dot["x"]), float(dot["y"])) == field:
        return {"x": float(dot["x"]), "y": float(dot["y"])}
    p = snap_into_field(base, field)
    dx, dy = p["x"] - float(base["x"]), p["y"] - float(base["y"])
    d = math.hypot(dx, dy)
    if d < 1e-6:
        return p
    for m in (margin_mm, margin_mm / 2.0, margin_mm / 4.0):      # a narrow field takes a smaller step
        q = {"x": p["x"] + dx / d * m, "y": p["y"] + dy / d * m}
        if m > 0 and field_of(q["x"], q["y"]) == field:
            return q
    return p


def _varint(b: bytes, i: int) -> tuple:
    v = shift = 0
    while True:
        c = b[i]
        i += 1
        v |= (c & 0x7F) << shift
        if not c & 0x80:
            return v, i
        shift += 7
        if shift > 63:
            raise ValueError("varint too long")


def onnx_metadata(path: str) -> dict:
    """The .onnx file's own metadata_props (ModelProto field 14), read straight from the protobuf: no
    onnx package on a board, and no onnxruntime session before the first dart. {} when the file is
    missing or unreadable — the heartbeat then says "unknown", never a guess."""
    try:
        with open(path, "rb") as f:
            b = f.read()
        out, i = {}, 0
        while i < len(b):
            key, i = _varint(b, i)
            field, wt = key >> 3, key & 7
            if wt == 0:
                _, i = _varint(b, i)
            elif wt == 1:
                i += 8
            elif wt == 5:
                i += 4
            elif wt == 2:
                n, i = _varint(b, i)
                if i + n > len(b):
                    raise ValueError("truncated")
                if field == 14:                   # StringStringEntryProto {1: key, 2: value}
                    e, j, kv = b[i:i + n], 0, {}
                    while j < len(e):
                        k2, j = _varint(e, j)
                        m, j = _varint(e, j)
                        kv[k2 >> 3] = e[j:j + m].decode("utf-8", "replace")
                        j += m
                    if 1 in kv:
                        out[kv[1]] = kv.get(2, "")
                i += n
            else:
                raise ValueError("wire type %d" % wt)
        return out
    except (OSError, ValueError, IndexError):
        return {}


class WireRefine:
    def __init__(self, mode: str, model_path: str, geometry_fn, elog, deadline_ms: float = 120.0,
                 threads: int = 2, session_factory=None, wait_shadow: bool = False,
                 margin_mm: float = 3.0, min_p: float = 0.6, min_p_onto_board: float | None = None):
        self.mode = mode if mode in MODES else "off"
        self.model_path = model_path
        self.model_id = None
        self.deadline_s = max(0.0, float(deadline_ms)) / 1000.0
        self._geometry_fn = geometry_fn          #  -> (H_board {cam: 3x3 px->board mm}, Ud) | None
        self._elog = elog
        self._threads = int(threads)
        self.margin_mm = max(0.0, float(margin_mm))
        self.min_p = float(min_p)                # a change below this probability is stamped, not served
        if min_p_onto_board is None:
            from trainer import params as _params
            min_p_onto_board = _params.WIRE_REFINER_MIN_P_ONTO_BOARD
        self.min_p_onto_board = float(min_p_onto_board)  # miss -> board uses this stricter floor
        # a board that commits each dart at once (no batch review) writes the stamp right away, so
        # shadow waits for its answer there too; with batch review the visit commits seconds later
        self.wait_shadow = bool(wait_shadow)
        self._session_factory = session_factory  # tests inject a stub with .predict(inputs)
        self._sess = None
        self._wc = None                          # model.wire_crops, imported once
        self._lock = threading.Lock()
        self._load_lock = threading.Lock()
        self._file_model = None                  # the file's own `version`, read once at _load
        self._ms = {k: deque(maxlen=200) for k in ("ms", "prep_ms", "model_ms")}
        self.stats: dict[str, Any] = {"mode": self.mode, "model": None, "n": 0, "flips": 0, "served": 0, "timeout": 0,
                      "error": 0, "skipped": 0, "low_p": 0, "ms_p50": None, "prep_ms_p50": None, "model_ms_p50": None,
                      "ms_max": None}
        if self.mode != "off":
            self._load()

    # -- loading --------------------------------------------------------------------------------
    def _disable(self, why: str) -> None:
        print("[wire_refine] off: %s" % why, flush=True)
        self.mode = "off"
        self.stats["mode"] = "off"
        self.stats["off_reason"] = why

    def _load(self) -> None:
        """Cheap checks only. The model itself loads with the first dart (_session), so a process
        that never sees a throw — every test client — opens no session and starts no threads."""
        try:
            import importlib
            self._wc = importlib.import_module("model.wire_crops")
        except ImportError as e:                 # the slim image ships no model code
            self._disable("model.wire_crops is not installed (%s)" % e)
            return
        if self._session_factory is None:
            import os
            if not os.path.isfile(self.model_path):
                self._disable("no model file at %s" % self.model_path)
                return
        self._file_model = onnx_metadata(self.model_path).get("version") or None
        print("[wire_refine] %s, deadline %.0f ms, model %s" % (self.mode, self.deadline_s * 1000.0, self.model_path),
              flush=True)

    def _session(self):
        """The model, loaded once. Raises when it cannot load; the caller turns the refiner off."""
        with self._load_lock:
            if self._sess is None:
                if self._session_factory is not None:
                    self._sess = self._session_factory(self.model_path)
                    self.model_id = getattr(self._sess, "model_id", None) or "test"
                else:
                    import os
                    wc = self._wc
                    if wc is None:          # only reached while enabled, which needs it
                        raise RuntimeError("model.wire_crops is not loaded")
                    self._sess = wc.WireRefinerORT(self.model_path, threads=self._threads)
                    meta = self._sess.sess.get_modelmeta().custom_metadata_map or {}
                    self.model_id = meta.get("version") or os.path.basename(self.model_path)
                self.stats["model"] = self.model_id
            return self._sess

    @property
    def enabled(self) -> bool:
        return self.mode != "off" and self._wc is not None

    def identity(self) -> dict:
        """Which refiner this board runs and how: the effective mode (off when it turned itself off)
        and the model id (the loaded session's, else the file's own metadata). What the heartbeat
        carries to central beside TipNet's model_version (trainer/telemetry.py)."""
        out = {"mode": self.stats.get("mode", self.mode),
               "model": self.stats.get("model") or (self._file_model if self.mode != "off" else None)}
        if self.stats.get("off_reason"):
            out["off_reason"] = self.stats["off_reason"]
        return out

    def status(self) -> dict:
        return dict(self.stats)

    # -- one dart -------------------------------------------------------------------------------
    def _note_ms(self, res: dict) -> None:
        with self._lock:
            for k, dq in self._ms.items():
                if res.get(k) is not None:
                    dq.append(float(res[k]))
                    self.stats[k + "_p50"] = round(sorted(dq)[len(dq) // 2], 1)
            if self._ms["ms"]:
                self.stats["ms_max"] = round(max(self._ms["ms"]), 1)

    def apply(self, frames, prev_frames, served_mm, proposal, arb, est=None, tips=()):
        """Call after the arbiter's finish(), with what it serves. Returns the point to serve: the
        same object unless the mode is `serve` and the refiner named another field in time."""
        wc = self._wc                            # never None while enabled
        if not self.enabled or wc is None or arb is None or served_mm is None or prev_frames is None:
            return served_mm
        from trainer.field_mass import FIELD_NAMES, field_of
        base = {"x": float(served_mm["x"]), "y": float(served_mm["y"])}
        base_field = field_of(base["x"], base["y"])
        stamp = {"mode": self.mode, "model": self.model_id, "state": "pending",
                 "base_field": base_field, "base_name": FIELD_NAMES[base_field]}
        arb["refiner"] = stamp                   # the key exists before any thread writes: later
        self.stats["n"] += 1                     # fills REPLACE its value, the dict never grows
        t0 = time.perf_counter()

        def fail(state, err=None):
            res = {**stamp, "state": state, **({"err": err} if err else {})}
            arb["refiner"] = res
            self.stats["error" if state == "error" else "skipped"] += 1
            if state == "error":
                self._elog("error", where="wire_refine", err=err)
            return served_mm

        try:
            geom = self._geometry_fn()
        except Exception:  # noqa: BLE001
            geom = None
        if geom is None:
            return fail("no_geometry")
        H_board, Ud = geom
        raw = (getattr(proposal, "raw", None) or {})
        try:
            summ = wc.stage1_summary(
                (base["x"], base["y"]), dot_mm=getattr(proposal, "contact_mm", None),
                no_position=bool(getattr(proposal, "no_position", False)),
                head=raw.get("head"), head_q83=raw.get("head_q83"),
                geom_answered=arb.get("estimator") == "geom", est=est, tips=tips)
            # the pictures are cut HERE, on the caller's thread: the frame buffers belong to the
            # decide, and six small remaps are the cheap part
            from trainer import params
            crops = wc.extract_cam_vert_crops(
                frames, prev_frames, H_board, summ["p0_mm"], Ud,
                crop_size=wc.MODEL_IN_SIZE,
                enabled=bool(params.CAM_VERT),
                deadzone_deg=max(0.0, float(params.CAM_VERT_DEADZONE_DEG)),
            )
            cv_deg = wc.cam_vert_stamp(crops.get("cam_angles"))
        except Exception as e:  # noqa: BLE001 — reported, never raised into the decide
            return fail("error", "%s: %s" % (type(e).__name__, e))
        cams = int((crops["cam_meta"][:, 0] > 0.5).sum())
        if cams == 0:
            return fail("no_view")
        prep_ms = (time.perf_counter() - t0) * 1000.0
        done = threading.Event()
        box: dict[str, Any] = {}                 # "res" (the stamp row) / "late", filled by run()

        def run():
            t1 = time.perf_counter()
            try:
                inputs = wc.refiner_inputs_from_summary(summ, crops)
                t2 = time.perf_counter()
                first = self._sess is None
                sess = self._session()
                if first:
                    t2 = time.perf_counter()      # the one-off load is not the model's time
                out = sess.predict(inputs)
                t3 = time.perf_counter()
                k = int(out["probs"].argmax())
                field = int(summ["cands_k6"][k])
                if field < 0:
                    box["res"] = {**stamp, "state": "invalid"}
                else:
                    p_ref = round(float(out["probs"][k]), 3)
                    from trainer import field_dist, params
                    # Shadow: what a distance check would decide. Serving still uses the probability gate.
                    _gated, _rule, thresh = change_gated(
                        base_field, field, p_ref, self.min_p, self.min_p_onto_board)
                    dist_stamp = field_dist.safe_shadow_stamp(
                        base["x"], base["y"], field, p_ref, base_field,
                        float(params.WIRE_REFINER_DIST_MM), thresh)
                    box["res"] = {**stamp, "model": self.model_id, "state": "ok", "field": field, "name": FIELD_NAMES[field],
                                  "p": p_ref, "flip": field != base_field,
                                  "served": False, "cams": cams,
                                  **({"cam_vert_deg": cv_deg} if cv_deg is not None else {}),
                                  "prep_ms": round(prep_ms + (t2 - t1) * 1000.0, 1),
                                  "model_ms": round((t3 - t2) * 1000.0, 1),
                                  "ms": round((t3 - t0) * 1000.0, 1),
                                  **dist_stamp}
            except Exception as e:  # noqa: BLE001
                box["res"] = {**stamp, "state": "error", "err": "%s: %s" % (type(e).__name__, e)}
                if self._sess is None:           # the model cannot load: say it once, then stand down
                    self._disable(box["res"]["err"])
            with self._lock:
                done.set()
                late = box.get("late")
            if late is not None or (self.mode == "shadow" and not self.wait_shadow):
                self._land(arb, box["res"], late=late is not None)

        threading.Thread(target=run, daemon=True, name="wire-refine").start()
        if self.mode == "shadow" and not self.wait_shadow:
            return served_mm
        left = self.deadline_s - (time.perf_counter() - t0)
        if not done.wait(max(0.0, left)):
            with self._lock:
                if not done.is_set():
                    box["late"] = True
                    arb["refiner"] = {**stamp, "state": "timeout"}
                    self.stats["timeout"] += 1
                    return served_mm
        res: dict[str, Any] = box["res"]
        gated, gate_rule, _thresh = (False, None, self.min_p)
        if res.get("state") == "ok":
            gated, gate_rule, _thresh = change_gated(
                res["base_field"], res["field"], res.get("p"), self.min_p, self.min_p_onto_board)
        if self.mode == "serve" and res["state"] == "ok" and res["flip"] and gated:
            # Unsure: the pictures did not settle it (on a board they did not even
            # contain the dart, stage 1's point was on the far side of the board, p 0.52).
            # Stage 1 is served and the answer is stamped.
            res = {**res, "low_p": True, "gate": gate_rule}
            box["res"] = res
            self.stats["low_p"] = self.stats.get("low_p", 0) + 1
            self._land(arb, res)
            return served_mm
        if self.mode == "serve" and res["state"] == "ok" and res["flip"]:
            res = {**res, "served": True,
                   "base_mm": {"x": round(base["x"], 2), "y": round(base["y"], 2)}}
            box["res"] = res
            self._land(arb, res)
            self.stats["served"] += 1
            dot = None if getattr(proposal, "no_position", False) else getattr(proposal, "contact_mm", None)
            return place_in_field(base, res["field"], self.margin_mm, dot=dot)
        self._land(arb, res)
        return served_mm

    def _land(self, arb, res, late=False):
        """File one answer: the stamp, the counters, the decision log."""
        if late:
            res = {**res, "late": True}          # what it would have said; stage 1 was served
        arb["refiner"] = res
        if res["state"] == "ok":
            if res.get("flip"):
                self.stats["flips"] += 1
            self._note_ms(res)
        elif res["state"] == "error":
            self.stats["error"] += 1
        self._elog("wire_refine", **{k: v for k, v in res.items() if k != "base_mm"})
