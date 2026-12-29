"""An open pool through the pages a player uses: made from Play, any open match, late and early
leavers, playoffs. And what the cups gained with it: any ready match, own start and finish.

Standing rule: DOM ids, HTTP endpoints and user-visible text only — never app globals.
"""
import re

import httpx
import pytest
from playwright.sync_api import expect

from trainer.server import create_app
from trainer.tests.conftest import StubMonitor, _blank_frames, _serve
from trainer.tests.test_tournament_recovery import _throw
from trainer.tests.ui.test_setup_roster import _ensure_players

FOUR = ["poolann", "poolbob", "poolcat", "pooldan"]


@pytest.fixture
def board(tmp_path):
    gen = _serve(create_app(str(tmp_path), capture_fn=_blank_frames, ts_fn=lambda: "1",
                            monitor=StubMonitor(), batch_review=True, telemetry_start=False))
    url = next(gen)
    with httpx.Client(base_url=url, timeout=20) as c:
        yield c
    for _ in gen:
        pass


def _make(c, names=FOUR, **kw):
    r = c.post("/tournament/new", json={
        "name": "party", "format": "open_pool", "legs_to_win": 1, "ranked": False, "start": 170,
        "starter_mode": "off", "entrants": [n if isinstance(n, dict) else {"name": n} for n in names], **kw})
    assert r.status_code == 200, r.text
    return r.json()["tournament_id"]


def _state(c, tid):
    return c.get("/tournament/%s" % tid).json()


def _check_out(c):
    """170 in three darts, for whoever throws first."""
    for dart in ("T20", "T20"):
        _throw(c, dart)
    assert c.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 0.0}}).status_code == 200


def _win(c, tid, a, b):
    """The open match of `a` and `b`, won by whoever of them throws first, and its result left."""
    s = _state(c, tid)
    ids = {k for k, e in s["entrants"].items() if e["name"] in (a, b)}
    slot = next(x["slot_id"] for x in s["playable_slots"] if {x["a"], x["b"]} == ids)
    assert c.post("/tournament/%s/match/start" % tid, json={"slot_id": slot}).status_code == 200
    _check_out(c)
    assert not _state(c, tid)["in_flight"]
    assert c.post("/game/abandon", json={"reason": "post_game"}).status_code == 200


def _open(page, c, name="party", size=(800, 1280)):
    page.set_default_timeout(8000)
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.goto(str(c.base_url), wait_until="domcontentloaded")
    page.wait_for_selector("#view-tournaments", state="visible", timeout=10_000)
    if page.locator("#user-pane").is_visible():
        page.click("#user-close")
    page.click("#view-tournaments")
    page.locator("#t-list button", has_text=name).first.click()
    expect(page.locator("#t-bracket-block")).to_be_visible()


def _who(page, name):
    return page.locator("#t-who-chips button", has_text=name)


def _choose(page, option, label):
    page.locator("#t-screen-create [data-opt='%s'], #t-playoffs-block [data-opt='%s']" % (option, option)) \
        .get_by_role("radio", name=label, exact=True).click()


# ── made from Play ───────────────────────────────────────────────────────────────────────
def _party_from_play(ui, names):
    _ensure_players(ui, names)
    ui.evaluate("(l) => localStorage.setItem('dt_play_lineup', JSON.stringify(l))", names)
    ui.click("#view-play")
    expect(ui.locator("#play-lineup .play-check[aria-pressed='true']")).to_have_count(len(names))
    ui.locator(".play-shelf-tile[data-mode='party_tournament']").click()


def test_play_takes_its_checked_players_into_a_new_tournament(ui):
    _party_from_play(ui, FOUR)
    expect(ui.locator("#t-screen-create")).to_be_visible()
    expect(ui.locator("#t-create-name")).to_have_value(re.compile(r"^Party \d+ [A-Z][a-z]{2}$"))
    expect(ui.locator("#t-create-names")).to_have_text(" · ".join(FOUR))
    expect(ui.locator("#t-create-guess")).to_be_hidden()
    ui.click("#t-create-go")
    expect(ui.locator("#t-who-chips button")).to_have_count(4)
    expect(ui.locator("#t-detail-meta")).to_contain_text("Open pool · 501 double out · best of 1 · 0 played")
    c = ui.request.get(ui.url.rstrip("/") + "/tournaments").json()
    cfg = ui.request.get(ui.url.rstrip("/") + "/tournament/" + c[0]["tournament_id"]).json()["cfg"]
    assert (cfg["target_games"], cfg["starter_mode"], cfg["ranked"]) == (3, "bulloff_nearest", False)


def test_cancel_goes_back_to_play_when_play_opened_it(ui):
    _party_from_play(ui, FOUR)
    ui.click("#t-create-cancel")
    expect(ui.locator("#play-root")).to_be_visible()
    expect(ui.locator("#play-lineup .play-check[aria-pressed='true']")).to_have_count(4)
    # and + New stays in Tournaments
    ui.click("#view-tournaments")
    ui.click("#t-new-btn")
    expect(ui.locator("#t-create-players")).to_be_hidden()
    ui.click("#t-create-cancel")
    expect(ui.locator("#t-screen-list")).to_be_visible()


# ── the create form ──────────────────────────────────────────────────────────────────────
def test_ranked_is_offered_only_where_the_board_keeps_it(ui):
    ui.click("#view-tournaments")
    ui.click("#t-new-btn")
    ranked = ui.locator("#t-create-ranked")
    expect(ranked).to_be_enabled()
    expect(ranked).to_be_checked()
    _choose(ui, "start", "301")
    expect(ranked).to_be_disabled()
    expect(ranked).not_to_be_checked()
    expect(ui.locator("#t-create-ranked-note")).to_have_text("Ranked is 501 with double out.")
    _choose(ui, "start", "501")
    expect(ranked).to_be_checked()
    ui.click("#t-create-handicap")
    expect(ui.locator("#t-create-ranked-note")).to_have_text("Ranked is played without handicap.")


def test_one_leg_opens_with_a_bull_off_until_somebody_picks_another_start(ui):
    ui.click("#view-tournaments")
    ui.click("#t-new-btn")
    starter = ui.locator("#t-create-opts [data-opt='starter'] [aria-checked='true']")
    before = starter.inner_text()
    _choose(ui, "best_of", "1")
    expect(starter).to_have_text("Bull-off · nearest dart")
    _choose(ui, "best_of", "3")
    expect(starter).to_have_text(before)
    _choose(ui, "starter", "Random")
    _choose(ui, "best_of", "1")
    expect(starter).to_have_text("Random")


def test_the_evening_is_reckoned_while_it_is_set_up(ui):
    ui.click("#view-tournaments")
    ui.click("#t-new-btn")
    time = ui.locator("#t-create-estimate")
    _choose(ui, "format", "Round robin")
    ui.locator("#t-create-n [data-n='4']").click()
    expect(time).to_have_text(re.compile(r"^6 matches · about .+, up to .+"))
    four = time.inner_text()
    ui.locator("#t-create-n [data-n='10']").click()
    expect(time).to_have_text(re.compile(r"^45 matches"))
    expect(ui.locator("#t-create-long")).not_to_be_empty()
    assert time.inner_text() != four


def test_each_player_gets_their_own_rules_with_handicap_on(ui):
    _party_from_play(ui, FOUR)
    ui.click("#t-create-handicap")
    ui.locator("#t-create-names [aria-label='poolbob start']").get_by_text("301", exact=True).click()
    ui.locator("#t-create-names button[aria-label='poolbob double out']").click()
    ui.click("#t-create-go")
    row = ui.locator("#t-standings [data-row]", has_text="poolbob")
    expect(row).to_contain_text("301 straight out")
    expect(ui.locator("#t-standings [data-row]", has_text="poolann")).not_to_contain_text("out")


# ── the pool ─────────────────────────────────────────────────────────────────────────────
def test_tapping_who_is_ready_narrows_the_matches_and_never_moves_the_names(board, page):
    _make(board)
    _open(page, board)
    expect(page.locator("#t-bracket [data-pair]")).to_have_count(5)         # and the one on the card
    where = _who(page, "poolcat").bounding_box()
    _who(page, "poolcat").click()
    expect(page.locator("#t-bracket [data-pair]")).to_have_count(2)
    expect(page.locator("#t-next-label")).to_contain_text("poolcat")
    assert _who(page, "poolcat").bounding_box() == where
    _who(page, "pooldan").click()
    expect(page.locator("#t-next-label")).to_have_text("poolcat vs pooldan")
    expect(page.locator("#t-bracket [data-pair]")).to_have_count(0)
    page.click("#t-who-clear")
    expect(page.locator("#t-bracket [data-pair]")).to_have_count(5)


def test_two_who_have_met_are_told_so(board, page):
    tid = _make(board)
    _win(board, tid, "poolann", "poolbob")
    _open(page, board)
    _who(page, "poolann").click()
    _who(page, "poolbob").click()
    expect(page.locator("#t-bracket")).to_contain_text("They have already played each other.")
    expect(page.locator("#t-next-up")).to_be_hidden()


def test_any_open_match_starts_from_the_list(board, page):
    tid = _make(board)
    _open(page, board)
    row = page.locator("#t-bracket [data-pair]", has_text="poolbob vs pooldan")
    row.get_by_role("button").click()
    expect(page.locator("#tournaments-root")).to_be_hidden()
    s = _state(board, tid)
    assert [s["entrants"][e]["name"] for e in s["live_match"]["entrants"]] == ["poolbob", "pooldan"]


def test_after_a_match_the_page_is_back_in_the_pool(board, page):
    """The table has the result, and whoever was tapped before the match is not tapped any more."""
    _make(board)
    _open(page, board)
    _who(page, "poolbob").click()
    _who(page, "pooldan").click()
    page.click("#t-start-match")
    expect(page.locator("#tournaments-root")).to_be_hidden()
    for y in (103.0, 103.0, 0.0):
        assert board.post("/review/add", json={"contact_mm": {"x": 0.0, "y": y}}).status_code == 200
    assert board.post("/visit/new", json={}).status_code == 200
    expect(page.locator("#t-who")).to_be_visible(timeout=10_000)
    expect(page.locator("#t-who-chips [aria-pressed='true']")).to_have_count(0)
    expect(page.locator("#t-detail-meta")).to_contain_text("1 played")
    expect(page.locator("#t-standings [data-row]", has_text="poolbob")).to_contain_text("1–0")


def test_a_latecomer_joins_with_their_own_rules(board, page):
    tid = _make(board, handicap=True)
    _win(board, tid, "poolann", "poolbob")
    _open(page, board)
    expect(page.locator("#t-add")).to_be_hidden()
    page.click("#t-pool-add")
    page.locator("#t-add-rules").get_by_text("301", exact=True).click()
    page.fill("#t-entrant-name", "poolzoe")
    page.click("#t-entrant-add")
    expect(_who(page, "poolzoe")).to_be_visible()
    e = next(x for x in _state(board, tid)["entrants"].values() if x["name"] == "poolzoe")
    assert e["start"] == 301


def test_leaving_a_pool_keeps_the_results(board, page):
    tid = _make(board)
    _win(board, tid, "poolann", "poolbob")
    _open(page, board)
    asked = []
    page.on("dialog", lambda d: (asked.append(d.message), d.accept()))
    page.click("#t-detail-menu")
    page.click("#t-menu-retire")
    expect(page.locator("#t-retire-why")).to_contain_text("Their results stay")
    page.locator("#t-retire-list button", has_text="poolbob").click()
    expect(_who(page, "poolbob")).to_have_count(0)
    row = page.locator("#t-standings [data-row]", has_text="poolbob")
    expect(row).to_contain_text("left")
    expect(row).to_contain_text("0–1")
    assert asked and "walkover" not in asked[0]


def test_whoever_left_comes_back_with_one_tap(board, page):
    """The same player: the result and their own rules are still there."""
    tid = _make(board, ["poolann", {"name": "poolbob", "start": 301, "out": "straight"}, "poolcat"], handicap=True)
    for n in ("poolann", "poolbob", "poolcat"):
        board.post("/roster", json={"player": n})
    _win(board, tid, "poolann", "poolbob")
    left = next(k for k, e in _state(board, tid)["entrants"].items() if e["name"] == "poolbob")
    assert board.post("/tournament/%s/retire" % tid, json={"entrant_id": left}).status_code == 200
    _open(page, board)
    expect(_who(page, "poolbob")).to_have_count(0)
    page.click("#t-pool-add")
    expect(page.locator("#t-roster button", has_text="poolann")).to_have_count(0)      # is here already
    page.locator("#t-roster button", has_text="poolbob").click()
    expect(_who(page, "poolbob")).to_be_visible()
    expect(page.locator("#t-msg")).to_have_text("poolbob is back · 301 straight out")
    row = page.locator("#t-standings [data-row]", has_text="poolbob")
    expect(row).to_contain_text("0–1")
    expect(row).not_to_contain_text("left")
    assert len(_state(board, tid)["entrants"]) == 3


def test_the_table_reads_games_wins_and_legs(board, page):
    tid = _make(board)
    _win(board, tid, "poolann", "poolbob")
    _win(board, tid, "poolann", "poolcat")
    _open(page, board)
    first = page.locator("#t-standings [data-row]").first
    for text in ("poolann", "2–0", "100", "+2"):
        expect(first).to_contain_text(text)
    expect(first).not_to_contain_text("fewer than 2 games")
    expect(page.locator("#t-standings [data-row]", has_text="poolbob")).to_contain_text("fewer than 2 games")


def test_a_pool_without_players_asks_for_two(board, page):
    _make(board, names=[])
    _open(page, board)
    expect(page.locator("#t-entrant-name")).to_be_visible()
    expect(page.locator("#t-bracket")).to_contain_text("Add two players to begin.")
    for n in ("poolann", "poolbob"):
        page.fill("#t-entrant-name", n)
        page.click("#t-entrant-add")
        expect(page.locator("#t-entrant-name")).to_have_value("")
    expect(page.locator("#t-next-label")).to_have_text("poolann vs poolbob")


# ── the end ──────────────────────────────────────────────────────────────────────────────
def test_playoffs_offer_only_the_sizes_there_are_players_for(board, page):
    tid = _make(board)
    _open(page, board)
    page.click("#t-pool-playoffs")
    size = page.locator("#t-po-opts [data-opt='size'] button")
    expect(size).to_have_text(["Final", "Top 4"])                    # nothing played: no leader yet
    page.click("#t-detail-back")
    expect(page.locator("#t-playoffs-block")).to_be_hidden()
    expect(page.locator("#t-bracket-block")).to_be_visible()
    _win(board, tid, "poolann", "poolbob")
    _open(page, board)
    page.click("#t-pool-playoffs")
    expect(size).to_have_text(["Crown the leader", "Final", "Top 4"])
    expect(page.locator("#t-po-open")).to_contain_text("5 pool matches stay unplayed.")


def test_top_four_then_any_semi_final_first(board, page):
    tid = _make(board)
    _win(board, tid, "poolann", "poolbob")
    _open(page, board)
    page.click("#t-pool-playoffs")
    _choose(page, "best_of", "1")
    page.click("#t-po-bronze")
    expect(page.locator("#t-po-seeds li")).to_have_count(4)
    expect(page.locator("#t-po-estimate")).to_have_text(re.compile(r"^4 matches"))
    page.click("#t-po-go")
    expect(page.locator("#t-who")).to_be_hidden()
    expect(page.locator("#t-pool-bar")).to_be_hidden()
    expect(page.locator("#t-bracket")).to_contain_text("3rd place")
    keys = page.locator("#t-bracket [data-start]")
    expect(keys).to_have_count(2)
    second = keys.nth(1).get_attribute("data-start")
    keys.nth(1).click()
    expect(page.locator("#tournaments-root")).to_be_hidden()
    assert _state(board, tid)["live_match"]["slot_id"] == second


def test_the_leader_is_crowned_at_once(board, page):
    tid = _make(board)
    _win(board, tid, "poolcat", "pooldan")
    leader = _state(board, tid)["standings"][0]["entrant"]
    name = _state(board, tid)["entrants"][leader]["name"]
    _open(page, board)
    page.click("#t-pool-playoffs")
    _choose(page, "size", "Crown the leader")
    expect(page.locator("#t-po-go")).to_have_text("Crown " + name)
    page.click("#t-po-go")
    expect(page.locator("#t-standings")).to_contain_text(name)
    expect(page.locator("#t-standings")).to_contain_text("tournament winner · 1W 0L")
    expect(page.locator("#t-pool-bar")).to_be_hidden()
    assert _state(board, tid)["completed"] is True


def test_one_filled_key_on_the_pool_and_the_playoffs_take_it_last(board, page):
    """While a match can be played, Start match is the thing to do; after the last one, the playoffs."""
    filled = "#t-screen-detail button.bg-accent:visible"
    tid = _make(board, names=FOUR[:3])
    _open(page, board)
    page.click("#t-pool-add")
    expect(page.locator(filled)).to_have_text(["Start match"])
    for a, b in (("poolann", "poolbob"), ("poolann", "poolcat"), ("poolbob", "poolcat")):
        _win(board, tid, a, b)
    _open(page, board)
    expect(page.locator(filled)).to_have_text(["Start playoffs…"])
    expect(page.locator("#t-bracket")).to_contain_text("Everybody has played everybody.")


# ── the cups ─────────────────────────────────────────────────────────────────────────────
def test_a_cup_starts_any_ready_match(board, page):
    tid = board.post("/tournament/new", json={"name": "cup night", "format": "single_elim", "legs_to_win": 1,
                                              "ranked": False}).json()["tournament_id"]
    ids = [board.post("/tournament/%s/entrant" % tid, json={"name": n}).json()["entrant_id"] for n in FOUR]
    assert board.post("/tournament/%s/draw" % tid, json={"order": ids}).status_code == 200
    _open(page, board, "cup night")
    keys = page.locator("#t-bracket [data-start]")
    expect(keys).to_have_count(2)
    slot = keys.nth(1).get_attribute("data-start")
    keys.nth(1).click()
    expect(page.locator("#tournaments-root")).to_be_hidden()
    assert _state(board, tid)["live_match"]["slot_id"] == slot


@pytest.mark.parametrize("size", [(800, 1280), (1280, 800), (412, 915)])
def test_nothing_runs_off_the_side(board, page, size):
    long = ["poolalexandra the great", "poolmaximilian junior", "poolroberta", "pooldan"]
    tid = _make(board, names=long, handicap=True)
    _win(board, tid, long[0], long[1])
    _open(page, board, size=size)
    page.click("#t-pool-add")
    fits = "() => document.documentElement.scrollWidth <= window.innerWidth"
    assert page.evaluate(fits)
    cut = page.evaluate("""() => [...document.querySelectorAll('#t-screen-detail *')]
        .filter(e => e.offsetParent && e.getBoundingClientRect().right > window.innerWidth + 1).map(e => e.id || e.textContent)""")
    assert cut == []
    page.click("#t-pool-playoffs")
    assert page.evaluate(fits)
