"""Calibration + roster seeding for a throwaway design data dir."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

ROSTER = ("Alice", "Owen", "Carla")


def seed_calibration(data_dir: str | Path) -> None:
    """Write the minimum calibration that satisfies the orientation-confirmed banner.

    Must run BEFORE create_app — calibration id is computed at startup
    (trainer/server.py). wire_composite failure on this stub is best-effort.
    """
    root = Path(data_dir) / "calibration"
    body = json.dumps({"orientation": {"source": "confirmed", "k": 0}})
    for cam in (0, 1, 2):
        d = root / f"cam{cam}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "calibration.json").write_text(body)


def seed_roster(app) -> None:
    cl = TestClient(app)
    for name in ROSTER:
        r = cl.post("/roster", json={"player": name})
        r.raise_for_status()
