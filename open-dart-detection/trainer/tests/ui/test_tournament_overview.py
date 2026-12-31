"""Who plays whom before a tournament starts, and the same picture while it is played.

Standing rule: DOM ids, HTTP endpoints and user-visible text only — never app globals.
"""
import json
import re

import httpx
import pytest
from playwright.sync_api import expect

from trainer.server import create_app
from trainer.tests.conftest import StubMonitor, _blank_frames, _serve
from trainer.tests.ui.test_tournament_pool import _choose, _open, _state, _win

NAMES = ["Ann", "Bob", "Cat", "Dan", "Eve", "Alex", "Sam", "Max", "Zoe", "Frieda", "Roberta"]
SIZES = [(800, 1280), (1280, 800), (412, 915)]


@pytest.fixture
def board(tmp_path):
    gen = _serve(create_app(str(tmp_path), capture_fn=_blank_frames, ts_fn=lambda: "1",
                            monitor=StubMonitor(), batch_review=True, telemetry_start=False))
    url = next(gen)
    with httpx.Client(base_url=url, timeout=20) as c:
        for n in NAMES:
            assert c.post("/roster", json={"player": n}).status_code == 200
        yield c
    for _ in gen:
        pass


def _party(page, c, n, fmt=None, size=(800, 1280)):
    """Play's Party Tournament with the first `n` players."""
    page.set_default_timeout(8000)
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.add_init_script("localStorage.setItem('dt_play_lineup', %s)" % json.dumps(json.dumps(NAMES[:n])))
    page.goto(str(c.base_url), wait_until="domcontentloaded")
    page.wait_for_selector("#view-play", state="visible", timeout=10_000)
    if page.locator("#user-pane").is_visible():
        page.click("#user-close")
    page.click("#view-play")
    expect(page.locator("#play-lineup .play-check[aria-pressed='true']")).to_have_count(n)
    page.locator(".play-shelf-tile[data-mode='party_tournament']").click()
    if fmt:
        _choose(page, "format", fmt)


def _overview(page, c, n, fmt=None, size=(800, 1280)):
    _party(page, c, n, fmt, size)
    page.click("#t-create-go")
    expect(page.locator("#t-plan-line")).to_contain_text("%d players" % n)


def _keys(page):
    return page.locator("#t-plan-body [data-swap]").all_inner_texts()


def _pairs(page, box):
    """The pairs of names on screen; seats nobody is in yet are left out."""
    rows = [re.findall("|".join(NAMES), t) for t in page.locator(box + " [data-match]").all_inner_texts()]
    return {frozenset(r) for r in rows if len(r) == 2}


# ── before the start ─────────────────────────────────────────────────────────────────────
def test_the_overview_comes_first_and_nothing_exists_before_start(board, page):
    _overview(page, board, 8, "Groups and finals")
    expect(page.locator("#t-plan-line")).to_have_text(
        re.compile(r"^8\splayers · 20\smatches · 5\sgames\seach · about\s"))
    body = page.locator("#t-plan-body")
    for text in ("Group A", "Group B", "Places 1–4", "Places 5–8", "Semi-finals", "1st A", "2nd B",
                 "Match 20 · Final", "Winner of 15", "Match 19 · Place 3", "Loser of 16", "Match 17 · Place 7"):
        expect(body).to_contain_text(text)
    assert sorted(_keys(page)) == sorted(NAMES[:8])
    pairs = _pairs(page, "#t-plan-body")
    assert len(pairs) == 12                                     # two groups of four
    assert board.get("/tournaments").json() == []
    page.click("#t-plan-go")
    expect(page.locator("#t-bracket-block")).to_be_visible()
    assert len(board.get("/tournaments").json()) == 1
    assert _pairs(page, "#t-bracket") == pairs                  # what was shown is what is played
    expect(page.locator("#t-next-sub")).to_contain_text("Match 1 of 20 · Group A")


def test_two_tapped_names_change_places_and_shuffle_draws_again(board, page):
    _overview(page, board, 8, "Single elimination")
    first = _keys(page)
    names = page.locator("#t-plan-body [data-swap]")
    names.nth(0).click()
    expect(names.nth(0)).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#t-plan-hint")).to_have_text("Now tap who changes places with %s." % first[0])
    names.nth(0).click()                                        # the same name again: never mind
    expect(page.locator("#t-plan-hint")).to_have_text("Tap two names to swap them.")
    names.nth(0).click()
    names.nth(3).click()
    assert _keys(page) == [first[3], *first[1:3], first[0], *first[4:]]
    for _ in range(5):                                          # one shuffle in 40320 changes nothing
        before = _keys(page)
        page.click("#t-plan-shuffle")
        if _keys(page) != before:
            break
    drawn = _keys(page)
    assert drawn != before and sorted(drawn) == sorted(first)
    pairs = _pairs(page, "#t-plan-body")
    page.click("#t-plan-go")
    expect(page.locator("#t-bracket-block")).to_be_visible()
    assert _pairs(page, "#t-bracket") == pairs


def test_back_keeps_the_form_and_the_draw(board, page):
    _overview(page, board, 8, "Groups and finals")
    names = page.locator("#t-plan-body [data-swap]")
    names.nth(0).click()
    names.nth(5).click()
    drawn = _keys(page)
    page.click("#t-plan-back")
    expect(page.locator("#t-screen-create")).to_be_visible()
    page.click("#t-create-semis")
    page.click("#t-create-go")
    expect(page.locator("#t-plan-line")).to_contain_text("16 matches · 4 games each")
    assert _keys(page) == drawn
    page.go_back()
    expect(page.locator("#t-screen-create")).to_be_visible()
    page.click("#t-create-cancel")
    expect(page.locator("#play-lineup")).to_be_visible()
    assert board.get("/tournaments").json() == []


@pytest.mark.parametrize("fmt,says", [
    ("Open pool", ["First matches", "9 matches · 3 games each"]),
    ("Round robin", ["Everybody plays everybody", "Round 5", "15 matches · 5 games each"]),
    ("Single elimination", ["Knockout", "Quarter-finals", "bye", "Winner of 3", "5 matches · 1–3 games each"]),
    ("Double elimination", ["Winners", "Losers", "Loser of 1", "Final", "10 matches · 2–6 games each"]),
    ("Groups and finals", ["Group A", "Places 1–4", "Place 5", "11 matches · 3–4 games each"]),
])
def test_every_format_has_its_overview(board, page, fmt, says):
    _overview(page, board, 6, fmt)
    for text in says:
        expect(page.locator("#t-screen-plan")).to_contain_text(text)
    assert set(_keys(page)) == set(NAMES[:6]) and len(_keys(page)) == 6
    expect(page.locator("#t-screen-plan button.bg-accent:visible")).to_have_text(["Start tournament"])


def test_players_entered_one_by_one_get_the_overview_too(board, page):
    tid = board.post("/tournament/new", json={"name": "club night", "format": "groups_finals",
                                              "legs_to_win": 1, "ranked": False}).json()["tournament_id"]
    for n in NAMES[:5]:
        assert board.post("/tournament/%s/entrant" % tid, json={"name": n}).status_code == 200
    page.set_viewport_size({"width": 800, "height": 1280})
    page.goto(str(board.base_url), wait_until="domcontentloaded")
    page.wait_for_selector("#view-tournaments", state="visible", timeout=10_000)
    if page.locator("#user-pane").is_visible():
        page.click("#user-close")
    page.click("#view-tournaments")
    page.locator("#t-list button", has_text="club night").first.click()
    expect(page.locator("#t-goto-why")).to_have_text("For 6 to 10 players. 5 are in.")
    expect(page.locator("#t-goto-plan")).to_be_disabled()
    page.locator("#t-roster button", has_text=NAMES[5]).click()
    page.click("#t-goto-plan")
    expect(page.locator("#t-plan-line")).to_contain_text("6 players · 11 matches")
    names = page.locator("#t-plan-body [data-swap]")
    names.nth(0).click()
    names.nth(4).click()
    pairs = _pairs(page, "#t-plan-body")
    page.click("#t-plan-go")
    expect(page.locator("#t-bracket-block")).to_be_visible()
    assert _pairs(page, "#t-bracket") == pairs
    assert _state(board, tid)["order"] is not None


def test_a_board_without_the_plan_still_starts(board, page):
    page.route("**/tournament/preview", lambda r: r.fulfill(
        status=404, content_type="application/json", body='{"detail":"Not Found"}'))
    _party(page, board, 4, "Single elimination")
    page.click("#t-create-go")
    expect(page.locator("#t-plan-say")).to_contain_text("You can start without it.")
    expect(page.locator("#t-plan-shuffle")).to_be_hidden()
    page.click("#t-plan-go")
    expect(page.locator("#t-bracket-block")).to_be_visible()


# ── the mode ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("n,there", [(5, False), (6, True), (10, True), (11, False)])
def test_groups_and_finals_is_offered_where_it_fits(board, page, n, there):
    _party(page, board, n)
    expect(page.locator("#t-create-opts [data-opt='format']").get_by_role(
        "radio", name="Groups and finals", exact=True)).to_have_count(1 if there else 0)


def test_groups_and_finals_suggests_301_until_somebody_picks(board, page):
    _party(page, board, 7)
    start = page.locator("#t-create-opts [data-opt='start'] [aria-checked='true']")
    expect(start).to_have_text("501")
    _choose(page, "format", "Groups and finals")
    expect(start).to_have_text("301")
    _choose(page, "format", "Round robin")
    expect(start).to_have_text("501")
    _choose(page, "start", "170")
    _choose(page, "format", "Groups and finals")
    expect(start).to_have_text("170")


# ── while it is played ───────────────────────────────────────────────────────────────────
def _made(c, fmt, n, **kw):
    r = c.post("/tournament/new", json={
        "name": "night", "format": fmt, "legs_to_win": 1, "ranked": False, "start": 170, "starter_mode": "off",
        "draw": True, "entrants": [{"name": x} for x in NAMES[:n]], **kw})
    assert r.status_code == 200, r.text
    return r.json()["tournament_id"]


def test_results_fill_the_groups_and_their_tables(board, page):
    tid = _made(board, "groups_finals", 8)
    _win(board, tid, "Ann", "Dan")
    _open(page, board, "night")
    group = page.locator("#t-bracket section", has_text="Group A")
    expect(group).to_contain_text("Ann1–0+1")
    expect(group).to_contain_text("Dan0–1−1")
    expect(page.locator("#t-bracket [data-match='g0-m0']")).to_contain_text("Ann – Dan1–0")
    expect(page.locator("#t-standings")).to_be_empty()           # the groups say who stands where
    expect(page.locator("#t-next-sub")).to_contain_text("Match 2 of 20")


def test_a_match_on_another_screen_is_said_on_its_card_only(board, page):
    """The strip that names the match over the board would lie over this page's title."""
    tid = _made(board, "single_elim", 4)
    _open(page, board, "night")
    assert board.post("/tournament/%s/match/start" % tid, json={}).status_code == 200
    expect(page.locator("#t-match-strip")).not_to_have_class(re.compile(r"\bhidden\b"))    # it is due
    expect(page.locator("#t-match-strip")).to_be_hidden()


# ── the finals, once the groups are done ─────────────────────────────────────────────────
def _groups_done(c, n=8, **kw):
    tid = _made(c, "groups_finals", n, **kw)
    while (m := (s := _state(c, tid))["next_match"]):
        _win(c, tid, *(s["entrants"][m[k]]["name"] for k in "ab"))
    return tid


def _card(page, option, label):
    page.locator("#t-fi-opts [data-opt='%s']" % option).get_by_role("radio", name=label, exact=True).click()


def _rank(c, tid, group, place):
    s = _state(c, tid)
    return s["entrants"][s["engine"]["tables"][group][place]["entrant"]]["name"]


def test_the_finals_stay_as_planned_with_one_tap(board, page):
    tid = _groups_done(board, final_legs_to_win=2)
    _open(page, board, "night")
    card = page.locator("#t-finals")
    expect(card).to_contain_text("The groups are done.")
    expect(page.locator("#t-next-up")).to_be_hidden()
    expect(page.locator("#t-fi-semis")).to_be_checked()
    for option, label in (("best_of", "1"), ("final_of", "3")):
        expect(card.locator("[data-opt='%s'] [aria-checked='true']" % option)).to_have_text(label)
    expect(page.locator("#t-fi-estimate")).to_have_text(re.compile(r"^8\s+matches\s+·\s+about\s"))
    semi = {_rank(board, tid, 0, 0), _rank(board, tid, 1, 1)}
    expect(page.locator("#t-fi-plan [data-match='p1-s0'] .tp-name")).to_have_count(2)
    assert set(page.locator("#t-fi-plan [data-match='p1-s0'] .tp-name").all_inner_texts()) == semi
    # the groups stand below, once, and the finals are not drawn twice
    expect(page.locator("#t-bracket")).to_contain_text("Group A")
    expect(page.locator("#t-bracket [data-match='p1-s0']")).to_have_count(0)
    page.click("#t-fi-go")
    expect(card).to_be_hidden()
    expect(page.locator("#t-next-sub")).to_contain_text("Match 13 of 20")
    expect(page.locator("#t-bracket [data-match='p1-s0']")).to_have_count(1)
    assert _state(board, tid)["next_match"]["slot_id"].startswith("p")


def test_the_card_shows_what_a_change_leads_to(board, page):
    tid = _groups_done(board)
    _open(page, board, "night")
    expect(page.locator("#t-fi-estimate")).to_contain_text("8")
    page.click("#t-fi-semis")
    expect(page.locator("#t-fi-semis-note")).to_contain_text("Only the two group winners can still win.")
    expect(page.locator("#t-fi-estimate")).to_have_text(re.compile(r"^4\s+matches"))
    assert _pairs(page, "#t-fi-plan") == {frozenset((_rank(board, tid, 0, i), _rank(board, tid, 1, i))) for i in range(4)}
    before = page.locator("#t-fi-estimate").inner_text()
    _card(page, "best_of", "3")
    _card(page, "final_of", "5")
    expect(page.locator("#t-fi-plan [data-match='p1-m']")).to_contain_text("best of 5")
    expect(page.locator("#t-fi-plan [data-match='p3-m']")).to_contain_text("best of 3")
    assert page.locator("#t-fi-estimate").inner_text() != before
    assert _state(board, tid)["engine"]["finals"]["open"] is False      # nothing is said yet
    page.click("#t-fi-go")
    expect(page.locator("#t-next-sub")).to_contain_text("best of 3")
    expect(page.locator("#t-detail-meta")).to_contain_text("best of 1, then best of 3 · final best of 5")
    s = _state(board, tid)
    assert s["plan"]["matches"] == 16 and s["next_match"]["legs_to_win"] == 2


def test_the_finals_can_be_changed_until_the_first_was_played(board, page):
    tid = _groups_done(board)
    _open(page, board, "night")
    page.click("#t-fi-go")
    expect(page.locator("#t-next-up")).to_be_visible()

    def menu():
        page.click("#t-detail-menu")
        return page.locator("#t-menu-finals")

    menu().click()
    expect(page.locator("#t-finals")).to_contain_text("you can still change them")
    page.click("#t-fi-semis")
    page.click("#t-fi-cancel")                                   # nothing changed
    expect(page.locator("#t-next-up")).to_be_visible()
    menu().click()
    expect(page.locator("#t-fi-semis")).to_be_checked()
    page.click("#t-fi-semis")
    page.click("#t-detail-back")                                 # one step, not out of the tournament
    expect(page.locator("#t-next-up")).to_be_visible()
    menu().click()
    page.click("#t-fi-semis")
    page.click("#t-fi-go")
    expect(page.locator("#t-next-sub")).to_contain_text("of 16")
    m = _state(board, tid)
    _win(board, tid, *(m["entrants"][m["next_match"][k]]["name"] for k in "ab"))
    _open(page, board, "night")
    page.click("#t-detail-menu")
    expect(page.locator("#t-menu-retire")).to_be_visible()
    expect(page.locator("#t-menu-finals")).to_be_hidden()


def test_another_screen_was_first(board, page):
    tid = _groups_done(board)
    _open(page, board, "night")
    expect(page.locator("#t-finals")).to_be_visible()
    page.route("**/poll*", lambda route: route.abort())          # this screen has not heard of it yet
    assert board.post("/tournament/%s/finals" % tid, json={"semis": True, "legs_to_win": 1}).status_code == 200
    m = _state(board, tid)
    _win(board, tid, *(m["entrants"][m["next_match"][k]]["name"] for k in "ab"))
    page.click("#t-fi-go")
    expect(page.locator("#t-msg")).to_contain_text("already been played")
    expect(page.locator("#t-finals")).to_be_hidden()
    expect(page.locator("#t-next-up")).to_be_visible()


def test_whoever_left_is_a_walkover_on_the_card(board, page):
    tid = _groups_done(board)
    s = _state(board, tid)
    gone = s["engine"]["tables"][0][0]["entrant"]
    assert board.post("/tournament/%s/retire" % tid, json={"entrant_id": gone}).status_code == 200
    _open(page, board, "night")
    expect(page.locator("#t-fi-estimate")).to_have_text(re.compile(r"^6\s+matches"))
    expect(page.locator("#t-fi-plan [data-match='p1-s0']")).to_contain_text("walkover")


@pytest.mark.parametrize("size", SIZES)
def test_the_finals_card_fits(board, page, size):
    _groups_done(board)
    _open(page, board, "night", size)
    expect(page.locator("#t-fi-plan [data-match='p1-m']")).to_be_visible()
    cut = page.evaluate("""() => [...document.querySelectorAll('#tournaments-root *')].filter(e =>
        e.offsetParent && e.getBoundingClientRect().right > innerWidth + 1).map(e => e.id || e.textContent)""")
    small = page.evaluate("""() => [...document.querySelectorAll('#tournaments-root button')].filter(e =>
        e.offsetParent && e.getBoundingClientRect().height < 43.5).map(e => e.id || e.textContent)""")
    assert (cut, small) == ([], [])


def test_a_finished_cup_opens_on_its_winner(board, page):
    tid = _made(board, "single_elim", 4)
    for _ in range(3):
        s = _state(board, tid)
        a, b = (s["entrants"][s["next_match"][k]]["name"] for k in "ab")
        _win(board, tid, a, b)
    _open(page, board, "night")
    expect(page.locator("#t-standings")).to_contain_text("tournament winner")
    assert page.locator("#t-standings").bounding_box()["y"] < page.locator("#t-bracket").bounding_box()["y"]


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("fmt", ["Groups and finals", "Double elimination"])
def test_every_name_fits_and_every_key_is_a_fingertip(board, page, size, fmt):
    _overview(page, board, 10 if fmt == "Groups and finals" else 8, fmt, size)
    for step in range(2):
        cut = page.evaluate("""() => [...document.querySelectorAll('#tournaments-root *')].filter(e =>
            e.offsetParent && e.getBoundingClientRect().right > innerWidth + 1).map(e => e.id || e.textContent)""")
        small = page.evaluate("""() => [...document.querySelectorAll('#tournaments-root button')].filter(e =>
            e.offsetParent && e.getBoundingClientRect().height < 43.5).map(e => e.id || e.textContent)""")
        assert (cut, small) == ([], [])
        if step == 0:
            page.click("#t-plan-go")
            expect(page.locator("#t-bracket-block")).to_be_visible()
