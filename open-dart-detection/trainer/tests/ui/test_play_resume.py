"""Play offers the same Resume card as Trainer after a restart.

"the resume card is missing from the play screen, it's only on trainer. We should have that for
play!" — a half-finished x01 started from Play was offered on the Trainer start screen only.

Standing rule: DOM ids, HTTP endpoints and user-visible text only — never app globals.
"""
import shutil

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect

from trainer.server import create_app
from trainer.tests.conftest import StubMonitor, _blank_frames, _serve
from trainer.tests.test_tournament_recovery import _mm
from trainer.tests.ui.test_tournament_flow import _cup_in_flight

_PLAY_VIEW = "localStorage.setItem('ocd-view', 'play');"


def _play_game_in_flight(out_dir):
    """A 2-player x01 started from Play with one visit in — on a TestClient (a prior process)."""
    c = TestClient(create_app(str(out_dir), capture_fn=_blank_frames, ts_fn=lambda: "1",
                              telemetry_start=False))
    r = c.post("/game/new", json={"mode": "x01", "player": "bobby",
                                  "config": {"players": ["bobby", "camille"], "start": 501,
                                             "origin": "play"}})
    assert r.status_code == 200, r.text
    for s in ("T20", "T20", "T20"):
        assert c.post("/throw", json={"confirmed_mm": _mm(s)}).status_code == 200
    return r.json()["run_id"]


def _open_on_play(page, url):
    page.add_init_script(_PLAY_VIEW)
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_selector("#play-root", state="visible", timeout=10_000)
    if page.locator("#user-pane").is_visible():
        page.click("#user-close")


def _restart(tmp_path, seed):
    """Seed a board in one process, then serve a copy of its data from a fresh one."""
    live = tmp_path / "live"
    live.mkdir()
    out = seed(live)
    after = tmp_path / "after"
    shutil.copytree(live, after)
    gen = _serve(create_app(str(after), capture_fn=_blank_frames, ts_fn=lambda: "1",
                            monitor=StubMonitor(), batch_review=True, telemetry_start=False))
    return gen, next(gen), out


@pytest.fixture
def play_restarted(tmp_path, page):
    gen, url, run_id = _restart(tmp_path, _play_game_in_flight)
    _open_on_play(page, url)
    yield page, run_id
    for _ in gen:
        pass


def test_play_offers_the_resume_card_and_one_tap_resumes_the_same_run(play_restarted):
    page, run_id = play_restarted
    card = page.locator("#play-root #resume-card")
    expect(card).to_be_visible()
    expect(page.locator("#resume-label")).to_contain_text("bobby")
    expect(page.locator("#resume-label")).to_contain_text("camille")
    expect(page.locator("#resume-discard")).to_be_visible()
    page.click("#resume-go")
    expect(page.locator("#play-root")).to_be_hidden()
    expect(page.locator("#start")).to_be_hidden()
    status = page.request.get(page.url.rstrip("/") + "/status").json()
    assert status.get("run_id") == run_id, status
    assert status.get("state"), status


def test_the_card_goes_back_to_trainer_when_the_view_switches(play_restarted):
    page, _ = play_restarted
    expect(page.locator("#play-root #resume-card")).to_be_visible()
    page.click("#view-trainer")
    expect(page.locator("#home-quick #resume-card")).to_be_visible()
    page.click("#view-play")
    expect(page.locator("#play-root #resume-card")).to_be_visible()


def _fill(page, sel):
    return page.eval_on_selector(sel, "e => getComputedStyle(e).backgroundColor")


def test_the_resume_card_is_the_green_card_on_play_and_trainer(play_restarted):
    """a game in progress is the one filled accent card. The tile rule
    `.home-qtile:not(.hidden)` outranked `.home-go`, so it showed the plain tile colour."""
    page, _ = play_restarted
    accent = page.evaluate(
        "() => { const v = getComputedStyle(document.documentElement).getPropertyValue('--c-accent').trim();"
        " const d = document.createElement('div'); d.style.background = 'rgb(' + v + ')';"
        " document.body.appendChild(d); const c = getComputedStyle(d).backgroundColor; d.remove(); return c; }")
    expect(page.locator("#play-root #resume-go")).to_be_visible()
    assert _fill(page, "#resume-go") == accent
    page.click("#view-trainer")
    expect(page.locator("#home-quick #resume-go")).to_be_visible()
    assert _fill(page, "#resume-go") == accent


def test_discard_on_play_lets_the_game_go_as_on_trainer(play_restarted):
    page, _ = play_restarted
    page.click("#resume-discard")
    expect(page.locator("#resume-card")).to_be_hidden()
    res = page.request.get(page.url.rstrip("/") + "/game/resumable").json()
    assert res.get("resumable") is None, res


def test_no_candidate_no_card_on_play(live_server, page):
    _open_on_play(page, live_server)
    expect(page.locator("#play-root #play-shelf-primary")).to_be_visible()
    expect(page.locator("#resume-card")).to_be_hidden()


def test_a_tournament_match_in_flight_is_offered_on_play_too(tmp_path, page):
    gen, url, tid = _restart(tmp_path, _cup_in_flight)
    try:
        _open_on_play(page, url)
        expect(page.locator("#play-root #resume-card")).to_be_visible()
        expect(page.locator("#resume-label")).to_contain_text("friday cup")
        expect(page.locator("#resume-discard")).to_be_hidden()
        page.click("#resume-go")
        expect(page.locator("#play-root")).to_be_hidden()
        status = page.request.get(page.url.rstrip("/") + "/status").json()
        assert status.get("tournament") and status["tournament"]["tid"] == tid, status
    finally:
        for _ in gen:
            pass
