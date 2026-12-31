"""Party 501 in pairs: chosen on Play, one card and one score per pair, and the pairs stay together after it."""
import json
import re

import pytest
from playwright.sync_api import expect

from trainer.tests.ui.setup_helpers import game_is_on
from trainer.tests.ui.test_invariants import _base_url
from trainer.tests.ui.test_party501 import (
    LYING,
    MISS,
    NARROW,
    S1,
    T20,
    WIDE,
    _block,
    _card,
    _hold,
    _launch,
    _post,
    _whole_visit,
)

SIX = ["ann", "bob", "cat", "dan", "eve", "fay"]
PAIRS = ["ann + dan", "bob + eve", "cat + fay"]
PHONE = (360, 780)


def _pair(text):
    return re.sub(r"\s+", " ", text).strip()


def _names(ui):
    return [_pair(n) for n in ui.locator(".pcards .sc-pair").all_inner_texts()]


def _thrower(ui, pair, name):
    """The card on turn is this pair's, and this partner is the one in full ink."""
    card = ui.locator(".pcards .pcard.is-turn")
    expect(card.locator(".sc-pair > span:not(.sc-partner)")).to_have_text(re.compile(r"^(\+ )?%s$" % name))
    assert _pair(card.locator(".sc-pair").inner_text()) == pair


def _play_home(ui, names, size):
    for name in names:
        _post(ui, "/roster", {"player": name})
    ui.evaluate("""(names) => { localStorage.setItem('dt_play_lineup', JSON.stringify(names))
        localStorage.setItem('ocd-view', 'play') }""", names)
    ui.set_viewport_size({"width": size[0], "height": size[1]})
    ui.reload(wait_until="domcontentloaded")


def _open_pairs(ui, names=SIX, size=NARROW):
    _play_home(ui, names, size)
    ui.locator("#play-teams .play-teams-seg button").nth(1).click()
    ui.click("button.play-shelf-tile[data-mode='party501']")
    expect(ui.locator("#play-opts-pane")).to_be_visible()


def _short_game(ui, names=SIX, size=NARROW, places=True):
    """301, any dart may finish, no catch-up round, places from three pairs on."""
    _open_pairs(ui, names, size)
    _block(ui, "Catch-up round").get_by_role("button").click()
    if places:
        _block(ui, "Play for 2nd and 3rd place").get_by_role("button").click()
    ui.locator("#play-opts-body button", has_text="301").click()
    _block(ui, "Double out").get_by_role("button").click()
    return _launch(ui)


def _first_pair_wins(ui, **kw):
    """Everybody in the first round has 180, then Dan takes out what Ann left."""
    cfg = _short_game(ui, **kw)
    for _ in cfg["teams"]:
        _whole_visit(ui, T20, T20, T20)
    _hold(ui, T20, T20, S1)
    _post(ui, "/visit/commit")
    _post(ui, "/visit/new")


@pytest.mark.parametrize("size", [PHONE, NARROW, LYING], ids=lambda s: "%dx%d" % s)
def test_six_players_can_be_three_pairs_and_party_501_is_their_game(ui, size):
    _play_home(ui, SIX, size)
    keys = ui.locator("#play-teams .play-teams-seg button")
    alone, pairs = keys.nth(0), keys.nth(1)
    expect(alone).to_have_text("6 Players")
    expect(alone).to_have_attribute("aria-pressed", "true")
    expect(pairs).to_have_text("3 Pairs")
    pairs.click()
    chips = ui.locator("#play-teams .play-team-chip-names")
    expect(chips).to_have_text(PAIRS)
    expect(ui.locator("button.play-shelf-tile[data-mode='x01']")).to_have_attribute("aria-disabled", "true")
    ui.locator("#play-teams").get_by_role("button", name="Swap partners").click()
    met = chips.all_inner_texts()
    assert met != PAIRS and sorted(" + ".join(met).split(" + ")) == SIX, met
    colours = ui.locator("#play-teams .play-team-chip").evaluate_all("a => a.map(e => getComputedStyle(e).borderColor)")
    assert len(set(colours)) == 3, colours
    ui.click("button.play-shelf-tile[data-mode='party501']")
    note = ui.locator("#play-opts-body")
    expect(note).to_contain_text("3 Pairs · " + "  vs  ".join(met))
    expect(_block(ui, "Handicap")).to_have_count(0)                 # a pair has one score, so one rule for all
    expect(_block(ui, "Play for 2nd and 3rd place")).to_have_count(1)


def test_seven_players_do_not_pair_up(ui):
    _play_home(ui, SIX + ["gus"], NARROW)
    expect(ui.locator("button.play-shelf-tile[data-mode='party501']")).to_be_visible()
    expect(ui.locator("#play-teams")).to_be_hidden()


def test_a_pair_has_one_card_and_its_partners_take_turns(ui):
    cfg = _short_game(ui)
    assert (cfg["teams"], cfg["players"]) == ([["ann", "dan"], ["bob", "eve"], ["cat", "fay"]], SIX)
    assert _names(ui) == PAIRS
    for pair, name in zip(PAIRS, SIX[:3]):
        _thrower(ui, pair, name)
        _whole_visit(ui, T20, MISS, MISS)
    _thrower(ui, PAIRS[0], "dan")
    expect(ui.locator(".pcards .pcard.is-turn .pcard-score")).to_have_text("241")


@pytest.mark.parametrize("count", [4, 6, 8, 10])
@pytest.mark.parametrize("size", [PHONE, (412, 915), NARROW, WIDE, LYING], ids=lambda s: "%dx%d" % s)
def test_both_names_of_a_pair_can_be_read_on_every_card(ui, size, count):
    names = ["alexander", "benedikt", "christina", "dominique", "elisabeth",
             "frederick", "gabrielle", "henrietta", "isabella", "johannes"][:count]
    for name in names:
        _post(ui, "/roster", {"player": name})
    half = count // 2
    _post(ui, "/game/new", {"mode": "party501", "config": {
        "players": names, "teams": [[names[i], names[half + i]] for i in range(half)], "start": 501}})
    ui.set_viewport_size({"width": size[0], "height": size[1]})
    ui.reload(wait_until="domcontentloaded")
    game_is_on(ui)
    _hold(ui, S1)
    expect(ui.locator(".pcards .sc-visit")).to_be_visible()
    seen = ui.evaluate("""() => [...document.querySelectorAll('.pcards .pcard')].map(c => {
      const card = c.getBoundingClientRect()
      return [...c.querySelectorAll('.sc-pair > span')].map(n => { const r = n.getBoundingClientRect()
        return {name: n.textContent, w: r.width, inside: r.left >= card.left - 1 && r.right <= card.right + 1 && r.top >= card.top} })
    })""")
    assert len(seen) == half and all(len(pair) == 2 for pair in seen), seen
    for name in (n for pair in seen for n in pair):
        assert name["inside"] and name["w"] >= 20, seen
    if half == 2:                                    # a row each: neither is shortened
        assert ui.locator(".pcards .sc-pair > span").evaluate_all("a => a.every(e => e.scrollWidth <= e.clientWidth + 1)")
        assert ui.evaluate(COVERED) == []


COVERED = """() => {            // what stands on a pair's names: the score, the legs or the visit badge
  const glyphs = e => { const r = document.createRange(); r.selectNodeContents(e); return r.getBoundingClientRect() }
  const hit = (a, b) => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1
  return [...document.querySelectorAll('.pcards .pcard')].flatMap(c =>
    [...c.querySelectorAll('.sc-pair > span')].flatMap(n => [...c.querySelectorAll('.sc-score, .sc-legs, .sc-visit')]
      .filter(s => s.textContent && hit(n.getBoundingClientRect(), glyphs(s))).map(s => n.textContent + ' under ' + s.textContent)))
}"""


@pytest.mark.parametrize("size", [PHONE, (412, 915), NARROW, WIDE, LYING], ids=lambda s: "%dx%d" % s)
def test_two_teams_have_the_same_cards_in_x01_and_a_match(ui, size):
    names = ["ann", "benedikt", "catalina", "dan"]
    for name in names:
        _post(ui, "/roster", {"player": name})
    teams = {"players": names, "teams": [["ann", "catalina"], ["benedikt", "dan"]]}
    _post(ui, "/game/new", {"mode": "match501", "config": {**teams, "legs_to_win": 2, "start": 170, "double_out": False}})
    ui.set_viewport_size({"width": size[0], "height": size[1]})
    ui.reload(wait_until="domcontentloaded")
    game_is_on(ui)
    note = ui.locator("#match-board .mb-note")
    if size[0] <= 500:                                  # no room for it: never on the dart slots
        expect(note).to_be_hidden()
    else:
        expect(note).to_have_text("FRIENDLY first to 2")
        assert ui.evaluate("""() => document.querySelector('#match-board .mb-note').getBoundingClientRect().bottom
          <= document.querySelector('#darts').getBoundingClientRect().top + 1""")
    _hold(ui, T20)
    expect(note).to_have_count(0)
    for spot in (T20, (0, 0)):                          # a leg each side can read in brackets
        _hold(ui, spot)
    _post(ui, "/visit/commit")
    _post(ui, "/visit/new")
    _hold(ui, T20)
    expect(ui.locator(".pcards .sc-legs").first).to_have_text("(1)")
    assert ui.evaluate(COVERED) == []
    assert _names(ui) == ["ann + catalina", "benedikt + dan"]
    expect(ui.locator("#match-board")).not_to_contain_text("Team")


@pytest.mark.parametrize("size", [PHONE, WIDE, LYING], ids=lambda s: "%dx%d" % s)
def test_two_teams_in_cricket_stand_in_their_rows_whole(ui, size):
    names = ["ann", "benedikt", "catalina", "dan"]
    for name in names:
        _post(ui, "/roster", {"player": name})
    _post(ui, "/game/new", {"mode": "cricket", "config": {
        "players": names, "teams": [["ann", "catalina"], ["benedikt", "dan"]]}})
    ui.set_viewport_size({"width": size[0], "height": size[1]})
    ui.reload(wait_until="domcontentloaded")
    game_is_on(ui)
    _hold(ui, T20)
    cells = ui.locator("#match-board tbody .cr-name")
    expect(cells).to_have_text(["ann + catalina", "benedikt + dan"])
    assert cells.evaluate_all("""a => a.every(c => { const b = c.getBoundingClientRect()
      return [...c.querySelectorAll('.sc-pair > span')].every(n => { const r = n.getBoundingClientRect()
        return r.width >= 14 && r.top >= b.top - 1 && r.bottom <= b.bottom + 1 && r.right <= b.right + 1 }) })""")


def test_the_page_names_the_pair_that_won_and_the_places(ui):
    _first_pair_wins(ui)
    msg, cards = ui.locator("#msg"), ui.locator(".pcards .pcard")
    expect(msg).to_have_text("ann + dan wins — now for 2nd place, round 1 of 3")
    expect(cards.nth(0)).to_contain_text("1st place")
    _thrower(ui, PAIRS[1], "eve")
    _whole_visit(ui, T20, T20, S1)
    expect(msg).to_contain_text("ann + dan wins")                   # third is who is left
    expect(ui.locator("#match-board")).to_contain_text(
        "#1 ann + dan (6) · #2 bob + eve (6) · #3 cat + fay (121 left)")
    ui.click("#results")
    expect(ui.locator("#summary-title")).to_have_text("🏆 ann + dan wins!")
    ui.click("#summary-play-again")                                 # the next player starts, the pairs stay
    expect(ui.locator("#summary-pane")).to_be_hidden(timeout=10_000)
    expect(ui.locator(".pcards .pcard.is-turn")).to_have_count(1, timeout=10_000)
    assert _names(ui) == ["bob + eve", "cat + fay", "dan + ann"]


def test_a_pair_sits_out_from_its_card_and_the_next_game_starts_without_it(ui):
    _short_game(ui)
    _card(ui, "bob").click()
    ui.click("#vs-host #sit-out")
    expect(ui.locator("#msg")).to_contain_text("bob + eve sits out")
    expect(_card(ui, "bob")).to_have_class(re.compile("is-away"))
    _whole_visit(ui, T20, T20, T20)
    _thrower(ui, PAIRS[2], "cat")
    _whole_visit(ui, T20, T20, T20)
    _whole_visit(ui, T20, T20, S1)
    ui.click("#results")
    card = ui.locator("#summary-sat-out")
    expect(card).to_contain_text("bob + eve sat out. Tap to choose who is in the next game.")
    expect(card.get_by_role("button", name="bob + eve · out")).to_be_visible()
    ui.click("#summary-play-again")
    expect(ui.locator(".pcards .pcard")).to_have_count(2, timeout=10_000)
    assert _names(ui) == ["cat + fay", "dan + ann"]


def test_the_players_key_lists_the_pairs_and_a_pair_sits_out_as_one(ui):
    _short_game(ui)
    ui.click("#game-players")
    rows = ui.locator("#game-players-pane li")
    expect(rows.locator(".gp-name")).to_have_text(PAIRS)
    expect(rows.nth(0)).to_contain_text("to throw")
    rows.nth(1).locator("button").click()
    expect(rows.nth(1)).to_contain_text("sitting out")
    expect(rows.nth(1).locator("button")).to_have_text("Back in")
    expect(ui.locator("#game-players-add")).to_be_hidden()          # nobody joins a game of pairs
    ui.click("#game-players-close")
    expect(_card(ui, "bob")).to_have_class(re.compile("is-away"))


def test_another_game_after_a_pair_left_has_the_others_checked(ui):
    _first_pair_wins(ui)
    _post(ui, "/game/sit-out", {"seat": 1, "sitting": True})
    ui.click("#results")
    ui.click("#summary-play-pick")
    expect(ui.locator("#play-root")).to_be_visible(timeout=10_000)
    assert json.loads(ui.evaluate("() => localStorage.getItem('dt_play_lineup')")) == ["ann", "cat", "dan", "fay"]
    expect(ui.locator("#play-teams .play-team-chip-names")).to_have_text(["ann + dan", "cat + fay"])


def test_two_pairs_play_party_501_too_and_no_places(ui):
    _open_pairs(ui, SIX[:4])
    expect(_block(ui, "Play for 2nd and 3rd place")).to_have_count(0)
    cfg = _launch(ui)
    assert cfg["teams"] == [["ann", "cat"], ["bob", "dan"]] and "places" not in cfg
    assert _names(ui) == ["ann + cat", "bob + dan"]
    assert ui.request.get(_base_url(ui) + "/status").json()["state"]["game"] == "party501"
