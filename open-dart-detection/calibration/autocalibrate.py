"""Orchestrate empty-board calibration for one camera and persist calibration.json.


**Junction blueprint** — wire∩metal free ellipse for double outer, multi-radius
anchors, one H.

Do **not** derive double from triple (same-centre scale) or run the old
colour/metal radial refine that optimised wire headline score while parking
rings mid-single.

Undistort (checkerboard JSON) is **off by default**: board-measured k≈0 on
OV9732s, and cam0's high-order poly inflates a differently-aimed framing.
Opt in with ``use_undistort=True`` (sanity-gated).
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from calibration.io_util import averaged_empty_board, CALIB_OUT
from calibration.orientation import resolve_orientation
from calibration.undistort import prepare_board_image


class CalibrationError(RuntimeError):
    """The solver found no answer in this picture. `code` says where it stopped, `wires` how many it had by then."""

    def __init__(self, message: str, code: str = "solver_failed", wires: int | None = None):
        super().__init__(message)
        self.code, self.wires = code, wires


def calibrate_camera_from_image(
    img: np.ndarray,
    cam: int,
    out_root=None,
    overlay_root=None,
    *,
    use_undistort: bool = False,
) -> dict:
    """Detect structure, solve board-plane H (blueprint), resolve orientation, persist.

    `img` is a uint8 RGB frame (720×1280), **raw camera pixels**.
    Persists under `out_root` (default CALIB_OUT = data/calibration_out/, gitignored
    scratch). The pinned data/calibration/ anchor is refused as a target — fail
    BEFORE the solve, not after minutes of work.
    """
    from calibration.io_util import _refuse_anchor_write
    _refuse_anchor_write(Path(out_root or CALIB_OUT), "calibration.json (cam %s)" % cam)
    from calibration.align_blueprint import align_blueprint
    from calibration.wire_color_check import check_homography_colors

    overlay_root = overlay_root if overlay_root is not None else out_root
    work, pixel_space, ud_spec, ud_gate = prepare_board_image(
        img, cam, use_undistort=use_undistort,
    )

    # Blueprint runs on the already-chosen pixel space (skip internal undistort).
    bp = align_blueprint(
        work,
        cam=cam,
        try_pnp=False,
        phase_refine=True,
        overlay_root=overlay_root,
        already_prepared=True,
        pixel_space=pixel_space,
    )
    if not bp.get("ok"):
        raise CalibrationError(f"cam{cam}: blueprint failed: {bp.get('why')}",
                               bp.get("code") or "solver_failed", bp.get("n_wires"))

    H_rot = bp["H"]
    err = float(bp["reproj_mm"])
    # Orientation OCR warps via H — same pixel space as the solve.
    H_final, k, conf, resolved = resolve_orientation(work, H_rot)

    # The on-screen picture: the rigid model projected back through the SOLVED H.
    # stage1/stage2 only ever showed the solver's inputs (blobs, wire peaks), so the calibrate
    # pane looked identical whether the solve was good or parked mid-single. This is the view
    # that answers "did it work" — rings either sit on the metal or they visibly do not.
    try:
        from calibration.align_blueprint import project_model_overlay
        from calibration.io_util import save_overlay
        save_overlay(cam, "stage3_blueprint", project_model_overlay(work, H_final),
                     root=overlay_root)
    except Exception as e:      # a debug picture must never fail a calibration
        print("[calibration] cam%s: blueprint overlay not written (%s)" % (cam, e), flush=True)

    from calibration.wire_color_check import ring_gate_summary, wire_color_flips
    colors = check_homography_colors(work, H_final)
    ring_summary = ring_gate_summary(colors.get("rings") or {})

    res = {
        "camera": cam,
        "homography": [float(v) for v in np.asarray(H_final).ravel()],
        "reproj_error_mm": err,
        "orientation": {"k": int(k), "confidence": float(conf), "resolved": bool(resolved)},
        "wires": {
            "n_detected": int(bp.get("n_wires", 0)),
            "n_interpolated": 0,  # blueprint never invents correspondences
            "n_anchors": int(bp.get("n_anchors", 0)),
        },
        "blueprint": {
            "method": bp.get("method"),
            "double_source": bp.get("double_source"),
            "n_junctions": bp.get("n_junctions"),
            "junction_residual_mean": bp.get("junction_residual_mean"),
            "phase_deg": bp.get("phase_deg"),
        },
        "rings_gate": ring_summary,
        "wire_colors": wire_color_flips(colors.get("radial") or {}),
        "pixel_space": pixel_space,
        "undistort_gate": ud_gate,
    }
    # Image-space bull + wire∩ring pixels used for the solve — kept so
    # /calibrate/verify can score named board landmarks without re-deriving
    # from H alone (see calibration/landmarks.py).
    try:
        from calibration.landmarks import anchors_from_blueprint
        anc = anchors_from_blueprint(bp)
        if anc is not None:
            res["anchors"] = anc
    except Exception as e:
        print("[calibration] cam%s: anchors not stamped (%s)" % (cam, e), flush=True)
    if ud_spec is not None and pixel_space == "undistorted":
        res["undistort"] = ud_spec

    out_dir = Path(out_root or CALIB_OUT) / f"cam{cam}"
    out_dir.mkdir(parents=True, exist_ok=True)
    # Drop non-serialisable keys if any slipped in
    (out_dir / "calibration.json").write_text(json.dumps(res, indent=2))
    return res


def calibrate_camera(cam: int, out_root=None, *, use_undistort: bool = False) -> dict:
    """Calibrate one camera from the certified averaged empty-board image."""
    img = averaged_empty_board(cam)
    return calibrate_camera_from_image(
        img, cam, out_root=out_root, use_undistort=use_undistort,
    )


if __name__ == "__main__":
    for c in (0, 1, 2):
        r = calibrate_camera(c)
        ori = r["orientation"]
        w = r["wires"]
        rg = r.get("rings_gate") or {}
        dt = rg.get("double_outer", {})
        tt = rg.get("triple_outer", {})
        print(
            f"cam{c}: reproj={r['reproj_error_mm']:.2f}mm "
            f"wires={w['n_detected']} junctions={r['blueprint'].get('n_junctions')} "
            f"ring T/D flips={tt.get('flips')}/{dt.get('flips')} "
            f"space={r['pixel_space']} "
            f"orientation k={ori['k']} conf={ori['confidence']:.2f} resolved={ori['resolved']}"
        )
