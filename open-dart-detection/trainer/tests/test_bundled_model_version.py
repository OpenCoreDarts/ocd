"""The model shipped in the deb names its registry version (0.10.18): a fresh board that has
no OTA model yet must not stamp its throws "unknown" — and must never stamp a version the
throw was not scored with; fail closed toward unknown."""
import hashlib
import json

from trainer.board_model import bundled_model_version


def _ship(tmp_path, blob=b"onnx-bytes", **meta):
    w = tmp_path / "tipnet.onnx"
    w.write_bytes(blob)
    m = {"version": "20261101.segboard-s2", "sha256": hashlib.sha256(blob).hexdigest(),
         "source": "central stable head", **meta}
    (tmp_path / "MODEL.json").write_text(json.dumps(m))
    return str(w)


def test_the_stable_model_in_the_deb_reports_its_registry_version(tmp_path):
    assert bundled_model_version(_ship(tmp_path)) == "20261101.segboard-s2"


def test_a_build_that_fell_back_to_the_repo_pin_has_no_registry_version(tmp_path):
    w = _ship(tmp_path, version="repo pin", source="repo pin data/tipnet.onnx — central was unreachable at build time")
    assert bundled_model_version(w) == "unknown"


def test_a_model_file_that_is_not_the_one_the_note_describes_is_unknown(tmp_path):
    w = _ship(tmp_path)
    (tmp_path / "tipnet.onnx").write_bytes(b"some other weights")
    assert bundled_model_version(w) == "unknown"


def test_no_note_or_a_broken_one_is_unknown(tmp_path):
    w = tmp_path / "tipnet.onnx"
    w.write_bytes(b"x")
    assert bundled_model_version(str(w)) == "unknown"
    (tmp_path / "MODEL.json").write_text("{not json")
    assert bundled_model_version(str(w)) == "unknown"
