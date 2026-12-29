"""The detection seam: where a throw's board-mm contact comes from.

Today it's a manual tap (ManualThrowSource -> propose nothing, the UI captures the
tap). Later the trained tip-contact model fills it in (ModelThrowSource), and the
tap becomes a *correction*. A contact is always a board-mm (x, y) point, so nothing
downstream (game engine, scoring, storage, central submit) changes when the model
drops in. The /throw record keeps BOTH the model's guess and the human's confirmed
point -> that's the training signal.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional, Protocol, runtime_checkable

from model.constants import (CHANNEL_ORDER, CHANNEL_ORDER_LEGACY,   # torch-free shared constants
                             CHANNEL_ORDER_RIG, NORM_MM)


@dataclass
class Proposal:
    contact_mm: Optional[dict]      # {"x": float, "y": float} or None ("no marker proposed")
    source: str                     # "manual" | "model"
    confidence: float = 1.0
    # The model's belief was too flat to trust this guess (confidence < the threshold stamped in
    # the .onnx). SHADOW ONLY today: nothing changes because of it, it is recorded so we can see how
    # often it would fire on a real board before it starts interrupting anyone mid-game. The guess
    # is still proposed — a flagged dart is the most valuable correction we can collect, and
    # throwing it away would lose the evidence the gate exists to act on.
    uncertain: bool = False
    # The model does not know WHERE the dart is (confidence below the model's stamped
    # no_position_conf). The dart is REAL — motion fired — so it must still be recorded, but its
    # position must not become a score: the readout is the MEAN of the heatmap, so a diffuse belief
    # lands near the board CENTRE, and a dart recorded at the bull that was never there is a phantom.
    # The caller commits it like a bounce-out: score MISS, sector None, null contact, with
    # contact_mm KEPT as `model_contact_mm` evidence. NOT contact_mm=None — that means "no proposal"
    # and the auto /poll path drops the dart entirely, which is the missed-dart bug, not a fix.
    no_position: bool = False
    raw: dict = field(default_factory=dict)   # model debug (per-camera, heatmap peak, ...)


def _nopos_override(stamped: float) -> float:
    """DT_NOPOS_CONF: per-rig FIELD override for the model's stamped no-position cut.

    The stamp comes from the 129-throw holdout (±7pt CI); field specimens show
    correct proposals refused at conf 0.11 (inner-S20 scored MISS, the
    correction crosshair opened exactly on the spot). Lowering the cut on a rig
    turns the correction flow into a measurement of
    the cut from correction distance, not the holdout. Loud on purpose: a rig
    deviating from its model's own stamp must be visible in the journal."""
    raw = os.environ.get("DT_NOPOS_CONF", "")
    if raw == "":
        return stamped
    try:
        v = float(raw)
    except ValueError:
        print("[throw_source] DT_NOPOS_CONF=%r invalid — keeping stamp %.4f"
              % (raw, stamped), flush=True)
        return stamped
    print("[throw_source] no_position_conf OVERRIDDEN %.4f -> %.4f (DT_NOPOS_CONF)"
          % (stamped, v), flush=True)
    return v


@runtime_checkable
class ThrowSource(Protocol):
    # frames / prev_frames: {cam_index: BGR ndarray} (current throw, empty-board reference)
    def propose(self, frames: dict, prev_frames: dict | None = None) -> Proposal: ...


class ManualThrowSource:
    """v1: nothing to predict — the player taps the board, then confirms."""
    source = "manual"

    def propose(self, frames: dict, prev_frames: dict | None = None) -> Proposal:
        return Proposal(contact_mm=None, source="manual")


class CalibratedCameras:
    """A board whose cameras are not the three the board-plane model was built for. That model takes exactly
    three pictures and cannot run here: every dart is placed by the per-camera model (Step 3) and by the lines
    the cameras see, and both read the geometry from this source.

    `propose` is only asked when Step 3 gave no answer. The dart is real, so it is kept without a position
    instead of being dropped, and the camera lines may still place it."""
    source = "model"
    provenance: dict = {}

    def __init__(self, cal_dir: str, cams):
        self.cal_dir = cal_dir
        self.cams = tuple(cams)
        self.reload()

    def reload(self) -> None:
        """Pick up freshly written calibration.json files live (after /calibrate)."""
        from model.infer import load_homographies, load_undistort_specs
        self.Hc = load_homographies(self.cal_dir, self.cams)
        self.Ud = load_undistort_specs(self.cal_dir, self.cams)

    def geometry_for_shadow(self) -> tuple:
        """(Hc, Ud, phi): the board's own frame, so nothing is turned."""
        return self.Hc, self.Ud, 0.0

    def geometry_for_refiner(self) -> tuple:
        return self.Hc, self.Ud

    def propose(self, frames: dict, prev_frames: dict | None = None) -> Proposal:
        return Proposal(contact_mm=None, source="model", confidence=0.0, no_position=prev_frames is not None)


SERVED_BURST_AGG = "median3"      # how this build averages a camera's burst (monitor / capture.median_burst)


def check_burst_agg(meta: dict) -> None:
    """Refuse a model trained on pictures averaged another way than this rig serves. Absent = the
    3-frame median, every model so far. Same class as an unknown denoise or a wrong channel order:
    a silent mismatch costs accuracy with no error anywhere, so it must not load."""
    agg = (meta or {}).get("burst_agg") or SERVED_BURST_AGG
    if agg != SERVED_BURST_AGG:
        raise ValueError("this build averages %s; the model was trained on %s — it cannot be served "
                         "here (update the trainer, or publish a model trained on %s)"
                         % (SERVED_BURST_AGG, agg, SERVED_BURST_AGG))


class ModelThrowSource:
    """Run the trained tip-contact model on the captured frames and propose a board-mm
    contact for the UI to pre-place (tap = correction). Needs the empty-board reference
    (prev_frames) for the incremental diff.

    Backend is chosen by the weights extension: `.onnx` -> onnxruntime (light, fast,
    no torch — used on the Pi); anything else -> torch (the .pt checkpoint, on dev)."""
    source = "model"

    def __init__(self, weights: str, device: str = "cpu", cal_dir: str | None = None):
        import numpy as np
        self._np = np
        self.cal_dir = cal_dir
        self.onnx = weights.endswith(".onnx")
        if self.onnx:
            import onnxruntime as ort
            self.sess = ort.InferenceSession(weights, providers=["CPUExecutionProvider"])
            self.inp_name = self.sess.get_inputs()[0].name
            # The camera-channel convention travels INSIDE the model file. Absent = a model from
            # before the stamp, which was trained on physical (USB) camera order.
            meta = self.sess.get_modelmeta().custom_metadata_map or {}
            self.channel_order = meta.get("channel_order", CHANNEL_ORDER_LEGACY)
            check_burst_agg(meta)        # trained on the averaging this rig serves? (storage plan)
            # Pre-input denoise the model was TRAINED with (model.infer.DENOISE) — applied to the
            # frames at propose time so train and serve see the same pixels. Absent = raw frames
            # (every earlier model). An unknown name fails at propose, loudly.
            self.denoise = meta.get("denoise", "")
            # Confidence floor for auto-scoring, measured per-model at export and carried in the
            # file. Absent or 0.0 = no gate,
            # which is every model published before this. A rig must never hold this number
            # itself: confidence is not comparable between models (0.38 median on one, 0.55 on
            # another), so a rig-side constant would mean something different after every OTA.
            try:
                self.conf_threshold = float(meta.get("conf_threshold") or 0.0)
            except (TypeError, ValueError):
                self.conf_threshold = 0.0
            # Outside-the-board mass above which this model's dart is scored MISS, measured per
            # model at export. Absent or 0.0 =
            # no miss gate, i.e. score the point exactly as before — every earlier model.
            try:
                self.miss_threshold = float(meta.get("miss_mass_threshold") or 0.0)
            except (TypeError, ValueError):
                self.miss_threshold = 0.0
            # Below this confidence the model does not know WHERE the dart is, so the rig claims no
            # position at all (see propose). Measured per model at export
            # Absent or 0.0 = always claim a
            # position, which is every earlier published model.
            try:
                self.no_position_conf = float(meta.get("no_position_conf") or 0.0)
            except (TypeError, ValueError):
                self.no_position_conf = 0.0
            self.no_position_conf = _nopos_override(self.no_position_conf)
            # The warp geometry the weights were TRAINED at. The extent is baked into the pixels, so
            # the rig must rebuild the identical warp or the model reads an image it never saw —
            # silent, like a wrong channel order. Absent = (178.0, 448): every earlier model.
            try:
                self.input_extent = float(meta.get("input_extent_mm") or 0.0) or None
                self.input_size = int(meta.get("input_size_px") or 0) or None
            except (TypeError, ValueError):
                self.input_extent = self.input_size = None
            # The fourth output: the heatmap, G x G over +-heatmap_extent_mm. `field_mass` names the
            # reading the rig may make of it (trainer/field_mass.py). Absent = three outputs, no head,
            # which is every earlier exported model.
            self.field_mass = meta.get("field_mass", "")
            # Which diff patches the shaft-line input channels are fitted to. Baked into the training
            # pixels like the extent: a model trained on re-joined patches served the largest patch
            # alone reads lines it never saw, silently. Absent = largest, every earlier model.
            self.input_blob = (meta.get("input_blob") or "largest").strip().lower()
            self.burst_agg = (meta.get("burst_agg") or "median3").strip().lower()
            self.readout = (meta.get("readout") or "mean").strip()
            try:
                self.heatmap_grid = int(meta.get("heatmap_grid") or 0) or None
                self.heatmap_extent = float(meta.get("heatmap_extent_mm") or 0.0) or None
            except (TypeError, ValueError):
                self.heatmap_grid = self.heatmap_extent = None
        else:
            # A .pt checkpoint is the training side's format: it needs the network class, its
            # readout and PyTorch. A board (and the public tree) holds none of them.
            try:
                import torch
                from model.train_constants import TRAIN_FRAME
                from model.net import EXTENT as _HEAT_EXTENT, TipNet, soft_argmax, windowed_point
            except ImportError as e:
                raise RuntimeError(
                    "a .pt model file needs the training code and PyTorch, which are not here (%s) — "
                    "serve the exported .onnx file instead" % e) from e
            self._torch = torch
            self.device = device
            fine_head, ro_ext, ro_name, fr = False, None, "mean", None
            try:
                from model.seg_metric import _first_sidecar, resolve_fine_head, resolve_readout_extent
                sc = _first_sidecar(str(weights))
                fine_head = resolve_fine_head(str(weights))
                ro_ext = resolve_readout_extent(str(weights))
                ro_name = str(sc.get("readout") or "mean")
                fr = sc.get("frame")
            except Exception:
                sc = {}
            net = TipNet(fine_head=fine_head)
            net.load_state_dict(torch.load(weights, map_location=device, weights_only=True))
            net = net.to(device).eval()
            _win = int(ro_name[3:]) if (ro_name.startswith("win") and ro_name[3:].isdigit()) else None
            if _win is not None or ro_ext is not None:
                def _wrapped(x, return_heatmap=False, _n=net, _w=_win, _e=ro_ext):
                    _, p = _n(x, return_heatmap=True)
                    pt = windowed_point(p, _w, extent=_e) if _w is not None else soft_argmax(p, extent=_e)
                    return (pt, p) if return_heatmap else pt
                self.net = _wrapped
            else:
                self.net = net
            self.readout = ro_name
            if fr not in ("rig", "board"):
                try:
                    from model.data import cache_frame
                    fr = cache_frame()[0]
                except Exception:
                    fr = TRAIN_FRAME
            self.channel_order = CHANNEL_ORDER_RIG if fr == "rig" else CHANNEL_ORDER
            self.conf_threshold = 0.0               # a .pt has no metadata -> no gate
            self.miss_threshold = 0.0               # ditto: no miss gate off a bare .pt
            self.no_position_conf = 0.0             # ditto
            self.input_extent = float(sc["input_extent"]) if sc.get("input_extent") else None
            self.input_size = int(sc["input_size"]) if sc.get("input_size") else None
            self.field_mass = "heatmap_v1"
            self.heatmap_extent = float(ro_ext) if ro_ext else _HEAT_EXTENT
            self.heatmap_grid = None                 # known at the first forward (input / 8 or / 4)
            try:                                     # sidecar first, then the cache on this box
                from model.infer import cache_blob, cache_burst_agg, cache_denoise
                self.denoise = str(sc["denoise"]) if "denoise" in sc else cache_denoise()
                self.input_blob = str(sc.get("input_blob") or cache_blob())
                self.burst_agg = str(sc.get("burst_agg") or cache_burst_agg())
            except Exception:                        # no cache on this box -> defaults
                self.denoise = str(sc.get("denoise") or "")
                self.input_blob = str(sc.get("input_blob") or "largest")
                self.burst_agg = str(sc.get("burst_agg") or "median3")
        self._load_geometry()                       # needs channel_order -> must come after

    def _load_geometry(self) -> None:
        """(Re)load the board-plane homographies + coverage masks from the on-disk
        calibration.json files. Called at init and again by reload() after the trainer's
        /calibrate re-derives the geometry, so a freshly calibrated board takes effect
        without restarting the service."""
        from calibration.canonical import board_mm_to_canonical_affine
        from model.infer import (EXTENT, SIZE, camera_channels, coverage_masks, load_homographies,
                                 load_undistort_specs, rig_geometry)
        # The MODEL decides the warp, never this code's constants — a rig serving a wider-input model
        # with the default 178mm crop would silently feed it the wrong picture. A .pt or an unstamped
        # .onnx falls back to the historical values, which is what those weights were built at.
        input_extent = getattr(self, "input_extent", None)
        if input_extent:
            self.extent, self.size = float(input_extent), int(self.input_size or SIZE)
        else:
            from model.infer import cache_extent
            try:                                  # a bare .pt on a desktop: ask its cache
                self.extent, self.size = cache_extent() if not self.onnx else (EXTENT, SIZE)
            except Exception:
                self.extent, self.size = EXTENT, SIZE
        # Build the geometry the way THIS model was trained. The convention is stamped inside the
        # .onnx (model.constants.CHANNEL_ORDER*); earlier published models carry none and
        # mean "usb" = physical index order. Never guess: feeding the wrong camera into a channel
        # costs 18.6 points of exact score and raises no error anywhere.
        self.phi = 0.0
        if self.channel_order == CHANNEL_ORDER_RIG:
            # Rig frame: the rotation is baked into the homographies, so warping/coverage/lines all
            # land in the rig frame. The model then predicts in RIG mm — propose() rotates the point
            # back to board mm, because the board is what scoring and the player speak.
            self.Hc, self.order, self.phi = rig_geometry(self.cal_dir)
        else:
            self.Hc = load_homographies(self.cal_dir)
            self.order = ((0, 1, 2) if self.channel_order == CHANNEL_ORDER_LEGACY
                          else camera_channels(self.cal_dir))
        self.Ud = load_undistort_specs(self.cal_dir)
        self._H_board = None                    # the wire refiner's pixel -> board mm, built on first use
        self.cov = coverage_masks(self.Hc, self.order, self.extent, self.size)
        self.S = board_mm_to_canonical_affine(self.extent, self.size)
        self._build_head_matrix()
        print("[model] channel_order=%s -> cameras %s (rig phi=%.1f deg) | warp %.1fmm/%dpx (%.3f mm/px) | head=%s"
              % (self.channel_order, self.order, self.phi, self.extent, self.size,
                 2 * self.extent / self.size,
                 self.heatmap_grid if self.head_matrix is not None else "none"), flush=True)

    def _build_head_matrix(self, grid: int | None = None) -> None:
        """The cell-to-field matrix for THIS calibration's rotation (trainer/field_mass.py). Rebuilt
        with the geometry, so a /calibrate + reload() moves the fields with the pictures."""
        self.head_matrix = None
        grid = grid or getattr(self, "heatmap_grid", None)
        extent = getattr(self, "heatmap_extent", None)
        if getattr(self, "field_mass", "") == "heatmap_v1" and grid and extent:
            from trainer.field_mass import build_field_matrix
            self.heatmap_grid = int(grid)
            self.head_matrix = build_field_matrix(int(grid), float(extent), float(self.phi))

    def _head(self, heatmap, xy_board) -> dict | None:
        """The head's field, its mass, and the dot snapped into that field, or None without a map."""
        if heatmap is None:
            return None
        if getattr(self, "head_matrix", None) is None:
            self._build_head_matrix(int(heatmap.shape[-1]))
        matrix = self.head_matrix
        if matrix is None:
            return None
        if heatmap.size != matrix.shape[0]:   # a map of another grid: no head, never a lost dart
            return None
        from trainer.field_mass import read_fields, snap_into_field
        head = read_fields(heatmap, matrix)
        head["snapped_mm"] = snap_into_field({"x": float(xy_board[0]), "y": float(xy_board[1])}, head["field"])
        return head

    @property
    def provenance(self) -> dict:
        """What the installed .onnx says about itself — the same keys the registry stores, read
        back off the file actually running. Lets the settings pane show the frame and gate of the
        model in use, rather than of whichever registry row happens to share its name."""
        out = {"channel_order": self.channel_order,
               "denoise": getattr(self, "denoise", ""),
               "readout": getattr(self, "readout", "mean"),
               "conf_threshold": getattr(self, "conf_threshold", 0.0),
               "input_extent_mm": getattr(self, "extent", 178.0),
               "input_size_px": getattr(self, "size", 448),
               "miss_mass_threshold": getattr(self, "miss_threshold", 0.0),
               "no_position_conf": getattr(self, "no_position_conf", 0.0)}
        if getattr(self, "field_mass", ""):
            out["field_mass"] = self.field_mass
        if getattr(self, "input_blob", "largest") != "largest":
            out["input_blob"] = self.input_blob
        if getattr(self, "burst_agg", "median3") != "median3":
            out["burst_agg"] = self.burst_agg
        return out

    def reload(self) -> None:
        """Pick up freshly written calibration.json files live (after /calibrate)."""
        self._load_geometry()

    def geometry_for_shadow(self) -> tuple:
        """(Hc, Ud, phi) exactly as _load_geometry built them — read live, so a /calibrate + reload()
        reaches the next shadow job without a restart. The shadow worker snapshots the three when it
        takes a job."""
        return self.Hc, getattr(self, "Ud", None), float(self.phi)

    def geometry_for_refiner(self) -> tuple:
        """(H_board, Ud): every camera's pixel -> board mm homography and its undistort spec, the
        way model.build_wire_crops reads a calibration. Rebuilt after a /calibrate + reload()."""
        if getattr(self, "_H_board", None) is None:
            from calibration.frames import composed
            cal_dir = self.cal_dir
            if cal_dir is None:                   # a source without a calibration has no geometry
                raise RuntimeError("geometry_for_refiner: no calibration directory")
            self._H_board = {c: composed(cal_dir, c) for c in (0, 1, 2)}
        return self._H_board, getattr(self, "Ud", None)

    def propose(self, frames: dict, prev_frames: dict | None = None) -> Proposal:
        if prev_frames is None:
            return Proposal(contact_mm=None, source="model", confidence=0.0)
        from model.infer import throw_to_input
        inp = throw_to_input(frames, prev_frames, self.Hc, self.cov, self.S, order=self.order,
                             denoise=self.denoise, Ud=getattr(self, "Ud", None),
                             extent=self.extent, size=self.size,
                             blob=getattr(self, "input_blob", "largest"))
        inp = inp.astype(self._np.float32)[None] / 255.0     # (1, 9, H, W)
        conf = 1.0
        miss_mass = None
        heatmap = None
        if self.onnx:
            # dense outputs: onnxruntime's type allows a SparseTensor, this model has none
            outs = [self._np.asarray(o) for o in self.sess.run(None, {self.inp_name: inp})]
            xy = outs[0][0]
            if len(outs) > 1:                      # dual-output export: (pt, conf)
                conf = float(outs[1][0])
            if len(outs) > 2:                      # triple-output export: (pt, conf, miss_mass)
                miss_mass = float(outs[2][0])
            if len(outs) > 3:                      # four outputs: (.., heatmap), the head's map
                heatmap = self._np.asarray(outs[3][0], self._np.float32)
        else:
            with self._torch.no_grad():
                pt, p = self.net(self._torch.from_numpy(inp).to(self.device), return_heatmap=True)
            xy = pt.cpu().numpy()[0]
            conf = float(p.max().item())           # heatmap peak mass = how peaked the belief is
            heatmap = p[0].cpu().numpy()
        xy = xy * NORM_MM
        if self.phi:                            # rig-frame model -> back to board mm for scoring
            from model.infer import to_board_mm
            xy = to_board_mm(xy, self.phi)
        head = self._head(heatmap, xy)          # board frame: the matrix carries phi, the dot is rotated
        # the 83 masses ride beside the head, not in it: the head dict is stamped, an array is not
        q83 = head.pop("q83", None) if head else None
        thr = getattr(self, "conf_threshold", 0.0)
        npc = getattr(self, "no_position_conf", 0.0)
        if npc and conf < npc:
            # THE MODEL HAS NO IDEA. Claiming a point here is not a small error, it is an invented
            # dart: the readout is the MEAN of the heatmap, so a diffuse belief lands near the board
            # CENTRE — a dart 216.7mm out scored `25` at r=7.0mm on confidence
            # 0.043. Relabelling that as MISS at the point's ANGLE is not enough either; at this
            # confidence the angle is not knowable, and a wedge would still assert more than we have.
            # So: record the dart, claim no position. The caller commits it with confirmed=None,
            # which _commit already maps to a sector-less MISS with null contact — the same record a
            # bounce-out produces. "A dart was thrown and it is not on the board" is the whole of
            # what the model actually knows; a wedge or a radius would be invention, and nothing
            # invented may enter training as a position.
            #  The point rides along in contact_mm as EVIDENCE (stored as model_contact_mm, exactly
            # as a bounce keeps its detection). Do NOT "simplify" this to contact_mm=None: that is
            # the "no proposal" state, and routes/detect.py's auto /poll path returns event:False on
            # it, silently DROPPING a real dart — the missed-dart bug, not a fix for it.
            return Proposal(contact_mm={"x": float(xy[0]), "y": float(xy[1])},
                            source="model", confidence=conf, no_position=True,
                            uncertain=bool(thr and conf < thr),
                            raw={"miss_mass": miss_mass, "no_position": True})
        xy, gated = self._apply_miss_gate(xy, miss_mass)
        raw = {"miss_mass": miss_mass, "miss_gated": gated} if miss_mass is not None else {}
        if head is not None:
            raw["head"] = head
            if q83 is not None:
                raw["head_q83"] = q83               # for the wire refiner (trainer.pipeline.wire_refine)
        return Proposal(contact_mm={"x": float(xy[0]), "y": float(xy[1])},
                        source="model", confidence=conf,
                        uncertain=bool(thr and conf < thr), raw=raw)

    def _apply_miss_gate(self, xy, miss_mass):
        """Push the point out past the double wire when the heatmap says the dart left the board.

        The exported point is the soft-argmax = the MEAN of the heatmap, so a dart that landed off
        the board has its mass against the rim of the readout grid and the mean is dragged back
        inside. The mass outside the double ring does not have that problem, and separates real
        misses from real hits at AUC 0.948. So: the mass decides ON/OFF the board, the point's angle
        decides the WEDGE (87.3% exact on flagged misses), and only the radius is replaced.

        Rewriting the position rather than tagging the throw is deliberate. Every consumer — the
        score string, the label, the stats row, the training gold — derives from contact_mm through
        score_parts(), so a throw carrying score MISS with a position inside the board would be
        internally contradictory and would teach the next model the opposite of the truth.

        Returns (xy, gated). No third output, no stamped threshold, or a point already outside ->
        unchanged, which is exactly how every earlier model behaves.
        """
        thr = getattr(self, "miss_threshold", 0.0)
        if miss_mass is None or not thr or miss_mass < thr:
            return xy, False
        from calibration.board_model import DOUBLE_OUTER_MM
        from model.constants import MISS_NOMINAL_MM
        r = float(self._np.hypot(xy[0], xy[1]))
        if r > DOUBLE_OUTER_MM:                 # already a miss — keep the model's own radius
            return xy, False
        if r < 1e-6:                            # no direction to preserve; leave it alone
            return xy, False
        return xy * (MISS_NOMINAL_MM / r), True
