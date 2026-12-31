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
    expect(ui.locator("#t-screen-plan")).to_contain_text("First matches")
    ui.click("#t-plan-go")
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
    expect(time).to_have_text(re.compile(r"^6 matches · about\s.+, up\sto\s.+"))
    four = time.inner_text()
    ui.locator("#t-create-n [data-n='10']").click()
    expect(time).to_have_text(re.compile(r"^45 matches"))
    expect(ui.locator("#t-create-long")).not_to_be_empty()
    assert time.inner_text() != four


def test_a_guess_about_the_time_changes_no_rule(ui):
    """The number tapped here only reckons the evening: nobody is in yet."""
    ui.click("#view-tournaments")
    ui.click("#t-new-btn")
    _choose(ui, "format", "Open pool")
    start = ui.locator("#t-create-opts [data-opt='start'] [aria-checked='true']")
    expect(start).to_have_text("501")
    for n in ("8", "10"):
        ui.locator("#t-create-n [data-n='%s']" % n).click()
        expect(ui.locator("#t-create-estimate")).not_to_be_empty()
        expect(start).to_have_text("501")


def test_a_big_pool_suggests_301_and_says_the_wait_and_the_playoffs(ui):
    names = ["poolann", "poolbob", "poolcat", "pooldan", "pooleve", "poolmax", "poolsam", "poolzoe"]
    _party_from_play(ui, names)
    start = ui.locator("#t-create-opts [data-opt='start'] [aria-checked='true']")
    expect(start).to_have_text("301")
    _choose(ui, "start", "501")
    time, extra = ui.locator("#t-create-estimate"), ui.locator("#t-create-playoffs")
    expect(time).to_have_text(re.compile(r"^12 matches · about\s.+, up\sto\s.+ · about\s\d+\smin\swait between matches$"))
    expect(extra).to_have_text(re.compile(r"^Plus about\s.+ for Top 4 playoffs, best of 3\.$"))
    said = extra.inner_text()
    ui.click("#t-create-go")
    expect(ui.locator("#t-plan-line")).to_contain_text("wait")
    expect(ui.locator("#t-plan-playoffs")).to_have_text(said)
    ui.click("#t-plan-back")
    _choose(ui, "format", "Round robin")
    expect(extra).to_be_hidden()


def test_each_player_gets_their_own_rules_with_handicap_on(ui):
    _party_from_play(ui, FOUR)
    ui.click("#t-create-handicap")
    ui.locator("#t-create-names [aria-label='poolbob start']").get_by_text("301", exact=True).click()
    ui.locator("#t-create-names button[aria-label='poolbob double out']").click()
    ui.click("#t-create-go")
    ui.click("#t-plan-go")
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


def test_the_table_says_what_a_short_run_counts_and_what_split_two_who_are_level(board, page):
    tid = _make(board, target_games=3)
    _win(board, tid, "poolann", "poolbob")
    _win(board, tid, "poolcat", "pooldan")
    _open(page, board)
    rows = page.locator("#t-standings [data-row]")
    for i, says in enumerate((True, True, False, False)):       # who lost has not thrown a dart here
        expect(rows.nth(i)).to_contain_text(re.compile(r"average \d+\.\d" if says else "0–1"))
    for a, b in (("poolann", "poolcat"), ("poolbob", "poolcat"), ("poolann", "pooldan")):
        _win(board, tid, a, b)
    _open(page, board)
    expect(page.locator("#t-pool-done")).to_have_text("poolbob and pooldan still need a match for 3 games each.")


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
    expect(page.locator("#t-po-tie")).to_be_hidden()                 # and nobody is level on anything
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
    expect(page.locator("#t-po-plan [data-match]")).to_have_count(4)
    expect(page.locator("#t-po-plan")).to_contain_text("Place 3")
    expect(page.locator("#t-po-seeds")).to_be_hidden()                # the bracket names them
    expect(page.locator("#t-po-estimate")).to_have_text(re.compile(r"^4 matches"))
    page.click("#t-po-go")
    expect(page.locator("#t-who")).to_be_hidden()
    expect(page.locator("#t-pool-bar")).to_be_hidden()
    expect(page.locator("#t-bracket")).to_contain_text("Place 3")
    keys = page.locator("#t-bracket [data-start]")
    expect(keys).to_have_count(2)
    second = keys.nth(1).get_attribute("data-start")
    keys.nth(1).click()
    expect(page.locator("#tournaments-root")).to_be_hidden()
    assert _state(board, tid)["live_match"]["slot_id"] == second


SEVEN = [*FOUR, "pooleve", "poolmax", "poolsam"]


def test_everybody_can_play_on_and_the_best_rest_first(board, page):
    """What the card draws is what is played."""
    tid = _make(board, names=SEVEN)
    _win(board, tid, "poolann", "poolbob")
    _open(page, board)
    page.click("#t-pool-playoffs")
    expect(page.locator("#t-po-opts [data-opt='size'] button")).to_have_text(
        ["Crown the leader", "Final", "Top 4", "Top 6", "All 7"])
    _choose(page, "size", "All 7")
    expect(page.locator("#t-po-size-note")).to_have_text("The first of the table goes straight to the semi-finals.")
    drawn = page.locator("#t-po-plan .tp-card")
    expect(drawn).to_have_count(7)
    expect(drawn.first).to_contain_text("bye")
    expect(page.locator("#t-po-estimate")).to_have_text(re.compile(r"^6 matches"))
    before = drawn.all_inner_texts()
    assert _state(board, tid)["engine"]["phase"] == "pool"
    page.click("#t-po-go")
    expect(page.locator("#t-bracket .tp-card")).to_have_count(7)
    seen = page.locator("#t-bracket .tp-card").all_inner_texts()
    assert [t.replace("\nStart", "") for t in seen] == before


def _level(board):
    """Three won one match each and never met; with a handicap no average splits them."""
    names = ["poolann", "poolbob", "poolcat", "pooldan", "pooleve", "poolmax"]
    tid = _make(board, names=names, handicap=True)
    for a, b in zip(names[:3], names[3:]):
        _win(board, tid, a, b)
    return tid


# in one read: the step is drawn again when the bracket comes back from the board
_NAME_BOXES = """() => [...document.querySelectorAll('#t-po-tie-names button')].map(e => {
  const r = e.getBoundingClientRect(); return [r.x, r.width, r.height] })"""


def test_level_at_the_cut_says_who_and_a_tap_changes_who_plays_on(board, page):
    tid = _level(board)
    _open(page, board)
    page.click("#t-pool-playoffs")
    _choose(page, "size", "Final")
    tie, names = page.locator("#t-po-tie"), page.locator("#t-po-tie-names button")
    expect(tie).to_contain_text("poolann, poolbob and poolcat are level for 1st and 2nd.")
    expect(tie).to_contain_text("2 of them play on: tap a name to put it on top")
    expect(names).to_have_text(["poolann1st", "poolbob2nd", "poolcat"])
    on = page.locator("#t-po-tie-names [aria-pressed='true']")
    expect(on).to_have_text(["poolann1st", "poolbob2nd"])
    where = page.evaluate(_NAME_BOXES)
    names.nth(2).click()
    expect(on).to_have_text(["poolann2nd", "poolcat1st"])
    names.nth(0).click()                                            # plays on already: they change places
    expect(on).to_have_text(["poolann1st", "poolcat2nd"])
    assert page.evaluate(_NAME_BOXES) == where                      # a tap never moves the names
    for n in ("poolcat", "poolann"):
        expect(page.locator("#t-po-plan .tp-card")).to_contain_text(n)
    expect(page.locator("#t-po-plan")).not_to_contain_text("poolbob")
    page.click("#t-po-go")
    expect(page.locator("#t-bracket .tp-card")).to_contain_text("poolcat")
    s = _state(board, tid)
    assert {s["entrants"][s["next_match"][k]]["name"] for k in "ab"} == {"poolann", "poolcat"}


def test_level_for_the_win_the_leader_can_be_named(board, page):
    tid = _level(board)
    _open(page, board)
    page.click("#t-pool-playoffs")
    _choose(page, "size", "Crown the leader")
    expect(page.locator("#t-po-tie")).to_contain_text("are level for 1st. Tap who wins")
    page.locator("#t-po-tie-names button", has_text="poolbob").click()
    expect(page.locator("#t-po-go")).to_have_text("Crown poolbob")
    page.click("#t-po-go")
    expect(page.locator("#t-standings")).to_contain_text("tournament winner")
    s = _state(board, tid)
    assert s["completed"] and s["entrants"][s["standings"][0]["entrant"]]["name"] == "poolbob"


def test_the_match_between_two_who_are_level_settles_it_and_comes_back_here(board, page):
    tid = _make(board, handicap=True)
    _win(board, tid, "poolann", "pooldan")
    _win(board, tid, "poolbob", "poolcat")
    _open(page, board)
    page.click("#t-pool-playoffs")
    _choose(page, "size", "Crown the leader")
    expect(page.locator("#t-po-tie")).to_contain_text("poolann and poolbob are level for 1st and haven't played each other.")
    key = page.locator("#t-po-tie-play")
    expect(key).to_have_text("Play poolann vs poolbob")
    key.click()
    expect(page.locator("#tournaments-root")).to_be_hidden()
    for y in (103.0, 103.0, 0.0):
        assert board.post("/review/add", json={"contact_mm": {"x": 0.0, "y": y}}).status_code == 200
    assert board.post("/visit/new", json={}).status_code == 200
    expect(page.locator("#t-playoffs-block")).to_be_visible(timeout=10_000)
    expect(page.locator("#t-po-opts [data-opt='size'] [aria-checked='true']")).to_have_text("Crown the leader")
    expect(page.locator("#t-po-tie")).to_be_hidden()
    first = _state(board, tid)["standings"][0]
    name = _state(board, tid)["entrants"][first["entrant"]]["name"]
    assert (first["wins"], first["losses"]) == (2, 0)
    expect(page.locator("#t-po-go")).to_have_text("Crown " + name)


def test_an_older_board_gets_its_own_sizes_and_the_list_of_names(board, page):
    """The page on the web can be newer than the board."""
    tid = _make(board, names=SEVEN)
    _win(board, tid, "poolann", "poolbob")

    def older(route):
        r = route.fetch()
        body = r.json()
        for k in ("need", "level"):
            del body["engine"][k]
        route.fulfill(response=r, json=body)
    page.route("**/tournament/" + tid, older)
    page.route("**/playoffs/preview", lambda r: r.fulfill(
        status=404, content_type="application/json", body='{"detail":"Not Found"}'))
    _open(page, board)
    page.click("#t-pool-playoffs")
    expect(page.locator("#t-po-opts [data-opt='size'] button")).to_have_text(["Crown the leader", "Final", "Top 4"])
    expect(page.locator("#t-po-seeds li")).to_have_count(4)
    expect(page.locator("#t-po-no")).to_be_hidden()
    page.click("#t-po-go")
    expect(page.locator("#t-bracket .tp-card")).to_have_count(3)


@pytest.mark.parametrize("size", [(800, 1280), (1280, 800), (412, 915), (360, 740)])
def test_the_playoffs_card_fits(board, page, size):
    long = ["poolalexandra the great", "poolmaximilian junior", "poolroberta", "pooldan", "pooleve", "poolzoe"]
    tid = _make(board, names=long, handicap=True)
    for a, b in zip(long[:3], long[3:]):
        _win(board, tid, a, b)
    _open(page, board, size=size)
    page.click("#t-pool-playoffs")
    for pick in ("Final", "Top 6"):
        _choose(page, "size", pick)
        expect(page.locator("#t-po-plan .tp-card")).to_have_count({"Final": 1, "Top 6": 7}[pick])
        cut = page.evaluate("""() => [...document.querySelectorAll('#tournaments-root *')].filter(e =>
            e.offsetParent && e.getBoundingClientRect().right > innerWidth + 1).map(e => e.id || e.textContent)""")
        small = page.evaluate("""() => [...document.querySelectorAll('#tournaments-root button')].filter(e =>
            e.offsetParent && e.getBoundingClientRect().height < 43.5).map(e => e.id || e.textContent)""")
        assert (cut, small) == ([], [])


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


def test_the_last_one_here_is_crowned_when_everybody_else_has_left(board, page):
    tid = _make(board, names=FOUR[:3])
    _win(board, tid, "poolann", "poolbob")
    ids = {e["name"]: k for k, e in _state(board, tid)["entrants"].items()}
    for name in ("poolbob", "poolcat"):
        assert board.post("/tournament/%s/retire" % tid, json={"entrant_id": ids[name]}).status_code == 200
    _open(page, board)
    expect(page.locator("#t-bracket")).to_contain_text("poolann is the only one still here.")
    key = page.locator("#t-pool-playoffs")
    expect(key).to_have_text("Crown the leader…")
    key.click()
    expect(page.locator("#t-po-opts [data-opt='size'] [role='radio']")).to_have_text(["Crown the leader"])
    page.click("#t-po-go")
    expect(page.locator("#t-standings")).to_contain_text("tournament winner")
    s = _state(board, tid)
    assert s["completed"] and s["entrants"][s["standings"][0]["entrant"]]["name"] == "poolann"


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


def _name(page, name):
    return page.locator("#t-standings [data-name]", has_text=name)


@pytest.mark.parametrize("size", [(360, 740), (686, 1097), (1280, 800)], ids=lambda s: "%dx%d" % s)
def test_a_tap_on_the_name_says_away_and_one_tap_brings_them_back(board, page, size):
    tid = _make(board)
    _win(board, tid, "poolann", "poolbob")
    _open(page, board, size=size)
    _name(page, "poolcat").click()
    keys = page.locator("#t-standings [data-keys] button")
    expect(keys).to_have_text(["Away for a bit", "Leaves for good…"])
    for key in keys.all():
        box = key.bounding_box()
        assert box["height"] >= 44 and box["x"] >= 0 and box["x"] + box["width"] <= size[0], box
    keys.first.click()
    expect(page.locator("#t-msg")).to_have_text("poolcat is away. The next matches pass them by.")
    expect(page.locator("#t-standings [data-row]", has_text="poolcat")).to_contain_text("away")
    expect(keys).to_have_count(0)
    expect(page.locator("#t-next-label")).not_to_contain_text("poolcat")
    expect(page.locator("#t-bracket")).not_to_contain_text("poolcat")
    chip = page.locator("#t-who-chips button").last
    expect(chip).to_have_text("poolcat · away")
    chip.click()
    expect(page.locator("#t-msg")).to_have_text("poolcat is back in")
    expect(_who(page, "poolcat")).to_have_attribute("aria-pressed", "false")
    assert _state(board, tid)["engine"]["away"] == []


def test_with_too_few_here_the_page_says_who_is_away_and_keeps_the_way_back(board, page):
    tid = _make(board, FOUR[:3])
    _win(board, tid, "poolann", "poolbob")
    ids = {e["name"]: k for k, e in _state(board, tid)["entrants"].items()}
    for name in ("poolbob", "poolcat"):
        assert board.post("/tournament/%s/away" % tid, json={"entrant_id": ids[name], "away": True}).status_code == 200
    _open(page, board)
    expect(page.locator("#t-next-up")).to_be_hidden()
    expect(page.locator("#t-bracket")).to_have_text("poolann is the only one still here. poolbob and poolcat are away.")
    expect(page.locator("#t-pool-playoffs")).not_to_have_class(re.compile("bg-accent"))     # not the thing to do yet
    _name(page, "poolbob").click()
    page.locator("#t-standings [data-keys] button", has_text="Back in").click()
    expect(page.locator("#t-bracket")).to_have_text("Everybody here has played everybody else here. poolcat is away.")


def test_a_name_opens_leaving_for_good_too_but_not_in_the_middle_of_the_match(board, page):
    tid = _make(board)
    slot = _state(board, tid)["next_match"]["slot_id"]
    assert board.post("/tournament/%s/match/start" % tid, json={"slot_id": slot}).status_code == 200
    assert board.post("/game/abandon", json={"reason": "new_game"}).status_code == 200      # paused, still theirs
    _open(page, board)
    _name(page, "poolann").click()
    keys = page.locator("#t-standings [data-keys] button")
    expect(keys).to_have_text(["Away for a bit"])                   # plays right now
    _name(page, "pooldan").click()
    expect(keys).to_have_text(["Away for a bit", "Leaves for good…"])
    page.on("dialog", lambda d: d.accept())
    keys.last.click()
    expect(page.locator("#t-msg")).to_have_text("pooldan has left")
    expect(page.locator("#t-standings [data-row]")).to_have_count(3)     # without a match there is nothing to keep


# ── after a match ────────────────────────────────────────────────────────────────────────
def _finish_on_the_page(board, page, tid, size, reload=False):
    _open(page, board, size=size)
    page.click("#t-start-match")
    expect(page.locator("#tournaments-root")).to_be_hidden()
    if reload:
        page.reload()
        expect(page.locator("#t-match-strip")).to_be_visible()
    _check_out(board)
    assert board.post("/visit/new", json={}).status_code == 200              # the darts are pulled
    expect(page.locator("#results")).to_be_visible()


@pytest.mark.parametrize("size", [(360, 740), (800, 1280)], ids=lambda s: "%dx%d" % s)
def test_the_result_of_a_match_can_be_read_and_leads_back_to_the_tournament(board, page, size):
    tid = _make(board)
    _finish_on_the_page(board, page, tid, size)
    page.wait_for_timeout(1500)                                     # time to reach for the key
    page.click("#results")
    expect(page.locator("#summary-pane")).to_be_visible()
    page.wait_for_timeout(5000)                                     # nothing happens behind it
    expect(page.locator("#tournaments-root")).to_be_hidden()
    back = page.locator("#summary-play-pick")
    expect(back).to_have_text("Back to the tournament")
    box = back.bounding_box()
    assert box["height"] >= 44 and box["x"] >= 0 and box["x"] + box["width"] <= size[0], box
    back.click()
    expect(page.locator("#summary-pane")).to_be_hidden()
    expect(page.locator("#t-detail-meta")).to_contain_text("1 played")


@pytest.mark.parametrize("reload", [False, True], ids=["same page", "opened again"])
def test_without_a_tap_the_tournament_comes_back_by_itself(board, page, reload):
    tid = _make(board)
    _finish_on_the_page(board, page, tid, (800, 1280), reload)
    expect(page.locator("#t-detail-meta")).to_contain_text("1 played", timeout=9000)


def test_a_result_that_is_closed_gives_way_to_the_tournament(board, page):
    tid = _make(board)
    _finish_on_the_page(board, page, tid, (800, 1280))
    page.click("#results")
    page.click("#summary-close")
    expect(page.locator("#t-detail-meta")).to_contain_text("1 played", timeout=8000)


# ── words where they are needed ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("size", [(360, 740), (1280, 800)], ids=lambda s: "%dx%d" % s)
def test_a_tournament_without_a_name_says_so_in_view_and_the_rules_are_one_tap_away(ui, size):
    ui.set_viewport_size({"width": size[0], "height": size[1]})
    ui.click("#view-tournaments")
    ui.click("#t-new-btn")
    ui.click("#t-rules")
    expect(ui.locator("#help-body")).to_contain_text("Groups and finals")
    ui.click("#help-close")
    ui.locator("#t-create-go").scroll_into_view_if_needed()
    ui.click("#t-create-go")
    say = ui.locator("#t-msg")
    expect(say).to_have_text("Give the tournament a name first.")
    expect(say).to_be_in_viewport()
    expect(ui.locator("#t-create-name")).to_be_focused()
    assert ui.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_the_table_says_what_a_tap_on_a_name_is_for_and_leaving_reads_the_same_everywhere(board, page):
    tid = _make(board)
    _open(page, board)
    expect(page.locator("#t-standings")).to_contain_text("tap a name if somebody steps away or leaves")
    page.click("#t-detail-menu")
    expect(page.locator("#t-menu-retire")).to_have_text("Player leaves for good…")
    page.click("#t-menu-retire")
    asked = []
    page.once("dialog", lambda d: (asked.append(d.message), d.accept()))
    page.locator("#t-retire-list button", has_text="poolcat").click()
    expect(page.locator("#t-msg")).to_have_text("poolcat has left")
    assert asked == ["poolcat leaves for good? Their results stay, and they get no more matches."]
    assert next(e for e in _state(board, tid)["entrants"].values() if e["name"] == "poolcat")["retired"]


# ── from one match to the next ───────────────────────────────────────────────────────────
def test_the_next_match_starts_without_the_last_ones_result(board, page):
    tid = _make(board)
    _finish_on_the_page(board, page, tid, (390, 844))
    expect(page.locator("#t-last-match")).to_have_text(re.compile(r"^Last match: pool\w+ beat pool\w+ 1–0$"), timeout=9000)
    page.click("#t-start-match")
    expect(page.locator("#tournaments-root")).to_be_hidden()
    expect(page.locator("#match-board .pcard")).to_have_count(2)
    expect(page.locator("#msg")).not_to_contain_text("wins")
    expect(page.locator("#t-match-strip-text")).to_contain_text("best of 1")
    expect(page.locator("#t-match-strip-text")).not_to_contain_text("legs")
    assert _state(board, tid)["last_match"] is None


def test_a_deleted_tournament_has_no_winner(board, page):
    tid = _make(board)
    _win(board, tid, "poolann", "poolbob")
    assert board.post("/tournament/%s/cancel" % tid, json={}).status_code == 200
    _open(page, board)
    expect(page.locator("#t-detail-meta")).to_contain_text("deleted")
    expect(page.locator("#t-standings")).to_contain_text("poolann")
    expect(page.locator("#t-standings")).not_to_contain_text("tournament winner")


def test_a_void_on_a_second_screen_leaves_the_result_alone(board, page):
    tid = _make(board)
    _open(page, board)
    assert board.post("/tournament/%s/match/start" % tid, json={}).status_code == 200
    page.click("#t-detail-back")
    page.locator("#t-list button", has_text="party").click()
    expect(page.locator("#t-in-flight-label")).to_be_visible()
    page.click("#t-detail-menu")
    _check_out(board)                                               # won meanwhile, at the board
    page.once("dialog", lambda d: d.accept())
    page.click("#t-menu-void")
    expect(page.locator("#t-msg")).to_contain_text("not running any more")
    assert len(_state(board, tid)["engine"]["results"]) == 1


@pytest.mark.parametrize("size", [(390, 844), (800, 1280), (1280, 800)], ids=lambda s: "%dx%d" % s)
def test_the_form_has_its_key_in_view_and_nothing_that_wipes_it(ui, size):
    ui.set_viewport_size({"width": size[0], "height": size[1]})
    ui.click("#view-tournaments")
    ui.click("#t-new-btn")
    expect(ui.locator("#t-new-btn")).to_be_hidden()
    for key in ("#t-create-cancel", "#t-create-go"):
        box = ui.locator(key).bounding_box()
        assert box["y"] >= 0 and box["y"] + box["height"] <= size[1], (key, box)
    ui.click("#t-create-cancel")
    expect(ui.locator("#t-new-btn")).to_be_visible()


def test_names_go_in_one_after_the_other(board, page):
    tid = _make(board, [])
    _open(page, board)
    for i, name in enumerate(("poolann", "poolbob", "poolcat"), 1):
        page.fill("#t-entrant-name", name)
        page.press("#t-entrant-name", "Enter")
        expect(page.locator("#t-entrant-name")).to_have_value("")
        assert len(_state(board, tid)["entrants"]) == i


def test_a_page_opened_again_on_a_result_comes_back_to_the_tournaments(board, page):
    tid = _make(board)
    _finish_on_the_page(board, page, tid, (800, 1280))
    page.reload()
    expect(page.locator("#t-list")).to_contain_text("party", timeout=9000)


@pytest.mark.parametrize("paused", [False, True], ids=["start", "resume"])
def test_a_match_asks_before_it_ends_a_free_game(board, page, paused):
    tid = _make(board)
    key = "#t-resume-match" if paused else "#t-start-match"
    if paused:
        assert board.post("/tournament/%s/match/start" % tid, json={}).status_code == 200
        assert board.post("/game/abandon", json={"reason": "new_game"}).status_code == 200
    _open(page, board)
    expect(page.locator(key)).to_be_visible()
    assert board.post("/game/new", json={"mode": "party501", "config": {      # from a second screen
        "players": ["poolcat", "pooldan"], "start": 301}}).status_code == 200
    _throw(board, "T20")
    page.click(key)
    expect(page.locator("#abandon-pane")).to_be_visible()
    expect(page.locator("#abandon-detail")).to_contain_text("poolcat vs pooldan")
    page.click("#abandon-no")
    expect(page.locator(key)).to_be_visible()
    assert board.get("/status").json()["state"]["game"] == "party501"
    page.click(key)
    page.click("#abandon-yes")
    expect(page.locator("#tournaments-root")).to_be_hidden()
    assert board.get("/status").json()["tournament"]["tid"] == tid


def test_the_played_matches_are_folded_in_under_the_table(board, page):
    tid = _make(board)
    _open(page, board)
    fold = page.locator("#t-played")
    expect(fold).to_be_hidden()                              # nothing played yet
    _win(board, tid, "poolann", "poolbob")
    _win(board, tid, "poolcat", "pooldan")
    _open(page, board)
    head, rows = fold.locator("summary"), fold.locator("li")
    expect(head).to_have_text("Played matches · 2")
    expect(rows.first).to_be_hidden()
    assert head.bounding_box()["height"] >= 44
    table = page.locator("#t-standings").bounding_box()
    assert fold.bounding_box()["y"] >= table["y"] + table["height"] - 1, "it stands under the table"
    head.click()
    expect(rows).to_have_text([re.compile("^pool(cat beat pooldan|dan beat poolcat) 1–0$"),
                               re.compile("^pool(ann beat poolbob|bob beat poolann) 1–0$")])
