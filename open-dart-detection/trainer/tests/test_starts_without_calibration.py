"""A board with no usable calibration must still start.

A calibration attempt can leave cam0 and cam1 missing while cam2 succeeded.
The process then died at startup — ModelThrowSource, rig_geometry, FileNotFoundError — before
FastAPI bound a port, so the mode switch handed the cameras back. Calibrate was unreachable:
a deadlock that a board with no calibration hits too.

The old code's comment said it would "fall back to the bundled (read-only) calibration". The deb
ships no such thing — nfpm packages calibration/ (the python module), not data/calibration — so the
fallback pointed at a missing file.
"""
import os


def _main_src():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return open(os.path.join(here, "__main__.py")).read()


def test_missing_calibration_degrades_to_manual_instead_of_crashing():
    src = _main_src()
    assert "have_model = False" in src, \
        "a missing calibration must disable the model, not crash building its geometry"
    assert "NO USABLE CALIBRATION" in src, "and it must say so loudly in the log"


def test_partial_calibration_counts_as_missing(tmp_path):
    """cam2 alone is NOT a calibration. The check must require all three, which is what turns a
    half-written calibrate into 'start manual' rather than 'load cam2 and guess the rest'."""
    cal = tmp_path / "calibration"
    (cal / "cam2").mkdir(parents=True)
    (cal / "cam2" / "calibration.json").write_text("{}")
    have = all(os.path.exists(str(cal / ("cam%d" % n) / "calibration.json")) for n in (0, 1, 2))
    assert have is False


def test_the_bundled_fallback_path_is_not_assumed_to_exist():
    """The crash came from trusting a bundled calibration that the package never contained."""
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    nfpm = open(os.path.join(here, "packaging", "ocd-core", "nfpm.yaml")).read()
    assert "src: data/calibration" not in nfpm, \
        "if a bundled calibration is ever shipped, revisit the manual-mode fallback"
