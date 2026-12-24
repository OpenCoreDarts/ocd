import numpy as np
from calibration.io_util import averaged_empty_board
from calibration.rings import detect_rings
from calibration.wires import detect_spokes
from calibration.tests.conftest import requires_certified


@requires_certified
def test_detect_spokes_returns_20_endpoints_cam0():
    img = averaged_empty_board(0)
    rings = detect_rings(img, cam=0)
    bull = rings["bull"]["center"]
    spokes = detect_spokes(img, bull, rings["double_outer"], cam=0)
    assert len(spokes["endpoints"]) == 20, len(spokes["endpoints"])
    angs = np.array(spokes["angles_deg"])
    diffs = np.diff(np.sort(angs))
    assert np.all(diffs > 6) and np.all(diffs < 32), diffs
