"""Synthetic + real-data tests for the per-view dart shaft-line fit."""
import numpy as np

from calibration.dart_line import extract_line, fit_dart_line
from calibration.io_util import load_anchors
from calibration.tests.conftest import requires_certified


def _elongated_cloud(angle_deg: float, length: float = 200.0, width: float = 8.0,
                     n: int = 800, seed: int = 7) -> np.ndarray:
    """Synthetic dart-shaft-like point cloud: long, thin, rotated by angle_deg."""
    rng = np.random.default_rng(seed)
    along = rng.uniform(-length / 2, length / 2, n)
    across = rng.normal(0.0, width / 4, n)
    a = np.radians(angle_deg)
    x = 640 + along * np.cos(a) - across * np.sin(a)
    y = 360 + along * np.sin(a) + across * np.cos(a)
    return np.stack([x, y], axis=1).astype(np.float32)


def _round_cloud(radius: float = 25.0, n: int = 800, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    r = radius * np.sqrt(rng.uniform(0, 1, n))
    th = rng.uniform(0, 2 * np.pi, n)
    return np.stack([640 + r * np.cos(th), 360 + r * np.sin(th)], axis=1).astype(np.float32)


class TestFitDartLine:
    def test_recovers_direction_of_elongated_blob(self):
        pts = _elongated_cloud(angle_deg=70.0)
        line = fit_dart_line(pts)
        assert line is not None
        point, direction, conf = line
        # Direction matches 70° up to sign.
        expected = np.array([np.cos(np.radians(70.0)), np.sin(np.radians(70.0))])
        dot = abs(float(direction @ expected))
        assert dot > 0.999, f"direction {direction} vs expected ±{expected} (|dot|={dot:.4f})"
        assert conf > 0.5, f"elongated blob should be confident, got {conf:.3f}"
        # The line point lies near the cloud centre.
        assert np.linalg.norm(point - np.array([640.0, 360.0])) < 10.0

    def test_round_blob_has_low_confidence(self):
        pts = _round_cloud()
        line = fit_dart_line(pts)
        assert line is not None
        _, _, conf = line
        assert conf < 0.2, f"round blob must be low-confidence, got {conf:.3f}"

    def test_too_few_points_returns_none(self):
        assert fit_dart_line(np.zeros((3, 2), dtype=np.float32)) is None
        assert fit_dart_line(None) is None


class TestExtractLine:
    @requires_certified
    def test_real_anchor_yields_line_dict(self):
        a = next(x for x in load_anchors() if x["score"] == "T20")
        ln = extract_line(a["dir"], 0, a["session"])
        assert ln is not None
        assert set(ln) == {"point", "dir", "confidence"}
        assert len(ln["point"]) == 2 and len(ln["dir"]) == 2
        assert abs(np.hypot(*ln["dir"]) - 1.0) < 1e-6
        assert 0.0 <= ln["confidence"] <= 1.0

    def test_missing_files_return_none(self):
        assert extract_line("/nonexistent/dir", 0, "capture-s1c57") is None
