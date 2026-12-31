"""A tournament followed on a phone: the code on its page, and the page the code opens."""
import base64
import json
import re
from urllib.parse import urlparse

import pytest
from playwright.sync_api import expect

from trainer.tests.ui.test_party501 import MISS, T20
from trainer.tests.ui.test_viewer import _only_reads

BULL = (0.0, 0.0)

PHONE = {"width": 390, "height": 844}
NAMES = ["Ann", "Bob", "Cat", "Dan", "Eve", "Fay"]


@pytest.fixture
def board(live_server, page):
    """The tablet's part, without a tablet: calls that are not the phone's own."""
    class Board:
        url = live_server

        def post(self, path, **body):
            r = page.request.post(live_server + path, headers={"Content-Type": "application/json"}, data=json.dumps(body))
            assert r.ok, "%s failed: %s %s" % (path, r.status, r.text())
            return r.json()

        def get(self, path):
            return page.request.get(live_server + path).json()

        def tournament(self, fmt="open_pool", names=NAMES, **rules):
            return self.post("/tournament/new", name="Friday", format=fmt, legs_to_win=2, ranked=False,
                             entrants=[{"name": n} for n in names], **rules)["tournament_id"]

        def start(self, tid):
            slot = self.get("/tournament/" + tid)["playable_slots"][0]["slot_id"]
            return self.post("/tournament/%s/match/start" % tid, slot_id=slot)

        def throw(self, *spots):
            for x, y in spots:
                self.post("/review/add", contact_mm={"x": x, "y": y})
    return Board()


def _open(page, board, tid, size=PHONE):
    page.set_viewport_size(size)
    page.goto(board.url + "/?viewer=1&follow=" + tid, wait_until="domcontentloaded")
    expect(page.locator("#follow-name")).to_have_text("Friday", timeout=10_000)


def test_a_phone_follows_the_match_the_next_one_and_the_table(page, board):
    tid = board.tournament()
    asked = []
    page.on("request", lambda r: asked.append((r.method, urlparse(r.url).path)) if r.url.startswith("http") else None)
    _open(page, board, tid)
    expect(page.locator("#follow-live")).to_be_hidden()
    expect(page.locator("#follow-next")).to_contain_text("Next up")
    expect(page.locator("#follow-table [data-row]")).to_have_count(6)
    first = board.start(tid)["state"]["players"]
    sides = page.locator("#follow-live .fo-side")
    expect(sides).to_have_count(2, timeout=8_000)
    expect(sides.nth(0)).to_contain_text(first[0])
    expect(sides.nth(0)).to_contain_text("501")
    expect(page.locator("#follow-next")).not_to_contain_text(first[0])       # who plays now is not next
    board.throw(T20, T20)
    expect(sides.nth(0)).to_contain_text("381", timeout=8_000)               # the darts are still in the board
    expect(page.locator(".fo-darts")).to_have_text("T20 · T20")
    board.throw(MISS)
    board.post("/visit/commit")
    board.post("/visit/new")
    expect(page.locator(".fo-side.is-turn")).to_contain_text(first[1], timeout=8_000)
    assert _only_reads([(m, p) for m, p in asked if not p.startswith("/tournament/")]) == []
    assert "/events" not in [p for _m, p in asked], "the few places of the event stream are the board's own"
    assert len([p for _m, p in asked if p.startswith("/tournament/")]) <= 3, "the table only when it can have changed"


def test_a_tournament_that_is_over_is_asked_about_seldom(page, board):
    tid = board.tournament()
    board.post("/tournament/%s/cancel" % tid)
    _open(page, board, tid)
    asked = []
    page.on("request", lambda r: asked.append(1) if urlparse(r.url).path == "/status" else None)
    page.wait_for_timeout(8000)
    assert not asked


def test_a_phone_says_that_a_match_is_paused_and_who_won_the_last_one(page, board):
    tid = board.tournament(start=170)
    board.start(tid)
    who = board.get("/status")["state"]["players"]
    _open(page, board, tid)
    now = page.locator("#follow-live")
    expect(now).to_contain_text("On the board now", timeout=8_000)
    board.post("/game/abandon", reason="new_game")
    expect(now).to_contain_text("Paused", timeout=8_000)
    expect(now).to_contain_text(" vs ".join(who))
    board.post("/tournament/%s/match/resume" % tid)
    for _ in range(2):                                                       # one leg each opens: Ann has both
        while board.get("/status")["state"]["current_player"] != who[0]:
            board.throw(MISS, MISS, MISS)
            board.post("/visit/commit")
            board.post("/visit/new")
        board.throw(T20, T20, (0, 0))
        board.post("/visit/commit")
        board.post("/visit/new")
    expect(now).to_contain_text("%s beat %s 2–0" % tuple(who), timeout=14_000)


def test_the_phone_scrolls_and_changes_nothing(page, board):
    tid = board.tournament("round_robin", names=[*NAMES, "Gus", "Hal"], draw=True)
    _open(page, board, tid)
    expect(page.locator("#follow-table .tp-row").first).to_be_visible()
    box = page.locator("#follow")
    assert box.evaluate("(b) => b.scrollHeight > b.clientHeight && b.scrollWidth <= b.clientWidth")
    page.mouse.move(200, 400)
    page.mouse.wheel(0, 500)
    page.wait_for_function("() => document.getElementById('follow').scrollTop > 100")
    assert page.locator("#follow :is(button,a,input,select)").count() == 0
    before = board.get("/tournament/" + tid)
    page.mouse.click(200, 300)
    assert board.get("/tournament/" + tid) == before


def test_a_tournament_that_is_gone_and_a_board_that_is_away_say_so(page, board):
    tid = board.tournament()
    page.set_viewport_size(PHONE)
    page.goto(board.url + "/?viewer=1&follow=" + "0" * 32, wait_until="domcontentloaded")
    expect(page.locator("#follow-meta")).to_have_text("This tournament is not on the board any more.", timeout=10_000)
    _open(page, board, tid)
    expect(page.locator("#follow-lost")).to_be_hidden()
    page.route("**/status", lambda r: r.abort())
    expect(page.locator("#follow-lost")).to_contain_text("Is this phone on the board's Wi-Fi?", timeout=15_000)
    expect(page.locator("#follow-table [data-row]")).to_have_count(6)        # the last picture stays
    page.unroute("**/status")
    expect(page.locator("#follow-lost")).to_be_hidden(timeout=8_000)


@pytest.mark.parametrize("size", [(360, 740), (800, 1280), (1280, 800)], ids=lambda s: "%dx%d" % s)
def test_the_tournament_page_shows_the_code(ui, live_server, size):
    names = [{"name": n} for n in NAMES]
    r = ui.request.post(live_server + "/tournament/new", data=json.dumps({
        "name": "A rather long name for a Friday", "format": "open_pool", "legs_to_win": 1, "ranked": False, "entrants": names}),
        headers={"Content-Type": "application/json"})
    tid = r.json()["tournament_id"]
    ui.set_viewport_size({"width": size[0], "height": size[1]})
    ui.click("#view-tournaments")
    ui.get_by_text("A rather long name for a Friday").first.click()
    key = ui.locator("#t-follow")
    expect(key).to_have_text("Follow on a phone")
    box = key.bounding_box()
    assert box["height"] >= 40 and box["x"] >= 0 and box["x"] + box["width"] <= size[0], box
    assert key.evaluate("(k) => k.scrollWidth <= k.clientWidth"), "the key's words are cut off"
    key.click()
    img = ui.locator("#follow-code-img")
    expect(img).to_be_visible()
    url = _decoded(img.get_attribute("src"))
    assert url.endswith("/?viewer=1&follow=" + tid) and "localhost" not in url and "127.0.0.1" not in url
    pic = img.bounding_box()
    assert pic["y"] + pic["height"] <= size[1], "the whole code is in view"
    expect(ui.locator("#follow-code-url")).to_have_text(url)                 # for a phone that reads no code
    ui.click("#follow-close")
    expect(ui.locator("#t-detail-name")).to_be_visible()


def _decoded(data_uri):
    import cv2
    import numpy as np
    raw = np.frombuffer(base64.b64decode(data_uri.split(",", 1)[1]), np.uint8)
    img = cv2.imdecode(raw, cv2.IMREAD_COLOR)
    assert img is not None
    # OpenCV's reader misses some good codes at one size and reads them at another
    for scale in (1, 2, 0.5, 3):
        said = cv2.QRCodeDetector().detectAndDecode(cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST))[0]
        if said:
            return said
    raise AssertionError("the code can not be read")


def test_the_phone_lists_the_played_matches_under_the_table(page, board):
    tid = board.tournament(names=NAMES[:4], start=170)
    _open(page, board, tid)
    played = page.locator("#follow-played")
    expect(played).to_be_hidden()
    players = board.start(tid)["state"]["players"]
    for _leg in range(3):                                     # first to two; the start of a leg changes
        if board.get("/status")["is_over"]:
            break
        board.throw(T20, T20, BULL)
        board.post("/visit/commit")
        board.post("/visit/new")
    expect(played.locator("h2")).to_have_text("Played matches · 1", timeout=12_000)
    expect(played.locator("li")).to_be_visible()              # nothing to tap: the page takes no input
    expect(played.locator("li")).to_contain_text(re.compile("^(%s|%s) beat " % tuple(players)))
    table = page.locator("#follow-table").bounding_box()
    assert played.bounding_box()["y"] >= table["y"] + table["height"]
