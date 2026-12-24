"""Two more product screenshots of the real tablet UI, for the site: cricket and a 501 finish.

    python3 -m design.capture_board_screens --out /tmp/screens      # from open-dart-detection/

Renders the BUILT UI (trainer/static/index.html, so build first) from the design harness with two
of its own scenarios, `cricket-2p` and `x01-solo-checkout` (made-up players), at 800x1280 and 2x,
and writes each as a PNG plus a 720x1152 WebP: board-cricket.webp and board-checkout.webp.
"""
from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

from design.capture_hero import to_webp
from design.design_server import build_app
from trainer.tests.conftest import _serve

SHOTS = {"cricket-2p": "board-cricket.png", "x01-solo-checkout": "board-checkout.png"}


def capture(out: Path) -> list[Path]:
    from fastapi.testclient import TestClient
    from playwright.sync_api import sync_playwright

    from design.scenarios import apply_scenario

    out.mkdir(parents=True, exist_ok=True)
    written = []
    for scenario, name in SHOTS.items():
        app = build_app(tempfile.mkdtemp(prefix="ocd-screens-"))
        apply_scenario(TestClient(app), scenario)
        for url in _serve(app):
            with sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page(viewport={"width": 800, "height": 1280}, device_scale_factor=2)
                page.goto(url, wait_until="domcontentloaded")   # SSE + /poll: never network-idle
                page.wait_for_timeout(2500)                     # settle: fonts, the board
                path = out / name
                page.screenshot(path=str(path))
                written.append(path)
                browser.close()
    return written


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    for png in capture(a.out):
        print(to_webp(png))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
