"""A .pt checkpoint is served by the training code (the network class, its readout) and PyTorch.
A board, and the public tree, hold neither: they serve the exported .onnx. Asking for a .pt there
must say so, not die on a module name."""
import sys

import pytest

from trainer.throw_source import ModelThrowSource


def test_a_pt_file_without_the_training_code_says_to_serve_the_onnx(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "model.net", None)      # as in a tree without the training code
    with pytest.raises(RuntimeError, match=r"\.onnx") as e:
        ModelThrowSource(str(tmp_path / "tipnet.pt"))
    assert "training code" in str(e.value)
