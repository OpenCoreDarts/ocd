"""A tournament match on the board, through the pages a player uses.

Standing rule: DOM ids, HTTP endpoints and user-visible text only — never app globals.
"""
import re
import shutil

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect

from trainer.server import create_app
from trainer.tests.conftest import StubMonitor, _blank_frames, _serve
from trainer.tests.test_tournament_recovery import _mm


def _cup_in_flight(out_dir, name="friday cup", throws=("T20", "T20", "T20")):
    """A single-elim cup with its first match started and a few darts in — on a TestClient."""
    c = TestClient(create_app(str(out_dir), capture_fn=_blank_frames, ts_fn=lambda: "1",
                              telemetry_start=False))
    tid = c.post("/tournament/new", json={"name": name, "format": "single_elim",
                                          "legs_to_win": 1, "ranked": False}).json()["tournament_id"]
    ids = [c.post("/tournament/%s/entrant" % tid, json={"name": n}).json()["entrant_id"]
           for n in ("cupann", "cupbob")]
    assert c.post("/tournament/%s/draw" % tid, json={"order": ids}).status_code == 200
    assert c.post("/tournament/%s/match/start" % tid, json={}).status_code == 200
    for s in throws:
        assert c.post("/throw", json={"confirmed_mm": _mm(s)}).status_code == 200
    return tid


@pytest.fixture
def restarted(tmp_path, page):
    """The board after a trainer restart with a tournament match in flight."""
    live = tmp_path / "live"
    live.mkdir()
    tid = _cup_in_flight(live)
    after = tmp_path / "after"
    shutil.copytree(live, after)
    gen = _serve(create_app(str(after), capture_fn=_blank_frames, ts_fn=lambda: "1",
                            monitor=StubMonitor(), batch_review=True, telemetry_start=False))
    url = next(gen)
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="visible", timeout=10_000)
    if page.locator("#user-pane").is_visible():
        page.click("#user-close")
    yield page, tid
    for _ in gen:
        pass


def test_home_resume_after_a_restart_resumes_the_match_in_its_tournament(restarted):
    """The home's ▶ Resume names the tournament, has no Discard, and resumes through the
    tournament — the board then reports the tournament match live."""
    page, tid = restarted
    expect(page.locator("#resume-card")).to_be_visible()
    expect(page.locator("#resume-label")).to_contain_text("friday cup")
    expect(page.locator("#resume-label")).to_contain_text("cupann vs cupbob")
    expect(page.locator("#resume-discard")).to_be_hidden()
    page.click("#resume-go")
    expect(page.locator("#start")).to_be_hidden()
    status = page.request.get(page.url.rstrip("/") + "/status").json()
    assert status.get("tournament") and status["tournament"]["tid"] == tid, status
    assert status["state"]["remaining"] == [321, 501]


@pytest.fixture
def cup_live(tmp_path, page):
    """A board with a tournament match on it, the page opened onto that match."""
    gen = _serve(create_app(str(tmp_path), capture_fn=_blank_frames, ts_fn=lambda: "1",
                            monitor=StubMonitor(), batch_review=True, telemetry_start=False))
    url = next(gen)
    page.set_viewport_size({"width": 1280, "height": 800})
    rq = page.request
    tid = rq.post(url + "/tournament/new", data={"name": "friday cup", "format": "single_elim",
                                                  "legs_to_win": 1, "ranked": False}).json()["tournament_id"]
    ids = [rq.post(url + "/tournament/%s/entrant" % tid, data={"name": n}).json()["entrant_id"]
           for n in ("cupann", "cupbob")]
    assert rq.post(url + "/tournament/%s/draw" % tid, data={"order": ids}).ok
    assert rq.post(url + "/tournament/%s/match/start" % tid, data={}).ok
    page.goto(url, wait_until="domcontentloaded")
    expect(page.locator("#start")).to_be_hidden(timeout=10_000)
    yield page, url, tid
    for _ in gen:
        pass


def test_new_game_during_a_tournament_match_pauses_it_and_tournaments_resumes_it(cup_live):
    """New game → Abandon & continue said "you cannot resume this match" and then wedged the
    board. The dialog now says the match stays in its tournament, and Resume match there works."""
    page, url, tid = cup_live
    page.click("#newgame")
    expect(page.locator("#abandon-pane")).to_be_visible()
    expect(page.locator("#abandon-what-tournament")).to_be_visible()
    expect(page.locator("#abandon-what")).to_be_hidden()
    page.click("#abandon-yes")
    expect(page.locator("#abandon-pane")).to_be_hidden()
    if page.locator("#setup-pane").is_visible():
        page.click("#setup-cancel")
    page.click("#view-tournaments")
    page.locator("#t-list button", has_text="friday cup").first.click()
    expect(page.locator("#t-in-flight")).to_be_visible()
    page.click("#t-resume-match")
    expect(page.locator("#tournaments-root")).to_be_hidden()
    status = page.request.get(url + "/status").json()
    assert status.get("tournament") and status["tournament"]["tid"] == tid, status


def test_repeat_during_a_tournament_match_starts_no_free_game(cup_live):
    """An earlier free game of the same two players is the tablet's last one: 🔁 used to start it
    in the match's place. It does what New game does: ask, pause the match, back to Tournaments."""
    page, url, tid = cup_live
    shown = page.request.get(url + "/status").json()
    page.evaluate("([mode, players]) => localStorage.setItem('dt_play_last', JSON.stringify("
                  "{mode, players, cfg: {players, legs: 3, ranked: true, origin: 'play'}}))",
                  [shown["mode"], shown["state"]["players"]])
    page.click("#repeatgame")
    expect(page.locator("#abandon-what-tournament")).to_be_visible()
    page.click("#abandon-yes")
    expect(page.locator("#tournaments-root")).to_be_visible()
    expect(page.locator("#msg-start")).not_to_contain_text("no previous game")
    assert page.request.get(url + "/status").json().get("state") is None
    page.locator("#t-list button", has_text="friday cup").first.click()
    expect(page.locator("#t-resume-match")).to_be_visible()


@pytest.fixture
def cup_drawn(tmp_path, page):
    """A board with a drawn 4-player single-elim cup, nothing played; Tournaments open on it."""
    gen = _serve(create_app(str(tmp_path), capture_fn=_blank_frames, ts_fn=lambda: "1",
                            monitor=StubMonitor(), batch_review=True, telemetry_start=False))
    url = next(gen)
    page.set_viewport_size({"width": 1280, "height": 800})
    rq = page.request
    tid = rq.post(url + "/tournament/new", data={"name": "retire cup", "format": "single_elim",
                                                  "legs_to_win": 1, "ranked": False}).json()["tournament_id"]
    ids = [rq.post(url + "/tournament/%s/entrant" % tid, data={"name": n}).json()["entrant_id"]
           for n in ("cupann", "cupbob", "cupcid", "cupdan")]
    assert rq.post(url + "/tournament/%s/draw" % tid, data={"order": ids}).ok
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="visible", timeout=10_000)
    if page.locator("#user-pane").is_visible():
        page.click("#user-close")
    page.click("#view-tournaments")
    page.locator("#t-list button", has_text="retire cup").first.click()
    expect(page.locator("#t-bracket-block")).to_be_visible()
    yield page, url, tid, ids
    for _ in gen:
        pass


def test_retire_is_a_list_to_tap_never_a_browser_prompt(cup_drawn):
    """Retire used prompt(), which the board app's WebView does not show. It is a list of the
    players a retire applies to; a tap and one confirm retire them."""
    page, url, tid, ids = cup_drawn
    kinds = []

    def on_dialog(d):
        kinds.append(d.type)
        d.accept()
    page.on("dialog", on_dialog)
    page.click("#t-detail-menu")
    expect(page.locator("#t-menu-void")).to_be_hidden()          # no match in flight
    page.click("#t-menu-retire")
    pick = page.locator("#t-retire-pick")
    expect(pick).to_be_visible()
    for n in ("cupann", "cupbob", "cupcid", "cupdan"):
        expect(pick.locator("button", has_text=n)).to_be_visible()
    pick.locator("button", has_text="cupdan").click()
    expect(page.locator("#t-msg")).to_have_text("cupdan retired")
    assert "prompt" not in kinds and kinds == ["confirm"], kinds
    st = page.request.get(url + "/tournament/%s" % tid).json()
    assert st["entrants"][ids[3]]["retired"] is True


def test_retire_cancel_closes_the_list(cup_drawn):
    page, _url, _tid, _ids = cup_drawn
    page.click("#t-detail-menu")
    page.click("#t-menu-retire")
    expect(page.locator("#t-retire-pick")).to_be_visible()
    page.click("#t-retire-cancel")
    expect(page.locator("#t-retire-pick")).to_be_hidden()


def _tournaments(ui):
    if ui.locator("#user-pane").is_visible():
        ui.click("#user-close")
    ui.click("#view-tournaments")
    expect(ui.locator("#t-screen-list")).to_be_visible()


def _back_key_ready(ui):
    """The page files its own history entry one tick after a view moved; a script can press back sooner."""
    ui.evaluate("() => new Promise(done => setTimeout(done, 50))")


def _cup_with_entrants(ui, name):
    base = ui.url.rstrip("/")
    tid = ui.request.post(base + "/tournament/new", data={
        "name": name, "format": "single_elim", "legs_to_win": 1, "ranked": False}).json()["tournament_id"]
    for n in ("cupann", "cupbob", "cupcid"):
        assert ui.request.post(base + "/tournament/%s/entrant" % tid, data={"name": n}).ok
    return tid


def test_new_tournament_says_cancel_left_of_create(ui):
    """The create screen has an action, so its way out is Cancel, left of Create —
    not a "← Back" link above the form."""
    _tournaments(ui)
    html = ui.content()
    sec = html[html.index('id="t-screen-create"'):html.index('id="t-screen-plan"')]
    assert "← Back" not in sec
    assert re.search(r'id="t-create-cancel"[^>]*>Cancel<', sec)
    assert sec.index('id="t-create-cancel"') < sec.index('id="t-create-go"')
    ui.click("#t-new-btn")
    expect(ui.locator("#t-screen-create")).to_be_visible()
    ui.click("#t-create-cancel")
    expect(ui.locator("#t-screen-list")).to_be_visible()


def test_back_from_the_overview_goes_to_the_players(ui):
    """← Back is one step — from the overview it goes back to the players, not out of
    the tournament."""
    _cup_with_entrants(ui, "step cup")
    _tournaments(ui)
    ui.locator("#t-list button", has_text="step cup").first.click()
    ui.click("#t-goto-plan")
    expect(ui.locator("#t-screen-plan")).to_be_visible()
    ui.click("#t-plan-back")
    expect(ui.locator("#t-entrants-block")).to_be_visible()
    expect(ui.locator("#t-screen-plan")).to_be_hidden()
    ui.click("#t-detail-back")
    expect(ui.locator("#t-screen-list")).to_be_visible()


def test_escape_and_the_back_key_step_out_of_tournaments(ui):
    """Escape and the back key do what the way out does — create → list, overview →
    players, detail → list — and never leave the page while a tournament screen is open.
    After Create the back key goes to the list, not back into the form."""
    _cup_with_entrants(ui, "key cup")
    _tournaments(ui)
    url = ui.url
    ui.click("#t-new-btn")
    expect(ui.locator("#t-screen-create")).to_be_visible()
    ui.keyboard.press("Escape")
    expect(ui.locator("#t-screen-list")).to_be_visible()
    ui.locator("#t-list button", has_text="key cup").first.click()
    ui.click("#t-goto-plan")
    expect(ui.locator("#t-screen-plan")).to_be_visible()
    ui.keyboard.press("Escape")
    expect(ui.locator("#t-entrants-block")).to_be_visible()
    ui.keyboard.press("Escape")
    expect(ui.locator("#t-screen-list")).to_be_visible()
    # the back key: into a cup and its overview, then back twice
    ui.locator("#t-list button", has_text="key cup").first.click()
    ui.click("#t-goto-plan")
    expect(ui.locator("#t-screen-plan")).to_be_visible()
    ui.go_back()
    expect(ui.locator("#t-entrants-block")).to_be_visible()
    ui.go_back()
    expect(ui.locator("#t-screen-list")).to_be_visible()
    assert ui.url == url
    # Create → the new cup's detail; back goes to the list, not into the form again
    ui.click("#t-new-btn")
    ui.fill("#t-create-name", "fresh cup")
    ui.click("#t-create-go")
    expect(ui.locator("#t-screen-detail")).to_be_visible()
    ui.go_back()
    expect(ui.locator("#t-screen-list")).to_be_visible()
    expect(ui.locator("#t-screen-create")).to_be_hidden()
    assert ui.url == url


def test_a_resumed_match_says_what_to_do_during_play(restarted):
    """After Tournaments → Resume match the line said "press New visit" — there is no such
    button — and its banner sat in the hidden Tournaments view. The game's own line, visible during
    play, says it and names no button."""
    page, _tid = restarted
    page.click("#view-tournaments")
    page.locator("#t-list button", has_text="friday cup").first.click()
    page.click("#t-resume-match")
    expect(page.locator("#tournaments-root")).to_be_hidden()
    expect(page.locator("#msg")).to_have_text(
        "Match resumed from the last confirmed dart — pull any darts in the board before you throw.")
    expect(page.locator("#msg")).to_be_visible()
    assert "New visit" not in page.content()
    expect(page.locator("#t-resume-banner")).to_have_count(0)


def test_byes_walkovers_and_no_internal_ids_in_the_bracket(cup_drawn):
    """A walkover reads "walkover", not "wins 0–0"; no slot ids (se-r1-m0) and no entrant
    ids are shown to players."""
    page, _url, _tid, ids = cup_drawn
    page.once("dialog", lambda d: d.accept())
    page.click("#t-detail-menu")
    page.click("#t-menu-retire")
    page.locator("#t-retire-pick button", has_text="cupdan").click()
    expect(page.locator("#t-msg")).to_have_text("cupdan retired")
    bracket = page.locator("#t-bracket")
    expect(bracket).to_contain_text("walkover")
    expect(bracket).not_to_contain_text("0–0")
    text = page.locator("#t-screen-detail").inner_text()
    assert "se-r" not in text, text
    assert not any(eid[:6] in text for eid in ids), text


def test_a_bye_reads_bye_not_vs_tbd(tmp_path, page):
    gen = _serve(create_app(str(tmp_path), capture_fn=_blank_frames, ts_fn=lambda: "1",
                            monitor=StubMonitor(), batch_review=True, telemetry_start=False))
    url = next(gen)
    rq = page.request
    for fmt in ("single_elim", "double_elim"):
        tid = rq.post(url + "/tournament/new", data={"name": "bye " + fmt, "format": fmt,
                                                      "legs_to_win": 1, "ranked": False}).json()["tournament_id"]
        ids = [rq.post(url + "/tournament/%s/entrant" % tid, data={"name": n}).json()["entrant_id"]
               for n in ("cupann", "cupbob", "cupcid")]
        assert rq.post(url + "/tournament/%s/draw" % tid, data={"order": ids}).ok
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="visible", timeout=10_000)
    if page.locator("#user-pane").is_visible():
        page.click("#user-close")
    page.click("#view-tournaments")
    for fmt in ("single_elim", "double_elim"):
        page.locator("#t-list button", has_text="bye " + fmt).first.click()
        card = page.locator("#t-bracket [data-match]", has_text="cupann").first
        expect(card).to_contain_text("bye")
        expect(card).not_to_contain_text("TBD")
        expect(card).not_to_contain_text("wins")
        page.click("#t-detail-back")
    for _ in gen:
        pass


def test_the_match_strip_shows_no_slot_id(cup_live):
    page, _url, _tid = cup_live
    expect(page.locator("#t-match-strip")).to_be_visible()
    expect(page.locator("#t-match-strip-text")).to_contain_text("cupann vs cupbob")
    expect(page.locator("#t-match-strip-text")).not_to_contain_text("se-r")


def test_the_back_key_closes_the_menu_first_and_then_leaves_the_cup(cup_drawn):
    """With a popover open: back closes the ⋯ menu (or the Retire list) and stays in the cup;
    the next back goes to the list, never out of the page."""
    page, _url, _tid, _ids = cup_drawn
    url = page.url
    page.click("#t-detail-menu")
    page.click("#t-menu-retire")
    expect(page.locator("#t-retire-pick")).to_be_visible()
    page.go_back()
    expect(page.locator("#t-retire-pick")).to_be_hidden()
    expect(page.locator("#t-screen-detail")).to_be_visible()
    page.go_back()
    expect(page.locator("#t-screen-list")).to_be_visible()
    assert page.url == url


def test_a_paused_match_resumed_shows_the_instruction_during_play(cup_live):
    """the same instruction after a pause (New game → Abandon & continue)."""
    page, url, _tid = cup_live
    page.click("#newgame")
    page.click("#abandon-yes")
    if page.locator("#setup-pane").is_visible():
        page.click("#setup-cancel")
    page.click("#view-tournaments")
    page.locator("#t-list button", has_text="friday cup").first.click()
    page.click("#t-resume-match")
    expect(page.locator("#msg")).to_be_visible()
    resumed = "Match resumed from the last confirmed dart — pull any darts in the board before you throw."
    expect(page.locator("#msg")).to_have_text(resumed)
    # The poll re-renders about every 400 ms; the line used to fall back to "0 darts" on the next
    # one (CI flake). It stays until the first dart or a pull.
    page.wait_for_timeout(2500)
    expect(page.locator("#msg")).to_have_text(resumed)


def test_back_on_the_tournaments_list_goes_to_the_trainer_view(ui):
    """back / Escape on the Tournaments list is the Trainer button in the
    view bar — never leaving the page; a further back on the start screen is as before."""
    _tournaments(ui)
    url = ui.url
    ui.keyboard.press("Escape")
    expect(ui.locator("#tournaments-root")).to_be_hidden()
    expect(ui.locator("#start")).to_be_visible()
    _tournaments(ui)
    ui.locator("#t-new-btn").click()
    _back_key_ready(ui)
    ui.go_back()
    expect(ui.locator("#t-screen-list")).to_be_visible()
    _back_key_ready(ui)
    ui.go_back()
    expect(ui.locator("#tournaments-root")).to_be_hidden()
    expect(ui.locator("#start")).to_be_visible()
    assert ui.url == url
