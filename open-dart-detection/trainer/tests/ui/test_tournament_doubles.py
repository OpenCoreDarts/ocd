"""Open doubles through the pages a player uses: two against two with another partner every match,
one table for everybody, and one final of the top four.

Standing rule: DOM ids, HTTP endpoints and user-visible text only — never app globals.
"""
import re
import time

from playwright.sync_api import expect

from trainer.tests.ui.test_tournament_pool import (
    _check_out, _choose, _make, _open, _party_from_play, _state, _who, board)
from trainer.tests.ui.test_setup_roster import _ensure_players

__all__ = ["board"]                                  # the fixture, shared with the pool's tests

SIX = ["dblann", "dblbob", "dblcat", "dbldan", "dbleve", "dblsam"]


def _doubles(c, names=SIX, **kw):
    return _make(c, names, format="open_doubles", **kw)


def _names(c, tid, slot):
    e = _state(c, tid)["entrants"]
    return [e[slot[k]]["name"] for k in ("a", "a2", "b", "b2")]


def _in_flight(c, tid):
    """The match on the board, once the page's tap has started it."""
    for _ in range(100):
        live = _state(c, tid)["live_match"]
        if live:
            return live
        time.sleep(0.1)
    raise AssertionError("no match started")


def _line(names):
    return "%s + %s vs %s + %s" % tuple(names)


def _play(c, tid, slot_id=None):
    """The suggested match, won by the pair that throws first; its result is left."""
    slot = slot_id or _state(c, tid)["playable_slots"][0]["slot_id"]
    r = c.post("/tournament/%s/match/start" % tid, json={"slot_id": slot})
    assert r.status_code == 200, r.text
    _check_out(c)
    assert not _state(c, tid)["in_flight"]
    assert c.post("/game/abandon", json={"reason": "post_game"}).status_code == 200


# ── making one ───────────────────────────────────────────────────────────────────────────
def test_doubles_from_play_ask_no_handicap_and_no_ranked(ui):
    _party_from_play(ui, SIX)
    _choose(ui, "format", "Open doubles")
    opts = ui.locator("#t-create-opts")
    expect(opts).to_contain_text("another partner every match")
    for gone in ("handicap", "ranked"):
        expect(opts.locator("[data-opt='%s']" % gone)).to_have_count(0)
    expect(ui.locator("#t-create-estimate")).to_contain_text("5 matches")       # 6 × 3 / 4
    expect(ui.locator("#t-create-playoffs")).to_contain_text("for the final")
    ui.click("#t-create-go")
    expect(ui.locator("#t-screen-plan")).to_contain_text("+")                   # pairs before the start
    ui.click("#t-plan-go")
    expect(ui.locator("#t-who-chips button")).to_have_count(6)
    expect(ui.locator("#t-detail-meta")).to_contain_text("Open doubles · 501 double out · best of 1 · 0 played")
    expect(ui.locator("#t-next-label")).to_have_text(re.compile(r"^\w+ \+ \w+ vs \w+ \+ \w+$"))


def test_handicap_left_on_does_not_block_the_doubles(ui):
    """Own rules set in an open pool, then Open doubles: the rows are gone and the evening starts."""
    _party_from_play(ui, SIX[:4])
    ui.click("#t-create-handicap")
    ui.locator("#t-create-names").get_by_text("170", exact=True).first.click()
    _choose(ui, "format", "Open doubles")
    expect(ui.locator("#t-create-names button")).to_have_count(0)
    ui.click("#t-create-go")
    expect(ui.locator("#t-screen-plan")).to_contain_text("+")
    ui.click("#t-plan-go")
    expect(ui.locator("#t-who-chips button")).to_have_count(4)
    cup = ui.request.get(ui.url.rstrip("/") + "/tournaments").json()[0]["tournament_id"]
    t = ui.request.get(ui.url.rstrip("/") + "/tournament/" + cup).json()
    assert not t["cfg"]["handicap"] and not any(e.get("start") for e in t["entrants"].values())


def test_play_set_to_pairs_opens_the_doubles(ui):
    _ensure_players(ui, SIX)
    ui.evaluate("(l) => localStorage.setItem('dt_play_lineup', JSON.stringify(l))", SIX)
    ui.click("#view-play")
    ui.locator("#play-teams").get_by_role("button", name="3 Pairs").click()
    ui.locator(".play-shelf-tile[data-mode='party_tournament']").click()
    expect(ui.locator("#t-create-opts [data-opt='format'] [aria-checked='true']")).to_have_text("Open doubles")
    expect(ui.locator("#t-create-names")).to_have_text(" · ".join(SIX))


def test_doubles_can_be_made_before_anybody_is_in(ui):
    ui.click("#view-tournaments")
    ui.click("#t-new-btn")
    ui.fill("#t-create-name", "doubles night")
    _choose(ui, "format", "Open doubles")
    ui.click("#t-create-go")
    expect(ui.locator("#t-bracket")).to_have_text("Add four players to begin.")
    for name in SIX[:4]:
        expect(ui.locator("#t-pool-add")).to_be_hidden()           # the names are the thing to do now
        ui.fill("#t-entrant-name", name)
        ui.press("#t-entrant-name", "Enter")
        expect(ui.locator("#t-entrant-name")).to_have_value("")
    expect(ui.locator("#t-next-label")).to_have_text(re.compile(r"^\w+ \+ \w+ vs \w+ \+ \w+$"))


# ── an evening ───────────────────────────────────────────────────────────────────────────
def test_the_suggested_four_start_and_the_board_names_both_pairs(board, page):
    tid = _doubles(board)
    want = _line(_names(board, tid, _state(board, tid)["playable_slots"][0]))
    _open(page, board)
    expect(page.locator("#t-next-label")).to_have_text(want)
    page.click("#t-start-match")
    _in_flight(board, tid)
    page.click("#newgame")                                          # the match is paused, never lost
    page.click("#abandon-yes")
    expect(page.locator("#abandon-pane")).to_be_hidden()
    if page.locator("#setup-pane").is_visible():
        page.click("#setup-cancel")
    page.click("#view-tournaments")
    expect(page.locator("#t-in-flight-label")).to_have_text(want)


def test_tapping_who_is_ready_asks_the_board_for_their_matches(board, page):
    tid = _doubles(board)
    _open(page, board)
    away = _names(board, tid, _state(board, tid)["playable_slots"][0])[0]
    ready = [n for n in SIX if n != away][:4]
    for i, name in enumerate(ready):
        _who(page, name).click()
        expect(page.locator("#t-who-chips button[aria-pressed='true']")).to_have_count(i + 1)
    label = page.locator("#t-next-label")
    for name in ready:
        expect(label).to_contain_text(name)
    # the same four can stand in three ways, and every one of them can be started
    expect(page.locator("#t-bracket [data-pair]")).to_have_count(2)
    page.locator("#t-bracket [data-pair] [data-start]").last.click()
    assert sorted(_in_flight(board, tid)["players"]) == sorted(ready)


def test_a_fifth_ready_player_is_told_that_four_play(board, page):
    _doubles(board)
    _open(page, board)
    for name in SIX[:5]:
        _who(page, name).click()
    expect(page.locator("#t-bracket")).to_have_text("Four play at a time. Tap somebody out.")
    expect(page.locator("#t-next-up")).to_be_hidden()
    _who(page, SIX[4]).click()
    expect(page.locator("#t-next-label")).to_contain_text(SIX[0])


def test_everybody_has_their_own_row_and_partners_change(board, page):
    tid = _doubles(board)
    first = _names(board, tid, _state(board, tid)["playable_slots"][0])
    _play(board, tid)
    _open(page, board)
    rows = page.locator("#t-standings [data-row]")
    expect(rows).to_have_count(6)
    for name in first[:2]:
        expect(rows.filter(has_text=name)).to_contain_text("1–0")
    for name in first[2:]:
        expect(rows.filter(has_text=name)).to_contain_text("0–1")
    now = _names(board, tid, _state(board, tid)["playable_slots"][0])
    assert {frozenset(now[:2]), frozenset(now[2:])}.isdisjoint({frozenset(first[:2]), frozenset(first[2:])})


def test_with_three_left_the_page_says_so_and_the_leader_can_be_crowned(board, page):
    tid = _doubles(board, SIX[:4])
    _play(board, tid)
    gone = next(k for k, e in _state(board, tid)["entrants"].items() if e["name"] == SIX[3])
    assert board.post("/tournament/%s/retire" % tid, json={"entrant_id": gone}).status_code == 200
    _open(page, board)
    expect(page.locator("#t-bracket")).to_have_text("Doubles take four players. 3 are still here.")
    expect(page.locator("#t-pool-playoffs")).to_have_text("Crown the leader…")


# ── the end ──────────────────────────────────────────────────────────────────────────────
def test_the_final_is_one_match_and_both_of_the_pair_win(board, page):
    tid = _doubles(board)
    for _ in range(5):
        _play(board, tid)
    _open(page, board)
    expect(page.locator("#t-pool-playoffs")).to_have_text("Start the final…")
    page.click("#t-pool-playoffs")
    block = page.locator("#t-playoffs-block")
    expect(page.locator("#t-po-title")).to_have_text("The end of the doubles")
    size = block.locator("[data-opt='size']")
    expect(size.get_by_role("radio")).to_have_text(["Crown the leader", "Final of the top 4"])
    expect(block).to_contain_text("1st and 4th against 2nd and 3rd")
    expect(block.locator("[data-opt='bronze']")).to_have_count(0)
    expect(page.locator("#t-po-plan .tp-row")).to_have_count(1)
    expect(page.locator("#t-po-open")).to_have_text("Nobody can join after this.")
    _choose(page, "best_of", "1")
    expect(page.locator("#t-po-estimate")).to_contain_text("1 match")
    page.click("#t-po-go")
    expect(page.locator("#t-next-up")).to_be_visible()
    final = _state(board, tid)["playable_slots"]
    assert [s["slot_id"] for s in final] == ["po-final"]
    pair = _names(board, tid, final[0])
    expect(page.locator("#t-next-label")).to_have_text(_line(pair))
    _play(board, tid)
    page.reload(wait_until="domcontentloaded")
    _open(page, board)
    top = page.locator("#t-standings")
    expect(top).to_contain_text("tournament winners")
    winners = {_state(board, tid)["entrants"][r["entrant"]]["name"] for r in _state(board, tid)["standings"] if r["rank"] == 1}
    assert winners == set(pair[:2])
    for name in winners:
        expect(top.locator("div", has_text="tournament winners").first).to_contain_text(name)
    expect(page.locator("#t-bracket .tp-won")).to_have_count(2)
