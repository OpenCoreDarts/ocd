"""Multi-view triangulation scorer.

Builds per-camera extrinsics (solvePnP + T20 orientation), then triangulates
dart-tip pixel observations from multiple cameras to get a 3D board point and
derive the dart score.

Public API
----------
TriangulationScorer
    .score_anchor(tips_per_cam) -> dict

run()
    Reproduce the per-anchor + AGG report from validation_tips.json.

__main__
    Prints the same report (``python3 -m calibration.triangulate``).

Per-camera intrinsics
---------------------
Real per-camera intrinsics are loaded automatically via
``calibration.intrinsics.load_for_camera(cam)`` when a checkerboard solve
is present under the board data dir or ``calibration/intrinsics/cam{N}.json``
(see calibration/checkerboard/).

Without those files the code falls back to ``estimated_ov9732()`` (fx≈940,
zero distortion), reproducing the original behaviour exactly.
"""
import json
import math
from pathlib import Path

import cv2
import numpy as np

from calibration.board_model import score_at
from calibration.extrinsics import build_camera_extrinsics, ray_to_board
from calibration.intrinsics import load_for_camera
from calibration.io_util import LEGACY_ANCHOR_DIR

# Reads the FROZEN anchor's tips (pin-adjacent artifact), not solver scratch.
_TIPS_PATH = Path(LEGACY_ANCHOR_DIR) / "validation_tips.json"
_N_CAMS = 3

# Hybrid-scorer gates: a view's line participates only above this confidence,
# and a camera pair only above the plane dihedral angle (see
# triangulate_dart_line).  The confidence threshold is tuned against the
# certified anchors' measured line confidences (D19 max 0.49; most views
# 0.1-0.35).
# _MIN_PAIR_ANGLE_DEG=45 is measurement-driven: on D19 the two cam2
# pairs see only the dart's flight (conf 0.26) and meet at 34.8/37.4 deg, while
# the clean cam0-cam1 pair meets at 72.1 deg.  Gating at 45 deg drops the two
# flight-contaminated cam2 pairs and keeps the single clean pair -- with one
# surviving pair spread_mm is 0.0 BY DEFINITION (no cross-check), so accuracy
# evidence comes from scoring: the retained-pair contact fixes T12/T20, but D19
# still lands at r~=219 mm (MISS) under estimated intrinsics.  Confidence alone
# can't separate these: dropping cam2 via conf also kills T12's only pair.
_LINE_CONF_THRESH = 0.2
_MIN_PAIR_ANGLE_DEG = 45.0


def _load_validation_tips() -> list[dict]:
    return json.loads(_TIPS_PATH.read_text())


# Core triangulation (can be used independently of the full scorer)

def triangulate_point(
    P_matrices: list[np.ndarray],
    pixels: list,
    K: np.ndarray,
    dist: np.ndarray,
    K_per_cam: list[np.ndarray] | None = None,
    dist_per_cam: list[np.ndarray] | None = None,
) -> tuple[np.ndarray, float]:
    """Triangulate a 3D point from observations in ≥2 cameras.

    For every pair of cameras, run cv2.triangulatePoints on the undistorted
    pixel coordinates and collect the resulting 3D points.  The final estimate
    is the mean over all pairs.

    Parameters
    ----------
    P_matrices: list of (3×4) projection matrices, one per camera.
    pixels: list of [u, v] pixel observations, same length as P_matrices.
                   Use ``None`` for cameras with no observation.
    K: (3×3) camera matrix — used when ``K_per_cam`` is None
                   (shared / estimated intrinsics, backward-compatible path).
    dist: distortion coefficients — used when ``dist_per_cam`` is None.
    K_per_cam: optional list of per-camera (3×3) matrices.  When provided,
                   ``K`` is ignored; each camera's own matrix is used for
                   undistortion.
    dist_per_cam: optional list of per-camera distortion coefficient arrays.
                   Must be provided together with ``K_per_cam``.

    Returns
    -------
    point_3d: (3) mean 3D point (mm).
    spread: max distance from the mean over all pairs (mm, 2D in board plane).
    """
    present = [i for i, px in enumerate(pixels) if px is not None]
    if len(present) < 2:
        raise ValueError("Need at least 2 camera observations to triangulate.")

    def _undistort(cam_idx: int, px) -> np.ndarray:
        k = K_per_cam[cam_idx] if K_per_cam is not None else K
        d = dist_per_cam[cam_idx] if dist_per_cam is not None else dist
        return cv2.undistortPoints(
            np.array(px, dtype=np.float64).reshape(1, 1, 2),
            k, d, P=k,
        ).reshape(2, 1)

    pts3d = []
    for ii in range(len(present)):
        for jj in range(ii + 1, len(present)):
            c1, c2 = present[ii], present[jj]
            p1 = _undistort(c1, pixels[c1])
            p2 = _undistort(c2, pixels[c2])
            X = cv2.triangulatePoints(P_matrices[c1], P_matrices[c2], p1, p2)
            X = (X[:3] / X[3]).flatten()
            pts3d.append(X)

    pts3d = np.array(pts3d)
    point_3d = pts3d.mean(axis=0)
    spread = (
        float(np.linalg.norm(pts3d[:, :2] - point_3d[:2], axis=1).max())
        if len(pts3d) > 1 else 0.0
    )
    return point_3d, spread


# Dart-line (3D axis) triangulation

def back_project_line(
    K: np.ndarray,
    dist: np.ndarray,
    R: np.ndarray,
    t: np.ndarray,
    line_pt,
    line_dir,
) -> tuple[np.ndarray, np.ndarray]:
    """Back-project a 2D image line to the 3D plane that contains it.

    The plane passes through the camera centre and contains every 3D point
    that projects onto the 2D line — in particular the dart's 3D axis.

    Parameters
    ----------
    K, dist: camera intrinsics (as in ray_to_board).
    R, t: world→camera extrinsics.
    line_pt: [x, y] a point on the 2D line (pixels).
    line_dir: [dx, dy] the 2D line direction (need not be unit length).

    Returns
    -------
    (C, n) — camera centre (3) and unit plane normal (3), world coords.
    """
    p1 = np.asarray(line_pt, dtype=np.float64)
    d2 = np.asarray(line_dir, dtype=np.float64)
    if np.linalg.norm(d2) < 1e-12:
        raise ValueError("degenerate 2D line (zero-length direction)")
    p2 = p1 + 100.0 * d2 / np.linalg.norm(d2)

    Kinv = np.linalg.inv(K)
    C = (-R.T @ np.asarray(t).reshape(3, 1)).flatten()

    rays = []
    for px in (p1, p2):
        u = cv2.undistortPoints(
            px.reshape(1, 1, 2), K, dist, P=K
        ).reshape(2)
        d = (R.T @ (Kinv @ np.array([u[0], u[1], 1.0]))).flatten()
        rays.append(d / np.linalg.norm(d))

    n = np.cross(rays[0], rays[1])
    n_norm = np.linalg.norm(n)
    if n_norm < 1e-12:
        raise ValueError("rays are parallel — cannot form a plane")
    return C, n / n_norm


def triangulate_dart_line(
    planes: list,
    min_angle_deg: float = 10.0,
) -> tuple[np.ndarray, float, int] | None:
    """Intersect per-camera dart planes to recover the board contact point.

    For every well-conditioned pair of planes: the dart's 3D axis is the
    plane intersection line; its intersection with the board plane (z=0) is
    the contact point.  The result is the mean contact over pairs.

    Parameters
    ----------
    planes: list (len = n cams) of (C, n) tuples from
                    back_project_line, or None for cameras without a
                    confident line.
    min_angle_deg: pairs whose planes meet at less than this dihedral angle
                    are rejected as ill-conditioned.

    Returns
    -------
    (contact_3d, spread_mm, n_pairs) — contact_3d has z == 0 exactly;
    spread_mm is the max XY deviation of per-pair contacts from the mean
    (same metric as triangulate_point).  None if fewer than 2 planes are
    available or no pair survives the gates.
    """
    present = [i for i, pl in enumerate(planes) if pl is not None]
    if len(present) < 2:
        return None

    min_sin = math.sin(math.radians(min_angle_deg))
    contacts = []
    for ii in range(len(present)):
        for jj in range(ii + 1, len(present)):
            C1, n1 = planes[present[ii]]
            C2, n2 = planes[present[jj]]
            axis = np.cross(n1, n2)
            sin_angle = float(np.linalg.norm(axis))
            if sin_angle < min_sin:
                continue                       # near-parallel planes
            axis = axis / sin_angle
            if abs(axis[2]) < 1e-6:
                continue                       # axis parallel to the board plane

            # Min-norm point satisfying both plane equations n·X = n·C.
            A = np.vstack([n1, n2])
            b = np.array([n1 @ C1, n2 @ C2])
            X0, *_ = np.linalg.lstsq(A, b, rcond=None)

            step = -X0[2] / axis[2]
            contacts.append(X0 + step * axis)  # z == 0 by construction

    if not contacts:
        return None

    pts = np.array(contacts)
    contact = pts.mean(axis=0)
    spread = (
        float(np.linalg.norm(pts[:, :2] - contact[:2], axis=1).max())
        if len(pts) > 1 else 0.0
    )
    return contact, spread, len(contacts)


# TriangulationScorer

class TriangulationScorer:
    """Build extrinsics for all cameras and score dart tips by triangulation.

    Per-camera intrinsics are loaded via ``load_for_camera(cam)``; if the
    real calibration files are absent the estimator falls back to the
    estimated OV9732 values, preserving the original behaviour.

    Parameters
    ----------
    tips: list of tip-JSON entries as loaded from validation_tips.json.
              The first entry with id == "0001_T20" is used as the T20 anchor
              for orientation during extrinsics calibration.
    """

    def __init__(self, tips: list[dict] | None = None):
        if tips is None:
            tips = _load_validation_tips()
        t20 = next(e for e in tips if e["id"] == "0001_T20")

        self._K_per_cam: list[np.ndarray] = []
        self._dist_per_cam: list[np.ndarray] = []
        self._cams: dict[int, dict] = {}

        for cam in range(_N_CAMS):
            cam_K, cam_dist = load_for_camera(cam)
            self._K_per_cam.append(cam_K)
            self._dist_per_cam.append(cam_dist)
            self._cams[cam] = build_camera_extrinsics(
                cam, t20["tips"][cam], cam_K, cam_dist
            )

    @property
    def cam_info(self) -> dict[int, dict]:
        """Per-camera extrinsics dicts (R, t, P, reproj_px, offset)."""
        return self._cams

    def score_anchor(self, tips_per_cam: list, lines_per_cam: list | None = None) -> dict:
        """Score a dart observed from multiple cameras.

        Parameters
        ----------
        tips_per_cam: list of 3 entries, one per camera.  Each entry is
                        either ``[u, v]`` (pixel) or ``None`` (not visible).
        lines_per_cam: optional list of 3 entries; each is a dict
                        ``{"point": [x, y], "dir": [dx, dy], "confidence": c}``
                        or ``None``.  When >= 2 confident lines form a
                        well-conditioned plane pair, the dart's 3D axis is
                        triangulated and intersected with the board plane;
                        otherwise the point method runs unchanged.
                        Note: ``tips_per_cam`` is still required as the
                        fallback input even when lines are supplied — the
                        point path uses it if the line path yields no result.

        Returns
        -------
        dict with keys:
          "point_3d": (3) np.ndarray, board contact / triangulated point (mm)
          "score": score string, e.g. "T20", "D19", "BULL", "MISS"
          "spread_mm": max XY spread across camera pairs (mm);
                        0.0 when n_pairs == 1 — not meaningful, gate on
                        n_pairs >= 2 before trusting this value
          "n_pairs": number of camera pairs used
          "method": "line" or "point"
        """
        if lines_per_cam is not None:
            planes = []
            for c in range(_N_CAMS):
                ln = lines_per_cam[c]
                if ln is None or ln["confidence"] < _LINE_CONF_THRESH:
                    planes.append(None)
                    continue
                try:
                    planes.append(
                        back_project_line(
                            self._K_per_cam[c], self._dist_per_cam[c],
                            self._cams[c]["R"], self._cams[c]["t"],
                            ln["point"], ln["dir"],
                        )
                    )
                except ValueError:
                    planes.append(None)  # malformed line -> treat as no observation
            res = triangulate_dart_line(planes, _MIN_PAIR_ANGLE_DEG)
            if res is not None:
                point_3d, spread, n_pairs = res
                return {
                    "point_3d": point_3d,
                    "score": score_at(float(point_3d[0]), float(point_3d[1])),
                    "spread_mm": spread,
                    "n_pairs": n_pairs,
                    "method": "line",
                }

        P_list = [self._cams[c]["P"] for c in range(_N_CAMS)]
        point_3d, spread = triangulate_point(
            P_list, tips_per_cam,
            self._K_per_cam[0], self._dist_per_cam[0],   # ignored: per-camera lists below win
            K_per_cam=self._K_per_cam,
            dist_per_cam=self._dist_per_cam,
        )
        label = score_at(float(point_3d[0]), float(point_3d[1]))
        present = [c for c in range(_N_CAMS) if tips_per_cam[c] is not None]
        n_pairs = len(present) * (len(present) - 1) // 2
        return {
            "point_3d": point_3d,
            "score": label,
            "spread_mm": spread,
            "n_pairs": n_pairs,
            "method": "point",
        }


# Report runner

_EXP_R = {"T20": 103, "D19": 166, "BULL": 3, "T12": 103}


def _ring_of(lbl: str) -> str:
    return lbl if lbl in ("BULL", "25", "MISS") else lbl[0]


def run(tips: list[dict] | None = None) -> None:
    """Print the per-anchor + AGG report over validation_tips.json."""
    if tips is None:
        tips = _load_validation_tips()

    # Load per-camera intrinsics (real files when present, else estimates).
    cam_K = [load_for_camera(c)[0] for c in range(_N_CAMS)]
    cam_dist = [load_for_camera(c)[1] for c in range(_N_CAMS)]

    # Build extrinsics (also prints per-camera reproj/offset lines).
    t20 = next(e for e in tips if e["id"] == "0001_T20")
    cams: dict[int, dict] = {}
    for cam in range(_N_CAMS):
        ex = build_camera_extrinsics(cam, t20["tips"][cam], cam_K[cam], cam_dist[cam])
        cams[cam] = ex
        print(
            f"cam{cam}: reproj={ex['reproj_px']:5.2f}px"
            f"  offset={ex['offset']:2d}"
            f"  T20->sector {_t20_sector(cams[cam], cam_K[cam], cam_dist[cam], t20['tips'][cam])}"
        )

    print("\n--- per-anchor: point method vs hybrid (line when confident) ---")

    scorer = TriangulationScorer(tips=tips)
    agg_pt = {"ring": 0, "sector": 0, "score": 0, "n": 0}
    agg_hy = {"ring": 0, "sector": 0, "score": 0, "n": 0}

    def _count(agg: dict, lbl: str, exp: str) -> None:
        agg["n"] += 1
        agg["ring"] += _ring_of(lbl) == _ring_of(exp)
        sec_ok = lbl not in ("MISS",) and (
            lbl == exp
            or (
                exp not in ("BULL", "25")
                and lbl not in ("BULL", "25")
                and lbl[1:] == exp[1:]
            )
        )
        agg["sector"] += sec_ok
        agg["score"] += lbl == exp

    for e in tips:
        res_pt = scorer.score_anchor(e["tips"])
        res_hy = scorer.score_anchor(e["tips"], e.get("lines"))
        _count(agg_pt, res_pt["score"], e["score"])
        _count(agg_hy, res_hy["score"], e["score"])

        p, h = res_pt["point_3d"], res_hy["point_3d"]
        print(
            f"{e['id']:<11} exp={e['score']:<5}(r~{_EXP_R.get(e['score'])}) | "
            f"point: ({p[0]:6.1f},{p[1]:6.1f}) spread={res_pt['spread_mm']:5.1f}mm -> {res_pt['score']:<5} | "
            f"hybrid[{res_hy['method']:<5}]: ({h[0]:6.1f},{h[1]:6.1f}) "
            f"spread={res_hy['spread_mm']:5.1f}mm -> {res_hy['score']}"
        )

    for name, agg in (("point ", agg_pt), ("hybrid", agg_hy)):
        print(
            f"AGG {name}: ring {agg['ring']}/{agg['n']}"
            f"  sector {agg['sector']}/{agg['n']}"
            f"  exact-score {agg['score']}/{agg['n']}"
        )


def _t20_sector(ex: dict, K: np.ndarray, dist: np.ndarray, t20_tip_px) -> str:
    """Return the sector label for the T20 tip under the given extrinsics."""
    lbl = score_at(*ray_to_board(K, dist, ex["R"], ex["t"], t20_tip_px))
    return "?" if lbl in ("MISS", "BULL", "25") else lbl[1:]


if __name__ == "__main__":
    run()
