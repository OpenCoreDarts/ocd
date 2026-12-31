"""Pause detection on the board's screen (trainer/pipeline/pause.py, during an online game the number ring has to be straightened without the board
scoring misthrows).

A quiet ⏸ key in the menu row pauses detection; the status cell then says so in one plain line with
how long, and Resume takes the primary slot. Resume checks the board and detection runs again. The
states come from the design harness on a throwaway data dir, served by a real uvicorn. HTTP, DOM ids
and user-visible text only."""
import os
import tempfile

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect

from design.design_server import build_app
from design.scenarios import apply_scenario
from trainer.tests.conftest import _serve

PHONE = {"width": 412, "height": 915}
TABLET = {"width": 800, "height": 1280}
SHOTS = os.environ.get("DT_PAUSE_SHOTS")         # a folder: save the portrait screenshots there


@pytest.fixture(scope="module")
def harness():
    # the server may still write while it stops, so a file that appears late is no error
    with tempfile.TemporaryDirectory(prefix="ocd-pause-", ignore_cleanup_errors=True) as data:
        app = build_app(data)
        tc = TestClient(app)
        gen = _serve(app)
        url = next(gen)
        yield url, tc
        try:
            next(gen)
        except StopIteration:
            pass


# The status cell's text lines and whether #say clips them (test_one_status_one_grid's measure).
CELL = """() => {
  const bar = document.getElementById('status-bar').getBoundingClientRect();
  const lines = [];
  const w = document.createTreeWalker(document.getElementById('status-bar'), NodeFilter.SHOW_TEXT);
  for (let n = w.nextNode(); n; n = w.nextNode()) {
    if (!n.textContent.trim() || !n.parentElement.checkVisibility()) continue;
    const r = document.createRange(); r.selectNodeContents(n);
    for (const b of r.getClientRects()) if (b.width > 0) lines.push([b.left, b.top, b.right, b.bottom]);
  }
  const s = document.getElementById('say');
  return {bar: [bar.left, bar.top, bar.right, bar.bottom], lines,
          text: document.getElementById('msg').textContent.trim(),
          clamped: !!s && s.checkVisibility() && s.scrollHeight > s.clientHeight + 1};
}"""


def _outside(cell):
    left, top, right, bottom = cell["bar"]
    return [x for x in cell["lines"]
            if x[0] < left - 0.5 or x[2] > right + 0.5 or x[1] < top - 0.5 or x[3] > bottom + 0.5]


def _page(browser, url, viewport):
    ctx = browser.new_context(viewport=viewport, has_touch=True)
    page = ctx.new_page()
    page.goto(url, wait_until="domcontentloaded")
    expect(page.locator("#controls")).to_be_visible(timeout=10_000)
    expect(page.locator("#ready")).not_to_have_text("●", timeout=10_000)
    page.wait_for_timeout(900)
    return ctx, page


@pytest.mark.parametrize("state", ["x01-solo-mid", "online-their-turn"])
@pytest.mark.parametrize("shape", ["tablet", "phone"])
def test_pause_says_so_and_resume_scores_again(browser, harness, state, shape):
    url, tc = harness
    apply_scenario(tc, state)
    ctx, page = _page(browser, url, TABLET if shape == "tablet" else PHONE)
    try:
        key = page.locator("#pause-detection")
        expect(key).to_be_visible()
        expect(key).to_have_attribute("aria-label", "Pause detection")
        expect(page.locator("#resume-detection")).to_be_hidden()
        if SHOTS and shape == "tablet":
            os.makedirs(SHOTS, exist_ok=True)
            page.screenshot(path=os.path.join(SHOTS, "key-%s-portrait.png" % state))
        key.click()
        msg = page.locator("#msg")
        expect(msg).to_contain_text("Detection paused 0:0", timeout=5_000)
        expect(msg).to_contain_text("tap Resume when the board is clear")
        expect(page.locator("#ready")).to_contain_text("WAIT")
        resume = page.locator("#resume-detection")
        expect(resume).to_be_visible()
        expect(resume).to_contain_text("Resume")
        expect(key).to_be_hidden()
        for gone in ("#save", "#detect", "#visit"):
            expect(page.locator(gone)).to_be_hidden()
        page.wait_for_timeout(2_100)
        expect(msg).to_contain_text("Detection paused 0:0")        # the clock moves on the tablet
        assert "0:00" not in (msg.text_content() or "")
        # the line fits the status cell whole: it never runs past its box
        cell = page.evaluate(CELL)
        assert not _outside(cell) and not cell["clamped"], (state, shape, cell)
        if SHOTS and shape == "tablet":
            page.screenshot(path=os.path.join(SHOTS, "paused-%s-portrait.png" % state))
        assert tc.get("/status").json()["detection_pause"]["state"] == "paused"
        resume.click()
        expect(resume).to_be_hidden(timeout=10_000)
        expect(key).to_be_visible()
        assert tc.get("/status").json()["detection_pause"] is None
        expect(msg).not_to_contain_text("paused")
    finally:
        ctx.close()


def test_no_pause_key_on_a_finished_game(browser, harness):
    url, tc = harness
    apply_scenario(tc, "game-over")
    ctx, page = _page(browser, url, TABLET)
    try:
        expect(page.locator("#results")).to_be_visible(timeout=10_000)
        expect(page.locator("#pause-detection")).to_be_hidden()
    finally:
        ctx.close()
