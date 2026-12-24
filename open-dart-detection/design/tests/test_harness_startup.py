"""Startup contract for the design harness: reload-safety + refusing a half-start.

Two failure modes this pins, both found live:

1. A long-running vite silently stopped regenerating Tailwind, so a NEW class in
   markup rendered as nothing. The fix is that a restart is cheap and honest —
   which it only is if `dev.sh` refuses to half-start on an occupied port. Before
   this, the backend died on bind while vite came up on the NEXT port and proxied
   to the OLD backend: you then review a mystery mix of two harnesses.
2. `--reload` rebuilds the app on every edit. It must reuse the same throwaway
   data dir and survive re-seeding, or each reload drops the calibration + roster.
"""
from __future__ import annotations

import socket
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from design.design_server import DATA_ENV, app_factory, build_app
from design.seed import ROSTER

ROOT = Path(__file__).resolve().parents[2]
DEV_SH = ROOT / "design" / "dev.sh"
DIAGNOSE_SH = ROOT / "design" / "diagnose-stale.sh"


def _roster(app) -> set:
    """Names only — `remember()` lowercases, and last_seen moves on every rebuild."""
    body = TestClient(app).get("/roster").json()
    return {p["name"] for p in body["players"]}


def test_app_factory_refuses_without_a_data_dir(monkeypatch):
    """uvicorn's reloader imports this factory in a FRESH process. If the dir did not
    come through the environment it would mkdtemp a new one per reload."""
    monkeypatch.delenv(DATA_ENV, raising=False)
    with pytest.raises(RuntimeError, match=DATA_ENV):
        app_factory()


def test_app_factory_builds_from_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv(DATA_ENV, str(tmp_path))
    app = app_factory()
    status = TestClient(app).get("/status")
    assert status.status_code == 200
    assert (status.json().get("calibration") or {}).get("orientation_confirmed") is True


def test_rebuilding_the_same_dir_is_idempotent(tmp_path):
    """What a reload actually does: build_app again over a dir that is already seeded.
    Re-seeding must not raise and must not duplicate the roster."""
    first = build_app(str(tmp_path))
    assert {n.lower() for n in _roster(first)} >= {n.lower() for n in ROSTER}

    second = build_app(str(tmp_path))          # the reload
    assert _roster(second) == _roster(first)   # re-seeded, not duplicated


def test_dev_sh_refuses_an_occupied_backend_port():
    """Fail fast beats a half-start. Never reaches `npm run dev`, so this is safe."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        port = s.getsockname()[1]

        proc = subprocess.run(
            [str(DEV_SH)],
            cwd=str(ROOT),
            env={"PATH": "/usr/bin:/bin", "HOME": "/tmp", "DESIGN_PORT": str(port)},
            capture_output=True,
            text=True,
            timeout=60,
        )

    assert proc.returncode != 0, "dev.sh started anyway on an occupied port"
    assert "already in use" in proc.stderr, proc.stderr


def test_main_caps_graceful_drain(monkeypatch, tmp_path):
    """A reload must not wait forever on an open /events SSE. Without the drain cap the
    reloader wedged live ("Waiting for connections to close", whole API dead) whenever a
    browser tab was open — which during design iteration is always."""
    import design.design_server as ds

    seen = {}
    monkeypatch.setattr(ds, "build_app", lambda d: object())
    monkeypatch.setattr(ds.uvicorn, "run", lambda app, **kw: seen.update(kw))
    monkeypatch.setenv(ds.DATA_ENV, str(tmp_path))
    monkeypatch.setenv("DESIGN_RELOAD", "0")
    monkeypatch.delenv("DESIGN_HOST", raising=False)

    ds.main()
    assert seen.get("timeout_graceful_shutdown") == 2
    assert seen.get("host") == "0.0.0.0"


def test_picker_watchdog_wiring():
    """The dev-serve-only watchdog un-parks a tab left on the start picker (a parked
    client is not polling, so neither the middleware hold nor SSE can reach it)."""
    cfg = ROOT / "design" / "vite.config.ts"
    text = cfg.read_text()
    assert "apply: 'serve'" in text, "watchdog must never be part of a build"
    assert "data-design-watchdog" in text and "location.reload" in text

    # dev.sh must load the wrapper config — without --config, plain trainer/ui config
    # runs and the watchdog silently is not there.
    assert "--config" in DEV_SH.read_text()

    # vite resolves the config's imports from the config's own dir; without this
    # symlink it dies with "Cannot find module 'vite'". The link is not in git;
    # skip when the UI dependencies themselves are not installed.
    ui_nm = ROOT / "trainer" / "ui" / "node_modules"
    if not ui_nm.exists():
        pytest.skip("trainer/ui/node_modules is missing")
    nm = ROOT / "design" / "node_modules"
    assert nm.is_symlink() and (nm / "vite").exists()


def test_dev_sh_keeps_its_cleanup_trap():
    """`exec npm run dev` would replace the shell and kill the EXIT trap — a vite that
    fails to boot then orphans the backend on :8000 (seen live)."""
    text = DEV_SH.read_text()
    assert "exec env" not in text and "exec npm" not in text


def test_diagnose_is_executable_and_parses():
    assert DIAGNOSE_SH.exists()
    assert DIAGNOSE_SH.stat().st_mode & 0o111, "must be chmod +x to beat the restart reflex"
    assert b"\r\n" not in DIAGNOSE_SH.read_bytes(), "CRLF would break the shebang"
    assert subprocess.run(["bash", "-n", str(DIAGNOSE_SH)]).returncode == 0


def test_diagnose_touches_nothing_when_no_harness_is_running():
    """It edits two REAL tracked files to probe the watcher, so the no-harness path must
    bail BEFORE any mutation — otherwise running it on a dead harness (the common case,
    right after someone restarted) would churn the working tree for nothing."""
    watched = [ROOT / "trainer/ui/index.html", ROOT / "trainer/ui/styles/custom.css"]
    before = [p.read_bytes() for p in watched]

    with socket.socket() as s:                 # a port with nothing on it
        s.bind(("127.0.0.1", 0))
        free_port = s.getsockname()[1]

    proc = subprocess.run(
        [str(DIAGNOSE_SH)],
        cwd=str(ROOT),
        env={"PATH": "/usr/bin:/bin", "HOME": "/tmp", "VITE_PORT": str(free_port)},
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "nothing to diagnose" in proc.stdout
    assert [p.read_bytes() for p in watched] == before, "probed the tree with no harness up"
