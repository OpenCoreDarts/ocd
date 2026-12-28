"""The last /v1/caps answer is kept so a restart can mark Global before the outbox asks."""
from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

from trainer import identity, rig_key
from trainer.central_client import CentralClient
from trainer.m13_send import off_global

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

BASE = "https://example.test/dataset"
PID = "ab" * 32


class _Resp:
    def __init__(self, status, body=None):
        self.status_code = status
        self._body = body if body is not None else {}

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("http %s" % self.status_code)


def _answer(monkeypatch, status, body=None):
    import httpx

    def get(*_a, **_k):
        if status == "offline":
            raise OSError("offline")
        return _Resp(status, body)

    monkeypatch.setattr(httpx, "get", get)


def _client(path, base=BASE):
    return CentralClient(base, "tok", caps_path=str(path))


def test_a_kept_answer_survives_a_restart_without_the_network(tmp_path, monkeypatch):
    path = tmp_path / "central-caps.json"
    _answer(monkeypatch, 200, {"capabilities": ["delegation"]})
    first = _client(path)
    assert first.has_capability("delegation") is True
    assert path.is_file()
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    _answer(monkeypatch, "offline")
    again = _client(path)
    assert again.caps_due() is True
    assert again.known_capability("delegation") is True
    assert again.has_capability("delegation") is None
    assert again.caps_document() is None


def test_a_real_answer_without_the_capability_wins_and_is_kept(tmp_path, monkeypatch):
    path = tmp_path / "central-caps.json"
    _answer(monkeypatch, 200, {"capabilities": ["delegation"]})
    first = _client(path)
    assert first.has_capability("delegation") is True
    _answer(monkeypatch, 200, {"capabilities": ["rig_key"]})
    assert first.refresh_caps() is True
    assert first.known_capability("delegation") is False
    _answer(monkeypatch, "offline")
    again = _client(path)
    assert again.known_capability("delegation") is False


def test_a_file_for_another_base_url_is_ignored(tmp_path, monkeypatch):
    path = tmp_path / "central-caps.json"
    path.write_text(json.dumps({
        "base": "https://other.test/dataset",
        "document": {"capabilities": ["delegation"]},
    }))
    os.chmod(path, 0o600)
    _answer(monkeypatch, "offline")
    client = _client(path)
    assert client.known_capability("delegation") is None


def test_a_damaged_file_is_ignored(tmp_path, monkeypatch):
    path = tmp_path / "central-caps.json"
    path.write_text("{not json")
    _answer(monkeypatch, "offline")
    assert _client(path).known_capability("delegation") is None
    path.write_text(json.dumps({"base": BASE, "document": ["delegation"]}))
    assert _client(path).known_capability("delegation") is None


def test_an_oversized_file_is_ignored(tmp_path, monkeypatch):
    path = tmp_path / "central-caps.json"
    path.write_text(json.dumps({
        "base": BASE,
        "document": {"capabilities": ["delegation"], "pad": "x" * (64 * 1024)},
    }))
    assert path.stat().st_size > 64 * 1024
    _answer(monkeypatch, "offline")
    assert _client(path).known_capability("delegation") is None


def test_a_symlink_is_ignored(tmp_path, monkeypatch):
    real = tmp_path / "real.json"
    real.write_text(json.dumps({
        "base": BASE, "document": {"capabilities": ["delegation"]},
    }))
    path = tmp_path / "central-caps.json"
    path.symlink_to(real)
    _answer(monkeypatch, "offline")
    assert _client(path).known_capability("delegation") is None


def test_an_unwritable_folder_is_not_an_error(tmp_path, monkeypatch):
    folder = tmp_path / "locked"
    folder.mkdir()
    path = folder / "central-caps.json"
    os.chmod(folder, 0o500)
    try:
        _answer(monkeypatch, 200, {"capabilities": ["delegation"]})
        client = _client(path)
        assert client.has_capability("delegation") is True
        assert client.known_capability("delegation") is True
    finally:
        os.chmod(folder, 0o700)


def _guest_ctx(tmp_path, client):
    key = rig_key.load_or_create(str(tmp_path))
    assert key is not None
    pubkey = key.pubkey
    content = "ocd-consent:v1:" + pubkey
    st = SimpleNamespace(
        run_id="run-1", clock_synced_run="run-1", clock_synced_at_start=True,
        game_started_ts=1_000.0, config={}, player="Ann",
    )
    return SimpleNamespace(
        out_dir=str(tmp_path), st=st,
        submitter=SimpleNamespace(client=client, configured=True),
        upload_identity=lambda name: {
            "player_npub": "npub1ann",
            "player_pass": {"id": PID, "content": content},
        },
        player_is_guest=lambda name: True,
        player_is_household=lambda name, started_ts=None: False,
        played_on_a_pass=lambda name: True,
        rig_id="board-a", identity=None, elog=lambda *a, **k: None,
    )


def test_off_global_after_a_start_reads_the_kept_answer(tmp_path, monkeypatch):
    from trainer import clock
    monkeypatch.setattr(clock, "clock_synced", lambda: True)
    path = tmp_path / "central-caps.json"
    _answer(monkeypatch, 200, {"capabilities": ["delegation"]})
    held = _client(path)
    assert held.has_capability("delegation") is True
    _answer(monkeypatch, "offline")
    started = _client(path)
    ctx = _guest_ctx(tmp_path, started)
    assert off_global(ctx, "Ann", npub="npub1ann", roster_off=False, on_pass=True) is False
    empty = tmp_path / "none"
    empty.mkdir()
    bare = _client(empty / "central-caps.json")
    ctx_bare = _guest_ctx(tmp_path, bare)
    assert off_global(ctx_bare, "Ann", npub="npub1ann", roster_off=False, on_pass=True) is True


def test_a_404_with_nothing_held_is_kept_as_an_empty_document(tmp_path, monkeypatch):
    path = tmp_path / "central-caps.json"
    _answer(monkeypatch, 404)
    first = _client(path)
    assert first.has_capability("delegation") is False
    stored = json.loads(path.read_text())
    assert stored["base"] == BASE
    assert stored["document"] == {}
    _answer(monkeypatch, "offline")
    again = _client(path)
    assert again.known_capability("delegation") is False
    assert again.has_capability("delegation") is None
