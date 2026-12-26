"""ModelThrowSource names the head's field from a four-output model, in the board frame, and
snaps the dot into it; a three-output model gives no head at all."""
from typing import Any

import numpy as np
import pytest

import model.infer as infer
from calibration.frames import rotate_points
from model.constants import NORM_MM
from trainer.field_mass import build_field_matrix, field_of
from trainer.throw_source import ModelThrowSource

G, E = 56, 200.0
T20 = 22 + 19


def _delta(x_mm, y_mm):
    p = np.zeros((1, G, G), np.float32)
    p[0, int((E - y_mm) / (2 * E) * G), int((x_mm + E) / (2 * E) * G)] = 1.0
    return p


class _Sess:
    def __init__(self, xy_rig, heatmap=None):
        self.xy, self.hm = np.asarray(xy_rig, np.float32) / NORM_MM, heatmap

    def run(self, _names, _feed):
        outs = [self.xy[None], np.array([0.9], np.float32), np.array([0.01], np.float32)]
        if self.hm is not None:
            outs.append(self.hm)
        return outs


def _src(monkeypatch, sess, phi=0.0, with_head=True):
    s: Any = ModelThrowSource.__new__(ModelThrowSource)      # only the fields propose() reads
    s._np = np
    s.onnx, s.sess, s.inp_name = True, sess, "input"
    s.Hc, s.cov, s.S, s.order, s.denoise = {}, None, None, (0, 1, 2), ""
    s.extent, s.size, s.phi = 178.0, 4, phi
    s.conf_threshold = s.no_position_conf = s.miss_threshold = 0.0
    s.heatmap_grid, s.heatmap_extent, s.field_mass = (G, E, "heatmap_v1") if with_head else (None, None, "")
    s.head_matrix = build_field_matrix(G, E, phi) if with_head else None
    monkeypatch.setattr(infer, "throw_to_input", lambda *a, **k: np.zeros((9, 4, 4), np.uint8))
    return s


FRAMES = {0: np.zeros((2, 2, 3), np.uint8)}


def test_four_outputs_give_a_head_with_snapped_point(monkeypatch):
    s = _src(monkeypatch, _Sess([0.0, 130.0], _delta(0.0, 103.0)))         # dot SO20, map T20
    p = s.propose(FRAMES, FRAMES)
    head = p.raw["head"]
    assert head["field"] == T20 and head["name"] == "T20"
    assert isinstance(head["mass"], float) and head["mass"] > 0.9
    assert head["snapped_mm"]["x"] == pytest.approx(0.0, abs=1e-6)
    assert head["snapped_mm"]["y"] == pytest.approx(106.5)
    assert p.contact_mm == {"x": pytest.approx(0.0, abs=1e-6), "y": pytest.approx(130.0)}, "the dot itself is untouched"


def test_three_outputs_give_no_head(monkeypatch):
    s = _src(monkeypatch, _Sess([0.0, 130.0]), with_head=False)
    p = s.propose(FRAMES, FRAMES)
    assert "head" not in p.raw


def test_head_matrix_uses_phi(monkeypatch):
    """A rig-frame model's map is in the rig frame: a delta at the rig image of board T20 must read T20."""
    phi = 30.0
    xr, yr = rotate_points(np.array([[0.0, 103.0]]), -phi)[0]
    s = _src(monkeypatch, _Sess([xr, yr], _delta(xr, yr)), phi=phi)
    p = s.propose(FRAMES, FRAMES)
    assert p.raw["head"]["field"] == T20
    assert field_of(p.contact_mm["x"], p.contact_mm["y"]) == T20


def test_reload_rebuilds_the_matrix_for_the_new_phi(monkeypatch):
    phi_new = 50.0
    xr, yr = rotate_points(np.array([[0.0, 103.0]]), -phi_new)[0]
    s = _src(monkeypatch, _Sess([xr, yr], _delta(xr, yr)), phi=0.0)
    s.channel_order = "rig_frame_v1"
    s.cal_dir = None
    s.input_extent, s.input_size = 178.0, 4
    monkeypatch.setattr(infer, "rig_geometry", lambda cal_dir: ({}, (0, 1, 2), phi_new))
    monkeypatch.setattr(infer, "load_undistort_specs", lambda cal_dir: None)
    monkeypatch.setattr(infer, "coverage_masks", lambda *a, **k: None)
    s.reload()
    assert s.phi == phi_new
    assert s.propose(FRAMES, FRAMES).raw["head"]["field"] == T20


def test_a_matrix_built_from_the_file_metadata(monkeypatch):
    """The real constructor reads heatmap_grid / heatmap_extent_mm / field_mass from the file."""
    class _Meta:
        custom_metadata_map = {"channel_order": "usb", "heatmap_grid": "56", "heatmap_extent_mm": "200.0",
                               "field_mass": "heatmap_v1"}

    class _OrtSess(_Sess):
        def get_modelmeta(self):
            return _Meta()

        def get_inputs(self):
            return [type("I", (), {"name": "input"})()]

    import types
    fake_ort = types.SimpleNamespace(InferenceSession=lambda *a, **k: _OrtSess([0.0, 130.0], _delta(0.0, 103.0)))
    monkeypatch.setitem(__import__("sys").modules, "onnxruntime", fake_ort)
    monkeypatch.setattr(infer, "load_homographies", lambda cal_dir: {})
    monkeypatch.setattr(infer, "load_undistort_specs", lambda cal_dir: None)
    monkeypatch.setattr(infer, "coverage_masks", lambda *a, **k: None)
    monkeypatch.setattr(infer, "throw_to_input", lambda *a, **k: np.zeros((9, 4, 4), np.uint8))
    s = ModelThrowSource("x.onnx", cal_dir=None)
    assert s.head_matrix is not None and s.head_matrix.shape == (G * G, 83)
    assert s.propose(FRAMES, FRAMES).raw["head"]["field"] == T20


def test_loading_geometry_still_prints_the_frame_line(monkeypatch, capsys):
    """The one line that says which channel order, phi and warp the rig built (docs/RIG_FRAME.md);
    it must survive the head matrix being built after it."""
    class _Meta:
        custom_metadata_map = {"channel_order": "usb", "heatmap_grid": "56", "heatmap_extent_mm": "200.0",
                               "field_mass": "heatmap_v1"}

    class _OrtSess(_Sess):
        def get_modelmeta(self):
            return _Meta()

        def get_inputs(self):
            return [type("I", (), {"name": "input"})()]

    import types
    fake_ort = types.SimpleNamespace(InferenceSession=lambda *a, **k: _OrtSess([0.0, 130.0], _delta(0.0, 103.0)))
    monkeypatch.setitem(__import__("sys").modules, "onnxruntime", fake_ort)
    monkeypatch.setattr(infer, "load_homographies", lambda cal_dir: {})
    monkeypatch.setattr(infer, "load_undistort_specs", lambda cal_dir: None)
    monkeypatch.setattr(infer, "coverage_masks", lambda *a, **k: None)
    ModelThrowSource("x.onnx", cal_dir=None)
    out = capsys.readouterr().out
    assert "[model] channel_order=usb" in out and "head=56" in out
