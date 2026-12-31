"""The two questions a player answers, on a real board with a stats server: may my games leave the
board, and after a yes, may my scores be on the Global board.

Asked once per player: when the name is added, or before their next game. Yes and No look alike,
Cancel starts nothing, and no answer counts as no.
"""
import os

import pytest
from playwright.sync_api import expect

from trainer import identity
from trainer.central_client import Submitter
from trainer.outbox import Outbox
from trainer.server import create_app
from trainer.tests.conftest import StubMonitor, _blank_frames, _serve
from trainer.tests.test_send_consent import Central, _mm

pytestmark = [pytest.mark.asks_players,
              pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")]

PANE = "#sharing-pane"


@pytest.fixture
def board(tmp_path, page):
    central = Central()
    central.base = "https://stats.example"
    sub = Submitter(central, Outbox(str(tmp_path)), auto_flush=False, rig_id="board-a")
    app = create_app(str(tmp_path), capture_fn=_blank_frames, ts_fn=lambda: "1", monitor=StubMonitor(),
                     batch_review=True, telemetry_start=False, submitter=sub, rig_id="board-a")
    page.set_viewport_size({"width": 1280, "height": 800})
    for url in _serve(app):
        page.base, page.outbox = url, sub.outbox
        yield page


def _open(page, *known, path=""):
    """The board's page with these players already on it (nobody asked yet)."""
    for name in known:
        assert page.request.post(page.base + "/roster", data={"player": name}).ok
    page.goto(page.base + path, wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="visible", timeout=10_000)
    if page.locator("#user-pane").is_visible():
        page.click("#user-close")
    return page


def _row(page, name):
    rows = page.request.get(page.base + "/roster").json()["players"]
    return next(r for r in rows if r["name"].lower() == name.lower())


def _says(page, name, yes):
    assert page.request.post(page.base + "/roster/sharing", data={"player": name, "yes": yes}).ok


def _shows(page, name, show):
    assert page.request.post(page.base + "/roster/global", data={"player": name, "show": show}).ok


def _pill(page, name):
    return page.locator("#user-list > div").filter(has_text=name).first.locator(".roster-global")


def _tap(page, button):
    """Tap an answer; a question that follows another keeps its buttons shut for a moment."""
    expect(page.locator(button)).to_be_enabled(timeout=3_000)
    page.click(button)


def _status(page):
    return page.request.get(page.base + "/status").json()


def _began(page, mode):
    """The board plays `mode`; its page shows it."""
    page.wait_for_function("m => fetch('/status').then(r => r.json()).then(s => s.mode === m)", arg=mode)
    expect(page.locator("#start")).to_be_hidden(timeout=10_000)


def _finished_301(page, *players):
    """A finished game, started by a caller that can not ask: it goes ahead and stays on the board."""
    rq = page.request
    assert rq.post(page.base + "/game/new", data={"mode": "x01", "player": players[0], "config": {
        "players": list(players), "start": 301}}).ok
    ending = (("T20", "T20", "T20"), *[("S1", "S1", "S1")] * (len(players) - 1), ("T20", "T7", "D20"))
    for visit in ending:
        for d in visit:
            assert rq.post(page.base + "/throw", data={"confirmed_mm": _mm(d), "proposed_mm": _mm(d),
                                                       "source": "model"}).ok
        assert rq.post(page.base + "/visit/new", data={}).ok
    assert _status(page)["is_over"] is True


def _play_as(page, name):
    page.click("#user-chip")
    page.locator("#user-list .roster-name").filter(has_text=name).first.click()
    expect(page.locator("#user-pane")).to_be_hidden()


def _start_x01(page):
    page.locator("#modes button").filter(has_text="501").first.click()
    expect(page.locator("#setup-pane")).to_be_visible()
    page.click("#setup-start")


def test_adding_a_player_asks_once_and_keeps_the_answer(board):
    page = _open(board)
    page.click("#user-chip")
    page.fill("#user-add", "Ann")
    page.click("#user-add-go")
    expect(page.locator(PANE)).to_be_visible()
    expect(page.locator("#sharing-head")).to_have_text("Ann, send your games to stats.example?")
    expect(page.locator("#sharing-yes")).to_have_text("Yes, send my games")
    expect(page.locator("#sharing-no")).to_have_text("No, keep them here")
    page.click("#sharing-no")
    expect(page.locator(PANE)).to_be_hidden()
    expect(page.locator("#user-pane")).to_be_visible()
    assert _row(page, "Ann")["sharing"] == "no"
    # Players shows what follows from it
    expect(_pill(page, "Ann")).to_have_text("Global OFF")
    page.click("#user-close")
    # and the first game asks nothing again
    _start_x01(page)
    _began(page, "x01")
    expect(page.locator(PANE)).to_be_hidden()


def test_a_yes_to_sending_is_followed_by_the_question_about_global(board):
    page = _open(board)
    page.click("#user-chip")
    page.fill("#user-add", "Ann")
    page.click("#user-add-go")
    page.click("#sharing-yes")
    expect(page.locator("#sharing-head")).to_have_text("Ann, show your scores on the Global board?")
    expect(page.locator("#sharing-yes")).to_have_text("Yes, show my scores")
    expect(page.locator("#sharing-no")).to_have_text("No, keep me off")
    # a double tap on the first yes must not answer this one
    expect(page.locator("#sharing-yes")).to_be_disabled()
    row = _row(page, "Ann")
    assert (row["sharing"], row["global"]) == ("yes", "ask")
    _tap(page, "#sharing-yes")
    expect(page.locator(PANE)).to_be_hidden()
    assert _row(page, "Ann")["global"] == "yes"
    expect(_pill(page, "Ann")).to_have_text("Global ON")


def test_the_global_switch_asks_to_go_on_and_goes_off_in_one_tap(board):
    page = _open(board, "Ann")
    _says(page, "Ann", True)
    page.click("#user-chip")
    pill = _pill(page, "Ann")
    expect(pill).to_have_text("Global OFF")
    pill.click()
    expect(page.locator("#sharing-head")).to_have_text("Ann, show your scores on the Global board?")
    page.click("#sharing-cancel")
    expect(page.locator(PANE)).to_be_hidden()
    assert _row(page, "Ann")["global"] == "ask"
    pill.click()
    _tap(page, "#sharing-yes")
    expect(pill).to_have_text("Global ON")
    pill.click()
    expect(pill).to_have_text("Global OFF")
    expect(page.locator(PANE)).to_be_hidden()
    assert _row(page, "Ann")["global"] == "no"


def test_players_from_before_the_question_are_asked_at_their_next_game(board):
    """A yes to sending is no yes to Global, and nobody is on it until they say so."""
    page = _open(board, "Ann")
    _says(page, "Ann", True)
    _play_as(page, "Ann")
    _start_x01(page)
    expect(page.locator("#sharing-head")).to_have_text("Ann, show your scores on the Global board?")
    assert _status(page)["mode"] is None
    page.click("#sharing-no")
    _began(page, "x01")
    assert _row(page, "Ann")["global"] == "no"


def test_yes_and_no_look_alike_and_neither_is_marked(board):
    page = _open(board)
    page.click("#user-chip")
    page.fill("#user-add", "Ann")
    page.click("#user-add-go")
    expect(page.locator(PANE)).to_be_visible()
    look = """id => { const e = document.getElementById(id), s = getComputedStyle(e), b = e.getBoundingClientRect()
      return [s.backgroundColor, s.color, s.borderColor, s.borderWidth, s.fontSize, s.fontWeight,
              Math.round(b.width), Math.round(b.height), Math.round(b.top)] }"""
    assert page.evaluate(look, "sharing-yes") == page.evaluate(look, "sharing-no")
    assert page.evaluate("() => document.activeElement.id") not in ("sharing-yes", "sharing-no")


def test_a_start_asks_every_player_without_an_answer_then_begins(board):
    page = _open(board, "Ann", "Bob", "Cat")
    _says(page, "Bob", True)
    _shows(page, "Bob", False)
    _finished_301(page, "Ann", "Bob", "Cat")
    page.goto(page.base, wait_until="domcontentloaded")
    page.evaluate("""() => localStorage.setItem('dt_last_game', JSON.stringify(
        {mode: 'x01', players: ['Ann', 'Bob', 'Cat'], cfg: {players: ['Ann', 'Bob', 'Cat'], start: 301}}))""")
    page.click("#results")
    page.get_by_role("button", name="Play again").click(timeout=10_000)      # Bob starts, then Cat, Ann
    expect(page.locator(PANE)).to_be_visible()
    expect(page.locator("#sharing-head")).to_contain_text("Cat,")
    expect(page.locator("#sharing-step")).to_have_text("1 of 2")
    assert _status(page)["mode"] is None, "nothing starts before the answers"
    page.click("#sharing-yes")
    # the second question is still Cat's, so the count of people stays
    expect(page.locator("#sharing-head")).to_have_text("Cat, show your scores on the Global board?")
    expect(page.locator("#sharing-step")).to_have_text("1 of 2")
    _tap(page, "#sharing-no")
    expect(page.locator("#sharing-head")).to_contain_text("Ann,")
    expect(page.locator("#sharing-step")).to_have_text("2 of 2")
    # a double tap on the first answer must not answer for the next player
    expect(page.locator("#sharing-yes")).to_be_disabled()
    expect(page.locator("#sharing-yes")).to_be_enabled(timeout=3_000)
    page.click("#sharing-no")
    _began(page, "x01")
    assert [_row(page, n)["sharing"] for n in ("Cat", "Bob", "Ann")] == ["yes", "yes", "no"]
    assert _row(page, "Cat")["global"] == "no"


def test_cancel_and_the_back_key_start_nothing_and_leave_the_question_open(board):
    page = _open(board, "Ann")
    _play_as(page, "Ann")
    for leave in (lambda: page.click("#sharing-cancel"), lambda: page.keyboard.press("Escape")):
        page.locator("#modes button").filter(has_text="501").first.click()
        page.click("#setup-start")
        expect(page.locator(PANE)).to_be_visible()
        leave()
        expect(page.locator(PANE)).to_be_hidden()
        expect(page.locator("#setup-pane")).to_be_visible()       # back where the start was
        expect(page.locator("#msg-start")).to_have_text("")
        assert _status(page)["mode"] is None
        assert _row(page, "Ann")["sharing"] == "ask"
        page.click("#setup-cancel")


def test_an_answer_the_board_did_not_take_is_said_and_can_be_repeated(board):
    page = _open(board)
    page.route("**/roster/sharing", lambda r: r.abort())
    page.click("#user-chip")
    page.fill("#user-add", "Ann")
    page.click("#user-add-go")
    page.click("#sharing-no")
    expect(page.locator("#sharing-msg")).to_contain_text("Not saved")
    expect(page.locator(PANE)).to_be_visible()
    page.unroute("**/roster/sharing")
    page.click("#sharing-no")
    expect(page.locator(PANE)).to_be_hidden()
    assert _row(page, "Ann")["sharing"] == "no"


def test_a_page_that_may_not_answer_still_starts_the_game_and_it_stays_here(board):
    """A page connected through an older add-on cannot pass the answer on."""
    page = _open(board, "Ann")
    _play_as(page, "Ann")
    page.route("**/roster/sharing", lambda r: r.fulfill(status=403, json={"detail": "not relayed"}))
    _start_x01(page)
    page.click("#sharing-yes")
    _began(page, "x01")
    assert _row(page, "Ann")["sharing"] == "ask"


def test_my_settings_says_where_the_games_go_and_asks_again(board):
    page = _open(board, "Ann")
    _says(page, "Ann", True)
    _shows(page, "Ann", True)
    _open(page)
    page.click("#user-chip")
    page.locator("#user-list > div").filter(has_text="Ann").first.locator(".roster-id").click()
    expect(page.locator("#ms-sharing-say")).to_have_text("Your games are sent to stats.example.")
    expect(page.locator("#ms-global")).to_have_text("Global ON")
    expect(page.locator("#ms-grp-form")).to_be_visible()
    page.click("#ms-sharing-go")
    expect(page.locator(PANE)).to_be_visible()
    page.click("#sharing-no")
    expect(page.locator(PANE)).to_be_hidden()
    expect(page.locator("#ms-sharing-say")).to_have_text("Your games stay on this board.")
    expect(page.locator("#ms-global")).to_have_text("Global OFF")
    expect(page.locator("#ms-global")).to_be_disabled()
    # a group would never see these games: no field to join one
    expect(page.locator("#ms-grp-form")).to_be_hidden()
    expect(page.locator("#ms-grp-noid")).to_have_text("Your games stay on this board, so a group can not see them.")
    assert _row(page, "Ann")["sharing"] == "no"


def _player_id(page, name, key=".roster-id"):
    _open(page)
    page.click("#user-chip")
    page.locator("#user-list > div").filter(has_text=name).first.locator(key).click()


def test_a_player_whose_id_left_the_board_can_still_stop_what_waits(board):
    page = _open(board, "Ann")
    _says(page, "Ann", True)
    npub = page.request.get(page.base + "/identity/status", params={"player": "Ann"}).json()["npub"]
    assert page.request.post(page.base + "/identity/forget", data={"player": "Ann", "npub": npub}).ok
    _player_id(page, "Ann", ".roster-closed-id")
    expect(page.locator("#claim-still-say")).to_have_text(
        "Games of Ann that wait on this board are still sent to stats.example.")
    if shots := os.environ.get("DT_SHOTS"):
        page.screenshot(path=shots + "/still.png")
    page.click("#claim-still-stop")
    expect(page.locator("#claim-restore-msg")).to_have_text("Stopped. No more games of Ann are sent.")
    expect(page.locator("#claim-still")).to_be_hidden()
    status = page.request.get(page.base + "/identity/status", params={"player": "Ann"}).json()
    assert "still_sends" not in status


def test_the_players_list_offers_the_stop_for_a_player_who_was_removed(board):
    """Remove takes the row away, and with it the way to that player's screen."""
    page = _open(board, "Ann", "Bob")
    _says(page, "Ann", True)
    _says(page, "Bob", False)
    npub = page.request.get(page.base + "/identity/status", params={"player": "Ann"}).json()["npub"]
    page.outbox.enqueue("highscore", {"player": "Ann", "game_mode": "x01_301", "score": 12})
    assert page.request.post(page.base + "/identity/forget", data={"player": "Ann", "npub": npub}).ok
    assert page.request.post(page.base + "/roster/remove", data={"player": "Ann"}).ok
    _open(page)
    page.click("#user-chip")
    expect(page.locator("#user-list > div").filter(has_text="Bob")).to_be_visible()
    left = page.locator("#user-left > section")
    expect(left).to_have_count(1)
    expect(left.locator("p")).to_have_text("Games of Ann that wait on this board are still sent to stats.example.")
    if shots := os.environ.get("DT_SHOTS"):
        page.screenshot(path=shots + "/left.png")
    left.get_by_role("button", name="Stop sending them").click()
    expect(page.locator("#user-msg")).to_have_text("Stopped. No more games of Ann are sent.")
    expect(left).to_have_count(0)
    assert "still_sends" not in page.request.get(page.base + "/roster").json()


def test_restore_and_the_feedback_picture_say_what_they_send(board):
    page = _open(board, "Ann")
    _player_id(page, "Ann")
    page.click("#claim-more summary")
    expect(page.locator("#claim-restore-say")).to_have_text("Restore sends your Player ID to the stats server.")
    if shots := os.environ.get("DT_SHOTS"):
        page.screenshot(path=shots + "/restore.png", full_page=True)
    page.click("#claim-close")
    page.evaluate("document.getElementById('fb-pane').classList.remove('hidden')")
    expect(page.locator("#fb-shot-say")).to_have_text("The picture shows every name on the screen.")
    if shots := os.environ.get("DT_SHOTS"):
        page.screenshot(path=shots + "/feedback.png")


def test_a_tournament_match_waits_for_the_answers(board):
    page = board
    rq = page.request
    tid = rq.post(page.base + "/tournament/new", data={"name": "friday cup", "format": "single_elim",
                                                       "legs_to_win": 1, "ranked": False}).json()["tournament_id"]
    ids = [rq.post(page.base + "/tournament/%s/entrant" % tid, data={"name": n}).json()["entrant_id"]
           for n in ("Ann", "Bob")]
    assert rq.post(page.base + "/tournament/%s/draw" % tid, data={"order": ids}).ok
    _open(page)
    page.click("#view-tournaments")
    page.locator("#tournaments-root").get_by_text("friday cup").first.click()
    go = page.locator("#tournaments-root button").filter(has_text="Start match").first
    go.click()
    expect(page.locator(PANE)).to_be_visible()
    page.click("#sharing-cancel")
    expect(go).to_be_visible()
    assert _status(page)["mode"] is None
    go.click()
    page.click("#sharing-no")
    expect(page.locator("#sharing-step")).to_have_text("2 of 2")
    page.click("#sharing-no")
    _began(page, "match501")


def test_a_result_offers_the_question_to_a_player_who_was_never_asked(board):
    """An online match starts without the question, so its result carries it."""
    page = _open(board, "Ann")
    _finished_301(page, "Ann")
    page.goto(page.base, wait_until="domcontentloaded")
    page.locator("#results").click()
    line = page.locator("#summary-sharing")
    expect(line).to_contain_text("Ann’s games stay on this board. Send the next ones to stats.example?")
    page.click("#summary-sharing-go")
    page.click("#sharing-yes")
    _tap(page, "#sharing-no")
    expect(line).to_contain_text("Ann’s next game is sent to stats.example. Ann’s scores stay off the Global board.")
    expect(page.locator("#summary-sharing-go")).to_be_hidden()
    assert (_row(page, "Ann")["sharing"], _row(page, "Ann")["global"]) == ("yes", "no")


def test_a_result_offers_only_the_open_question(board):
    page = _open(board, "Ann")
    _says(page, "Ann", True)
    _finished_301(page, "Ann")
    page.goto(page.base, wait_until="domcontentloaded")
    page.locator("#results").click()
    line = page.locator("#summary-sharing")
    expect(line).to_contain_text("Ann’s scores are not on the Global board. Show the next ones there?")
    page.click("#summary-sharing-go")
    expect(page.locator("#sharing-head")).to_have_text("Ann, show your scores on the Global board?")
    page.click("#sharing-yes")
    expect(line).to_contain_text("Ann’s next scores go on the Global board.")
    expect(page.locator("#summary-sharing-go")).to_be_hidden()
    assert _row(page, "Ann")["global"] == "yes"


@pytest.mark.parametrize("size", [(360, 640), (800, 1280), (1280, 800)])
def test_the_question_fits_a_phone_and_both_tablets(board, size):
    page = _open(board)
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.click("#user-chip")
    page.fill("#user-add", "Maximiliane")
    page.click("#user-add-go")
    expect(page.locator(PANE)).to_be_visible()
    for head in ("send your games", "Global board"):
        expect(page.locator("#sharing-head")).to_contain_text(head)
        assert page.evaluate("() => document.querySelector('#sharing-pane').scrollWidth <= innerWidth")
        for i in ("sharing-yes", "sharing-no", "sharing-cancel"):
            page.locator("#" + i).scroll_into_view_if_needed()
            box = page.locator("#" + i).bounding_box()
            assert box["height"] >= 52 and box["x"] >= 0 and box["x"] + box["width"] <= size[0], (i, box)
            assert box["y"] + box["height"] <= size[1], (i, box)
        _tap(page, "#sharing-yes")
    expect(page.locator(PANE)).to_be_hidden()
