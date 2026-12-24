import numpy as np
from calibration.io_util import averaged_empty_board
from calibration.rings import detect_rings
from calibration.tests.conftest import requires_certified


@requires_certified
def test_detect_rings_returns_concentric_ellipses_cam0():
    img = averaged_empty_board(0)
    rings = detect_rings(img, cam=0)  # also writes an overlay
    for key in ("bull", "triple_outer", "double_outer"):
        assert key in rings and rings[key] is not None, key
    centers = np.array([rings[k]["center"] for k in ("bull", "triple_outer", "double_outer")])
    spread = np.max(np.linalg.norm(centers - centers.mean(axis=0), axis=1))
    assert spread < 25, f"ring centers not concentric: spread={spread:.1f}px"
    def rad(k):
        return np.mean(rings[k]["axes"]) / 2.0
    assert rad("bull") < rad("triple_outer") < rad("double_outer")
