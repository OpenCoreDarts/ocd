"""Test harness for the WLED shim, off a Pi.

The parent conftest puts ocd-wled/ on sys.path, so `ocd_wled.shim` imports as it
does from /opt/ocd-wled. Colour-buffer tests pass FakePixels and never open SPI.

Tests get shims from the `make_shim` fixture - never import this file as a module
(pytest already loaded it; a second import would make a second FakePixels class).
"""
import json
import pathlib

import pytest

HERE = pathlib.Path(__file__).resolve().parent


class FakePixels:
    """List-backed pixel buffer. Reads return what was written, before brightness."""

    brightness: float
    buf: list[tuple[int, int, int]]

    def __init__(self, spi=None, n: int = 0, brightness: float = 1.0, auto_write: bool = True, **kw):
        self.n = n
        self.brightness = brightness
        self.auto_write = auto_write
        self.buf = [(0, 0, 0)] * n
        self.show_count = 0
        self.on_show = None

    def __len__(self) -> int:
        return self.n

    def __getitem__(self, i: int) -> tuple[int, int, int]:
        return self.buf[i]

    def __setitem__(self, i: int, rgb: tuple[int, int, int]) -> None:
        self.buf[i] = (rgb[0], rgb[1], rgb[2])

    def fill(self, rgb: tuple[int, int, int]) -> None:
        self.buf = [(rgb[0], rgb[1], rgb[2])] * self.n

    def show(self) -> None:
        self.show_count += 1
        if self.on_show is not None:
            self.on_show(self)


# ── shared shim fixtures (were in test_shim.py) ─────────────────────────────
# HERE is tests/shim, so parents[1] is the ocd-wled package root.
REPO_PRESETS = HERE.parents[1] / "ocd_wled" / "shim" / "presets.json"


def make(tmp_path, led_count=158, presets=None, brightness=0.5):
    """A shim over a fake pixel buffer and a temp presets file (no threads, no hardware)."""
    from ocd_wled.shim import api as m
    path = tmp_path / "presets.json"
    if presets is not None:
        path.write_text(presets if isinstance(presets, str) else json.dumps(presets))
    px = FakePixels(None, led_count, brightness=brightness)
    return m.WLEDShimPi5(led_count=led_count, pixels=px, presets_file=str(path), start_threads=False)


@pytest.fixture
def make_shim(tmp_path):
    """make_shim(led_count=158, presets=None, brightness=0.5) -> a shim on a fake buffer"""
    return lambda **kw: make(tmp_path, **kw)


@pytest.fixture
def repo_presets():
    with open(REPO_PRESETS) as f:
        return json.load(f)


@pytest.fixture
def client(tmp_path, repo_presets, monkeypatch):
    from fastapi.testclient import TestClient
    from ocd_wled.shim import api as m
    shim = make(tmp_path, presets=repo_presets)
    monkeypatch.setattr(m, "shim", shim)
    return TestClient(m.app), shim
