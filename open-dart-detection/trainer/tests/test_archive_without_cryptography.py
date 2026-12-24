"""Cryptography is optional: the board starts without it, and archive routes say so.

The two-board image has no python3-cryptography. Real boards install it via the
ocd-core dependency, but a missing optional library must not stop startup.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from trainer import identity
from trainer.tests.test_archive_routes import _app, _elog, _import

_SCRIPT = Path(__file__).with_name("block_cryptography_startup.py")


def test_create_app_imports_when_cryptography_is_blocked() -> None:
    """A process that cannot import cryptography still imports create_app."""
    proc = subprocess.run(
        [sys.executable, str(_SCRIPT)],
        cwd=str(_SCRIPT.resolve().parents[2]),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr


@pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")
def test_archive_import_is_501_when_cryptography_cannot_be_imported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str],
) -> None:
    """The lazy archive import answers 501 player_ids_unavailable, one log line, no traceback."""
    calls = {"n": 0}

    def blocked():
        calls["n"] += 1
        raise ImportError("cryptography")

    monkeypatch.setattr("trainer.routes.identity._archive_modules", blocked, raising=False)
    client = _app(tmp_path)
    before = _elog(client)
    imported = _import(client, b"OCDA", {"X-OCD-Player": "ada"})
    exported = client.post("/identity/archive/export", json={"player": "ada"})
    revealed = client.post("/identity/archive/key", json={"player": "ada"})
    assert calls["n"] == 3
    assert imported.status_code == 501
    assert imported.json()["code"] == "player_ids_unavailable"
    assert exported.status_code == 501
    assert exported.json()["code"] == "player_ids_unavailable"
    assert revealed.status_code == 501
    assert revealed.json()["code"] == "player_ids_unavailable"
    added = _elog(client)[len(before):]
    assert "Traceback" not in added
    assert added.count("\n") == 3
    assert added.count("ImportError") == 3
    captured = capfd.readouterr()
    assert "Traceback" not in captured.err
    assert "Traceback" not in captured.out
