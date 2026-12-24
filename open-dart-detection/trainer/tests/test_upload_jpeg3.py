"""Upload: a camera's JPEGs go to a central that says it takes them; any other
central gets the picture those frames make. The `frames` entry is read from disk at upload time —
the job's meta was queued before the save thread wrote the burst."""
import hashlib
import json

import cv2
import numpy as np
import pytest

from trainer import central_client as cc
from trainer import monitor, params, throw_store
from trainer.tests.test_burst_ledger import _jpeg


@pytest.fixture
def stored(tmp_path, monkeypatch):
    """A throw and its reference on disk as bursts; camera 2 of the throw is a picture."""
    monkeypatch.setattr(params, "FRAME_STORE", "jpeg3")
    def cams(seed):
        return {c: monitor._median_of(c, [_jpeg(seed + 10 * c + i) for i in range(3)]) for c in (0, 1, 2)}
    ref, cur = cams(0), cams(100)
    cur[2] = cur[2].copy()                                       # unknown to the ledger -> a picture
    rd = throw_store.new_round(throw_store.new_session(str(tmp_path / "data"), "1"), 1, ref)
    td, _ = throw_store.save_throw(rd, 1, cur, {"x": 0.0, "y": 103.0}, 1, "reference", "1")
    return {"ref": rd / "reference", "throw": td, "cur": cur, "refimg": ref}


META = {"capture_id": "c1", "session_id": "s1", "game_mode": "count_up", "dart_index": 1}


def _names(files):
    return [name for _f, (name, _data, _mime) in files]


def test_a_new_central_gets_the_three_jpegs_and_their_hashes(stored):
    files, meta = cc.build_throw_upload(META, str(stored["throw"]), jpeg3=True)
    assert _names(files) == ["cam0.burst.0", "cam0.burst.1", "cam0.burst.2",
                             "cam1.burst.0", "cam1.burst.1", "cam1.burst.2", "cam2.median"]
    by = {name: (data, mime) for _f, (name, data, mime) in files}
    assert by["cam0.burst.1"][1] == "image/jpeg"
    assert by["cam0.burst.1"][0] == (stored["throw"] / "cam0.burst.1.jpg").read_bytes()
    assert set(meta["frames"]) == {"cam0", "cam1"}               # only the cameras sent as JPEGs
    assert meta["frames"]["cam0"]["jpeg_sha256"][1] == hashlib.sha256(by["cam0.burst.1"][0]).hexdigest()
    assert "frames" not in META                                  # the queued meta is not touched


def test_an_old_central_gets_the_picture(stored):
    files, meta = cc.build_throw_upload(META, str(stored["throw"]), jpeg3=False)
    assert _names(files) == ["cam0.median", "cam1.median", "cam2.median"] and "frames" not in meta
    sent = cv2.imdecode(np.frombuffer(files[0][1][1], np.uint8), cv2.IMREAD_COLOR)
    assert np.array_equal(sent, stored["cur"][0])                # the picture the rig scored on


def test_a_reference_reads_its_entry_from_frames_json(stored):
    files, meta = cc.build_throw_upload({**META, "capture_id": "c1-ref", "dart_index": 0},
                                        str(stored["ref"]), jpeg3=True)
    assert len(files) == 9 and set(meta["frames"]) == {"cam0", "cam1", "cam2"}


def test_a_legacy_throw_uploads_exactly_as_before(tmp_path):
    for c in range(3):
        assert cv2.imwrite(str(tmp_path / ("cam%d.png" % c)), np.zeros((8, 8, 3), np.uint8))
    for jpeg3 in (True, False):
        files, meta = cc.build_throw_upload(META, str(tmp_path), jpeg3=jpeg3)
        assert _names(files) == ["cam0.median", "cam1.median", "cam2.median"] and meta == META


def test_a_burst_with_a_missing_file_falls_back_to_nothing_for_that_camera_never_a_wrong_form(stored):
    (stored["throw"] / "cam0.burst.2.jpg").unlink()
    files, meta = cc.build_throw_upload(META, str(stored["throw"]), jpeg3=True)
    assert "cam0" not in meta["frames"] and not any(n.startswith("cam0") for n in _names(files))


class _Resp:
    def __init__(self, status=200, body=None):
        self.status_code, self._body = status, body or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            import httpx
            raise httpx.HTTPStatusError("x", request=None, response=self)

    def json(self):
        return self._body


def _client(monkeypatch, caps):
    """A CentralClient whose httpx is a recorder; `caps` = what GET /v1/caps answers (or an int status)."""
    import httpx
    calls = {"caps": 0, "posts": []}

    def get(url, **kw):
        calls["caps"] += 1
        if isinstance(caps[0], int):
            return _Resp(caps[0])
        if isinstance(caps[0], Exception):
            raise caps[0]
        return _Resp(200, caps[0])

    def post(url, data=None, files=None, **kw):
        calls["posts"].append((json.loads(data["metadata"]), _names(files)))
        return _Resp(200, {"capture_id": "c1"})
    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(httpx, "post", post)
    return cc.CentralClient("http://central", "tok"), calls


def test_the_capability_is_asked_once(stored, monkeypatch):
    client, calls = _client(monkeypatch, [{"frames": ["picture", "jpeg3"]}])
    client.submit_throw(dict(META), str(stored["throw"]))
    client.submit_throw(dict(META), str(stored["throw"]))
    assert calls["caps"] == 1
    meta, names = calls["posts"][0]
    assert "cam0.burst.0" in names and set(meta["frames"]) == {"cam0", "cam1"}


def test_a_central_without_the_route_gets_pictures_and_is_asked_again_later(stored, monkeypatch):
    caps = [404]
    client, calls = _client(monkeypatch, caps)
    client.submit_throw(dict(META), str(stored["throw"]))
    assert calls["posts"][0][1] == ["cam0.median", "cam1.median", "cam2.median"]
    client.submit_throw(dict(META), str(stored["throw"]))
    assert calls["caps"] == 1                                    # not asked on every throw
    caps[0] = {"frames": ["picture", "jpeg3"]}                   # central was updated
    client._caps_at = 0.0                                        # ...and the re-ask time has come
    client.submit_throw(dict(META), str(stored["throw"]))
    assert "cam0.burst.0" in calls["posts"][2][1]


def test_an_unreachable_caps_route_means_pictures_and_is_not_remembered(stored, monkeypatch):
    caps = [RuntimeError("offline")]
    client, calls = _client(monkeypatch, caps)
    client.submit_throw(dict(META), str(stored["throw"]))
    assert calls["posts"][0][1][0] == "cam0.median"
    client.submit_throw(dict(META), str(stored["throw"]))
    assert calls["caps"] == 2                                    # a failure is asked again next time


def test_a_picture_only_rig_never_asks(tmp_path, monkeypatch):
    for c in range(3):
        assert cv2.imwrite(str(tmp_path / ("cam%d.png" % c)), np.zeros((8, 8, 3), np.uint8))
    client, calls = _client(monkeypatch, [{"frames": ["picture", "jpeg3"]}])
    client.submit_throw(dict(META), str(tmp_path))
    assert calls["caps"] == 0


def test_a_refused_burst_is_set_aside_with_centrals_reason_and_the_queue_moves_on(tmp_path):
    """A deterministic 400 about the frames must leave the active queue (kept on disk, never deleted,
    never re-sent in another form): left in it, every flush would retry it and block the throws
    behind it."""
    import httpx
    from trainer.central_client import Submitter
    from trainer.outbox import Outbox
    from trainer.tests.test_central_client import FakeClient

    class F(FakeClient):
        def submit_throw(self, meta, throw_dir):
            if meta["capture_id"] == "bad":
                resp = type("R", (object,), {
                    "status_code": 400,
                    "json": lambda self: {"detail": "frames_sha_mismatch: cam1.burst.1 differs from the rig's hash"}})()
                raise httpx.HTTPStatusError("400", request=None, response=resp)
            return super().submit_throw(meta, throw_dir)

    c = F()
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    for name in ("bad", "good"):
        td = tmp_path / "r1" / name
        td.mkdir(parents=True)
        (td / "cam0.png").write_bytes(b"x")
        (td / "label.json").write_text("{}")
        s.submit_throw({"capture_id": name, "dart_index": 1}, str(td))
    assert s.flush() == 1 and s.pending() == 0                   # the good one went, the queue is clear
    orphaned = list((tmp_path / "outbox" / "orphaned").glob("*"))
    assert len(orphaned) >= 1
    text = " ".join(p.read_text() for p in (tmp_path / "outbox" / "orphaned").rglob("*") if p.is_file())
    assert "frames_sha_mismatch" in text                         # the reason travels with it
    assert (tmp_path / "r1" / "bad" / "cam0.png").exists() or "bad" in text   # frames kept, not deleted
