"""Camera intrinsics helpers.

Provides estimated intrinsics for the OV9732 sensor at 1280×720 and a
loader for real per-camera calibration JSON files produced by the
checkerboard calibration pipeline (calibration/checkerboard/).

NOTE: The estimated values below are approximate (focal length derived
from fx/width ≈ 0.74 for a typical wide-angle USB board camera, zero
distortion assumed).  Real accuracy requires a per-camera checkerboard
calibration; these numbers are good enough for orientation bootstrap but
will introduce systematic error in the final 3D position.

Real calibration JSON schema (written by calibrate_intrinsics.py)
-----------------------------------------------------------------
    {
      "intrinsic_matrix": [[fx, 0, cx], [0, fy, cy], [0, 0, 1]],
      "distortion_coef":  [k1, k2, p1, p2, k3],
      "rms_reproj_px":    <float>,
      "image_size":       [width, height],
      "n_frames":         <int>,
      "pattern":          "9x6"
    }
"""
import json
import os
from pathlib import Path

import numpy as np

# Calibration JSON files are stored here once captured + calibrated on Pi.
_INTRINSICS_DIR = Path(__file__).resolve().parent / "intrinsics"
_BOARD_DATA = Path("/var/lib/ocd-core")

# Track which cameras have already printed the "using estimates" notice so
# the message appears at most once per camera per process.
_ESTIMATE_WARNED: set[int] = set()


def estimated_ov9732(width: int = 1280, height: int = 720):
    """Return estimated intrinsics for an OV9732 camera at the given resolution.

    These are ESTIMATED values — zero distortion assumed.
    Real checkerboard calibration is required for sub-mm accuracy.

    Parameters
    ----------
    width, height: sensor resolution (default 1280×720).

    Returns
    -------
    K: (3, 3) float64 camera matrix  [[fx,0,cx],[0,fy,cy],[0,0,1]]
    dist: (5)  float64 distortion coefficients (all zero)
    """
    fx = fy = 940.0 * width / 1280.0
    cx = width / 2.0
    cy = height / 2.0
    K = np.array([[fx, 0.0, cx],
                  [0.0, fy, cy],
                  [0.0, 0.0, 1.0]], dtype=np.float64)
    dist = np.zeros(5, dtype=np.float64)
    return K, dist


def load_intrinsics(path: str | Path):
    """Load camera intrinsics from a JSON file saved by checkerboard calibration.

    Supports both the legacy schema (keys ``"K"`` / ``"dist"``) and the
    current schema (keys ``"intrinsic_matrix"`` / ``"distortion_coef"``).

    Parameters
    ----------
    path: path to the JSON file.

    Returns
    -------
    K: (3, 3) float64 camera matrix
    dist: (N)  float64 distortion coefficients
    """
    data = json.loads(Path(path).read_text())
    # Prefer the canonical key names produced by calibrate_intrinsics.py.
    if "intrinsic_matrix" in data:
        K = np.array(data["intrinsic_matrix"], dtype=np.float64)
        dist = np.array(data["distortion_coef"], dtype=np.float64)
    else:
        # Legacy / alternative schema.
        K = np.array(data["K"], dtype=np.float64)
        dist = np.array(data["dist"], dtype=np.float64)
    return K, dist


def _intrinsics_candidates(cam: int) -> list[Path]:
    """Writable board paths first, then the package directory.

    A packaged board cannot write under `/opt/ocd-core`. Copy the solved
    files to `$DT_DATA_DIR/intrinsics/` or `/var/lib/ocd-core/intrinsics/`.
    """
    name = f"cam{cam}.json"
    dirs: list[Path] = []
    data = os.environ.get("DT_DATA_DIR") or os.environ.get("DT_OUT_DIR")
    if data:
        dirs.append(Path(data) / "intrinsics")
    dirs.append(_BOARD_DATA / "intrinsics")
    dirs.append(_INTRINSICS_DIR)
    seen: set[Path] = set()
    out: list[Path] = []
    for d in dirs:
        if d in seen:
            continue
        seen.add(d)
        out.append(d / name)
    return out


def load_for_camera(cam: int):
    """Load real per-camera intrinsics, falling back to estimates if absent.

    Looks in the board data dir first (`$DT_DATA_DIR/intrinsics` or
    `$DT_OUT_DIR/intrinsics`, then `/var/lib/ocd-core/intrinsics`), then
    `calibration/intrinsics/cam{cam}.json`. Otherwise fall back to
    ``estimated_ov9732()`` and print a one-time notice.

    Parameters
    ----------
    cam: camera index (0, 1, or 2).

    Returns
    -------
    K: (3, 3) float64 camera matrix
    dist: (N)  float64 distortion coefficients
    """
    tried = _intrinsics_candidates(cam)
    for json_path in tried:
        if json_path.exists():
            return load_intrinsics(json_path)

    # Fall back to estimated intrinsics with a one-time advisory.
    if cam not in _ESTIMATE_WARNED:
        print(
            f"[intrinsics] cam{cam}: no calibration file found at "
            f"{tried[-1]}; using estimated OV9732 intrinsics.",
            flush=True,
        )
        _ESTIMATE_WARNED.add(cam)
    return estimated_ov9732()
