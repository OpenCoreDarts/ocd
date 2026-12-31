"""Party 501 — Play launches it with more than four players, cards compact, Skip player works."""
import json
import re

import pytest
from playwright.sync_api import expect

from trainer.tests.ui.setup_helpers import game_is_on
from trainer.tests.ui.test_invariants import _base_url

NAMES = ["ann", "bob", "cat", "dan", "eve", "fay"]


def _post(ui, path, body=None):
    r = ui.request.post(_base_url(ui) + path, headers={"Content-Type": "application/json"},
                        data=json.dumps(body or {}))
    assert r.ok, "POST %s failed: %s %s" % (path, r.status, r.text())
    return r


def test_party501_play_six_players_has_a_many_grid_and_skips_the_turn(ui):
    for name in NAMES:
        _post(ui, "/roster", {"player": name})
    ui.evaluate("(names) => localStorage.setItem('dt_play_lineup', JSON.stringify(names))", NAMES)
    ui.click("#view-play")
    expect(ui.locator("#play-root")).to_be_visible()

    # With 6 checked, ordinary tiles are capped at four; Party 501 stays playable.
    party = ui.locator("button.play-shelf-tile[data-mode='party501']")
    expect(party).to_be_visible()
    expect(party).not_to_have_attribute("aria-disabled", "true")
    expect(ui.locator("button.play-shelf-tile[data-mode='x01']")).to_have_attribute("aria-disabled", "true")
    party.click()
    expect(ui.locator("#play-opts-pane")).to_be_visible()
    expect(ui.locator("#play-opts-body")).to_contain_text("Skip player")
    ui.click("#play-opts-start")
    ui.wait_for_selector("#board-svg", state="visible")
    ui.wait_for_function("() => getComputedStyle(document.getElementById('start')).display === 'none'")

    expect(ui.locator(".pcards[data-many='1'] .pcard")).to_have_count(6)
    expect(ui.locator("#skip-player")).to_be_visible()
    expect(ui.locator(".pcards .pcard.is-turn .pcard-name").first).to_have_text("ann")
    ui.click("#skip-player")
    expect(ui.locator("#msg")).to_contain_text("Skipped ann — bob to throw")
    expect(ui.locator(".pcards .pcard.is-turn .pcard-name").first).to_have_text("bob")

    # A dart in the visit takes the Skip key away; the pull brings it back for the next player.
    _post(ui, "/review/add", {"contact_mm": {"x": 0.0, "y": 50.0}})
    expect(ui.locator("#skip-player")).to_be_hidden()
    _post(ui, "/visit/new")
    expect(ui.locator("#skip-player")).to_be_visible()
    expect(ui.locator(".pcards .pcard.is-turn .pcard-name").first).to_have_text("cat")


EIGHT = NAMES + ["gus", "hal"]
TWELVE = EIGHT + ["ida", "jon", "kim", "leo"]
# a narrow tablet, a wide one, and the wide one lying down
NARROW, WIDE, LYING = (686, 1097), (800, 1280), (1280, 800)

_CARDS = """() => {
  const box = e => { const r = e.getBoundingClientRect(); return {x: r.x, r: r.right, t: r.y, b: r.bottom} }
  const area = box(document.getElementById('match-board'))
  return {area, cards: [...document.querySelectorAll('.pcards > .pcard')].map(c => ({
    name: c.querySelector('.pcard-name').textContent, turn: c.classList.contains('is-turn'), box: box(c),
    score: box(c.querySelector('.pcard-score')), cut: c.scrollHeight > c.clientHeight + 1}))}
}"""


_TWO_FRAMES = "() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))"


def _start(ui, names, size):
    for name in names:
        _post(ui, "/roster", {"player": name})
    ui.evaluate("(names) => localStorage.setItem('dt_play_lineup', JSON.stringify(names))", names)
    ui.set_viewport_size({"width": size[0], "height": size[1]})
    ui.click("#view-play")
    ui.click("button.play-shelf-tile[data-mode='party501']")
    ui.click("#play-opts-start")
    ui.wait_for_function("() => getComputedStyle(document.getElementById('start')).display === 'none'")
    expect(ui.locator(".pcards[data-many='1'] .pcard")).to_have_count(len(names))
    game_is_on(ui)


def _visit(ui, nxt):
    """Three darts and the pull; `nxt` throws next."""
    for x in (0.0, 5.0, 10.0):
        _post(ui, "/review/add", {"contact_mm": {"x": x, "y": 50.0}})
    _post(ui, "/visit/new")
    expect(ui.locator(".pcards .pcard.is-turn .pcard-name").first).to_have_text(nxt)


def _whole(card, area):
    return (card["box"]["t"] >= area["t"] - 1 and card["box"]["b"] <= area["b"] + 1
            and card["score"]["b"] <= card["box"]["b"] and not card["cut"])


@pytest.mark.parametrize("size", [NARROW, WIDE, LYING], ids=lambda s: "%dx%d" % s)
@pytest.mark.parametrize("names", [NAMES[:5], NAMES, EIGHT], ids=lambda n: "%d players" % len(n))
def test_up_to_eight_players_see_every_score_without_scrolling(ui, names, size):
    _start(ui, names, size)
    for nxt in names[1:] + names[:1]:      # a whole round, so every card carries its average too
        _visit(ui, nxt)
    seen = ui.evaluate(_CARDS)
    hidden = [c["name"] for c in seen["cards"] if not _whole(c, seen["area"])]
    assert not hidden, (hidden, seen)


@pytest.mark.parametrize("size", [NARROW, WIDE, LYING], ids=lambda s: "%dx%d" % s)
def test_with_more_players_the_throwers_card_comes_into_view(ui, size):
    _start(ui, TWELVE, size)
    for i in range(len(TWELVE)):           # down the list, and back up to the first
        ui.click("#skip-player")
        nxt = TWELVE[(i + 1) % len(TWELVE)]
        expect(ui.locator(".pcards .pcard.is-turn .pcard-name").first).to_have_text(nxt)
        ui.evaluate(_TWO_FRAMES)
        seen = ui.evaluate(_CARDS)
        turn = next(c for c in seen["cards"] if c["turn"])
        assert _whole(turn, seen["area"]), (nxt, turn, seen["area"])


@pytest.mark.parametrize("size", [(360, 780), NARROW, WIDE, LYING], ids=lambda s: "%dx%d" % s)
@pytest.mark.parametrize("names", [NAMES, TWELVE], ids=lambda n: "%d players" % len(n))
def test_among_many_cards_the_next_one_says_next(ui, names, size):
    _start(ui, names, size)
    for i in range(1, len(names) + 1):
        ui.click("#skip-player")
        turn, nxt = names[i % len(names)], names[(i + 1) % len(names)]
        expect(ui.locator(".pcards .pcard.is-turn .pcard-name").first).to_have_text(turn)
        expect(ui.locator(".pcards .sc-next")).to_have_count(1)
        expect(_card(ui, nxt).locator(".sc-next")).to_have_text("next")
        seen = ui.evaluate(_BADGE, ".pcards .sc-next")
        assert seen["inside"] and not seen["score"] and not seen["name"], (nxt, seen)
        ui.evaluate(_TWO_FRAMES)
        area, cards = (lambda s: (s["area"], {c["name"].split()[0]: c for c in s["cards"]}))(ui.evaluate(_CARDS))
        both = [cards[turn]["box"], cards[nxt]["box"]]
        assert _whole(cards[turn], area), (turn, seen)
        if max(b["b"] for b in both) - min(b["t"] for b in both) + 16 <= area["b"] - area["t"]:
            assert _whole(cards[nxt], area), (nxt, both, area)      # in view together where both fit


def test_four_cards_and_fewer_need_no_next(ui):
    _ann_wins(ui, ["ann", "bob", "cat"])
    expect(ui.locator(".sc-next")).to_have_count(0)


def test_scrolling_the_cards_by_hand_stays_until_the_turn_moves(ui):
    _start(ui, TWELVE, NARROW)
    ui.evaluate(_TWO_FRAMES)
    ui.evaluate("() => { document.getElementById('match-board').scrollTop = 9999 }")
    _post(ui, "/review/add", {"contact_mm": {"x": 0.0, "y": 50.0}})
    expect(ui.locator("#skip-player")).to_be_hidden()      # that dart is painted
    ui.evaluate(_TWO_FRAMES)
    assert ui.evaluate("() => document.getElementById('match-board').scrollTop") > 0


def test_no_key_of_the_panel_is_only_a_word_that_a_narrow_row_hides(ui):
    """A narrow row hides a key's <span> and leaves its icon; a key without an icon would be an empty box."""
    empty = ui.evaluate("""() => [...document.querySelectorAll('.ctl-row > .ctl-btn')].filter(b => {
      const left = b.cloneNode(true)
      left.querySelectorAll(':scope > span:not(.ico-words)').forEach(s => s.remove())
      return !left.textContent.trim() && !left.querySelector('svg,i')
    }).map(b => b.id)""")
    assert empty == []


@pytest.mark.parametrize("width", [360, 412, 600, 686, 800, 1280])
def test_the_skip_key_says_what_it_does_at_every_width(ui, width):
    _start(ui, NAMES, (width, 800 if width == 1280 else 1097))
    skip = ui.locator("#skip-player")
    expect(skip).to_be_visible()
    assert skip.inner_text().strip() == "Skip player"
    fit = "e => [e.scrollWidth - e.clientWidth, e.scrollHeight - e.clientHeight]"
    assert max(skip.evaluate(fit)) <= 1, skip.evaluate(fit)
    skip.click()
    undo = ui.locator("#undo-skip")
    expect(undo).to_be_visible()
    assert undo.inner_text().strip() == "Undo skip"
    for key in (skip, undo, ui.locator("#game-players"), ui.locator("#save")):               # side by side now
        assert max(key.evaluate(fit)) <= 1, key.evaluate(fit)


# --- the turn order: take a skip back, sit out, come back ---------------------------------------
def _turn(ui, name):
    expect(ui.locator(".pcards .pcard.is-turn .pcard-name").first).to_have_text(name)


def _card(ui, name):
    return ui.locator(".pcards > .pcard", has=ui.locator(".pcard-name", has_text=name))


def test_a_skip_can_be_taken_back_until_the_next_dart(ui):
    _start(ui, NAMES, NARROW)
    expect(ui.locator("#undo-skip")).to_be_hidden()
    ui.click("#skip-player")
    _turn(ui, "bob")
    ui.click("#undo-skip")
    _turn(ui, "ann")
    expect(ui.locator("#msg")).to_contain_text("Undid skip — ann to throw")
    expect(ui.locator("#undo-skip")).to_be_hidden()
    ui.click("#skip-player")
    _hold(ui, MISS)
    expect(ui.locator("#undo-skip")).to_be_hidden()


@pytest.mark.parametrize("size", [(412, 915), NARROW, WIDE, LYING], ids=lambda s: "%dx%d" % s)
def test_a_player_sits_out_from_their_card_and_comes_back_the_same_way(ui, size):
    _start(ui, NAMES[:5], size)
    key = ui.locator("#vs-host #sit-out")
    _hold(ui, MISS)                         # ann is throwing: bob can leave all the same
    _card(ui, "ann").click()
    expect(ui.locator("#vs-host .vs-sheet")).to_be_visible()
    expect(key).to_have_count(0)            # who throws cannot
    _card(ui, "bob").click()
    expect(key).to_have_text("Sit out")
    box = key.bounding_box()
    assert box["height"] >= 44 and box["y"] >= 0 and box["y"] + box["height"] <= size[1], box
    key.click()
    expect(ui.locator("#vs-host .vs-sheet")).to_have_count(0)
    expect(ui.locator("#msg")).to_contain_text("bob sits out. Tap the card to come back.")
    expect(_card(ui, "bob")).to_have_class(re.compile("is-away"))
    expect(_card(ui, "bob")).to_contain_text("sitting out")
    _post(ui, "/visit/commit")
    _post(ui, "/visit/new")
    _turn(ui, "cat")
    _card(ui, "bob").click()
    expect(key).to_have_text("Back in")
    key.click()
    expect(ui.locator("#msg")).to_contain_text("bob is back in")
    expect(_card(ui, "bob")).not_to_have_class(re.compile("is-away"))


def test_sitting_out_on_your_own_turn_passes_it_on_and_back_brings_it_back(ui):
    _start(ui, NAMES[:5], NARROW)
    _card(ui, "ann").click()
    ui.click("#vs-host #sit-out")
    _turn(ui, "bob")
    expect(ui.locator("#msg")).to_contain_text("ann sits out — bob to throw")
    _card(ui, "ann").click()
    ui.click("#vs-host #sit-out")
    _turn(ui, "ann")


@pytest.mark.parametrize("size", [NARROW, WIDE, LYING], ids=lambda s: "%dx%d" % s)
def test_a_card_that_sits_out_keeps_its_score_in_view(ui, size):
    _start(ui, EIGHT, size)
    for nxt in EIGHT[1:] + EIGHT[:1]:
        _visit(ui, nxt)
    for name in ("bob", "gus"):
        _post(ui, "/game/sit-out", {"seat": EIGHT.index(name), "sitting": True})
        expect(_card(ui, name)).to_contain_text("sitting out")
    seen = ui.evaluate(_CARDS)
    hidden = [c["name"] for c in seen["cards"] if not _whole(c, seen["area"])]
    assert not hidden, (hidden, seen)


def test_another_game_offers_nobody_to_sit_out(ui):
    _post(ui, "/game/new", {"mode": "match501", "player": "ann", "config": {
        "players": ["ann", "bob"], "legs": 1, "ranked": False, "starter_mode": "off"}})
    ui.reload()
    ui.locator('[data-vs-seat="1"]').click()
    expect(ui.locator("#vs-host .vs-sheet")).to_be_visible()
    expect(ui.locator("#vs-host #sit-out")).to_have_count(0)


_BADGE = """(mark) => {
  const words = e => { const r = document.createRange(); r.selectNodeContents(e); return r.getBoundingClientRect() }
  const card = document.querySelector(mark).closest('.pcard'), badge = card.querySelector(mark).getBoundingClientRect()
  // a cut name ends (with its dots) at the element's own padding
  const over = e => { const a = words(e), row = e.getBoundingClientRect(), w = Math.min(a.right, row.right - parseFloat(getComputedStyle(e).paddingRight))
    return w > badge.left && a.left < badge.right && row.bottom > badge.top && row.top < badge.bottom }
  return {badge: card.querySelector(mark).textContent, score: over(card.querySelector('.pcard-score')),
          name: over(card.querySelector('.pcard-name')), room: (n => { const c = getComputedStyle(n)
            return n.clientWidth - parseFloat(c.paddingLeft) - parseFloat(c.paddingRight) })(card.querySelector('.pcard-name')), inside: badge.right <= card.getBoundingClientRect().right}
}"""


@pytest.mark.parametrize("size", [(412, 915), NARROW, WIDE, LYING, (1097, 686)], ids=lambda s: "%dx%d" % s)
@pytest.mark.parametrize("count", [5, 6, 8])
def test_the_visit_badge_covers_neither_the_score_nor_the_name(ui, count, size):
    _start(ui, ["maximiliane"] + NAMES[1:] + EIGHT[6:count] if count > 6 else (["maximiliane"] + NAMES[1:])[:count], size)
    for x in (-2.0, 0.0, 2.0):
        _post(ui, "/review/add", {"contact_mm": {"x": x, "y": 103.0}})
    expect(ui.locator(".pcards .sc-visit")).to_have_text("180")
    seen = ui.evaluate(_BADGE, ".pcards .sc-visit")
    assert seen["inside"] and not seen["score"] and not seen["name"], seen
    assert seen["room"] >= 40, ("the name is down to a letter or two", seen)


_RING = """() => {
  const card = document.querySelector('.pcards > .pcard.is-turn'), c = getComputedStyle(card)
  const px = v => parseFloat(v) || 0
  const outside = px((c.boxShadow.match(/0px 0px 0px ([\\d.]+)px/) || [])[1])
  const inside = c.outlineStyle === 'solid' && px(c.outlineOffset) < 0 ? Math.min(px(c.outlineWidth), -px(c.outlineOffset)) : 0
  const r = card.getBoundingClientRect(), area = document.getElementById('match-board').getBoundingClientRect()
  const ring = {x: r.x - outside, r: r.right + outside, t: r.y - outside, b: r.bottom + outside}
  const hit = [...document.querySelectorAll('.pcards > .pcard')].filter(o => o !== card).filter(o => {
    const q = o.getBoundingClientRect()
    return q.x < ring.r - .5 && q.right > ring.x + .5 && q.y < ring.b - .5 && q.bottom > ring.t + .5 })
  return {thick: outside + inside, covers: hit.map(o => o.querySelector('.pcard-name').textContent),
          cut: ring.x < area.x - .5 || ring.r > area.right + .5 || ring.t < area.y - .5 || ring.b > area.bottom + .5}
}"""


@pytest.mark.parametrize("size", [(412, 915), NARROW, WIDE, LYING], ids=lambda s: "%dx%d" % s)
@pytest.mark.parametrize("names", [NAMES[:5], NAMES, EIGHT], ids=lambda n: "%d players" % len(n))
def test_among_many_cards_the_throwers_frame_is_thick_and_whole(ui, names, size):
    """It has to stand out from across the room, beside five and more loud colours."""
    _start(ui, names, size)
    for nxt in names[1:] + names[:1]:
        ui.click("#skip-player")
        expect(ui.locator(".pcards .pcard.is-turn .pcard-name").first).to_have_text(nxt)
        ui.evaluate(_TWO_FRAMES)
        ring = ui.evaluate(_RING)
        assert ring["thick"] >= (11 if size[0] > 599 else 9), (nxt, ring)      # a phone has less room
        assert not ring["covers"] and not ring["cut"], (nxt, ring)


def _dart(ui, y, x=0.0):
    _post(ui, "/review/add", {"contact_mm": {"x": x, "y": y}})


S20, D20 = 50.0, 166.0


def _open_party(ui, names, size):
    for name in names:
        _post(ui, "/roster", {"player": name})
    ui.evaluate("""(names) => { localStorage.setItem('dt_play_lineup', JSON.stringify(names))
        localStorage.setItem('ocd-view', 'play') }""", names)
    ui.set_viewport_size({"width": size[0], "height": size[1]})
    ui.reload(wait_until="domcontentloaded")
    ui.click("button.play-shelf-tile[data-mode='party501']")
    expect(ui.locator("#play-opts-pane")).to_be_visible()


def _rule(ui, name, what):
    return ui.locator("#play-opts-body").get_by_role("button", name="%s %s" % (name, what), exact=True)


def _start_button(ui, name, start):
    return ui.locator("#play-opts-body [aria-label='%s start'] button" % name).filter(has_text=str(start))


def _launch(ui):
    with ui.expect_request(lambda r: r.url.endswith("/game/new") and r.method == "POST") as req:
        ui.click("#play-opts-start")
    expect(ui.locator(".pcards .pcard").first).to_be_visible()
    game_is_on(ui)
    return json.loads(req.value.post_data or "{}")["config"]


def test_each_player_sets_their_own_start_double_in_and_double_out(ui):
    names = ["ann", "bob", "cat"]
    _open_party(ui, names, NARROW)
    # everybody opens on 501, straight in, double out
    for name in names:
        expect(_start_button(ui, name, 501)).to_have_attribute("aria-pressed", "true")
        expect(_rule(ui, name, "double in")).to_have_attribute("aria-pressed", "false")
        expect(_rule(ui, name, "double out")).to_have_attribute("aria-pressed", "true")
    _start_button(ui, "bob", 301).click()
    _rule(ui, "bob", "double in").click()
    _rule(ui, "cat", "double out").click()
    cfg = _launch(ui)
    assert cfg["start"] == [501, 301, 501]
    assert cfg["double_in"] == [False, True, False]
    assert cfg["double_out"] == [True, True, False]
    cards = ui.locator(".pcards .pcard")
    assert [cards.nth(i).locator(".pcard-score").inner_text() for i in range(3)] == ["501", "301", "501"]
    expect(cards.nth(1)).to_contain_text("Double in")
    expect(cards.nth(0)).not_to_contain_text("Double in")
    expect(cards.nth(2).locator("[title='straight-out']")).to_have_text("SO")


def test_a_players_rules_are_there_again_wherever_they_sit_next_time(ui):
    _open_party(ui, ["ann", "bob"], NARROW)
    _start_button(ui, "bob", 301).click()
    _rule(ui, "bob", "double in").click()
    _launch(ui)
    _post(ui, "/game/abandon")
    _open_party(ui, ["bob", "cat", "ann"], NARROW)
    expect(_start_button(ui, "bob", 301)).to_have_attribute("aria-pressed", "true")
    expect(_rule(ui, "bob", "double in")).to_have_attribute("aria-pressed", "true")
    for name in ("cat", "ann"):
        expect(_start_button(ui, name, 501)).to_have_attribute("aria-pressed", "true")
        expect(_rule(ui, name, "double in")).to_have_attribute("aria-pressed", "false")


@pytest.mark.parametrize("size", [NARROW, WIDE, LYING, (390, 844), (360, 740)])
def test_the_rules_of_a_full_party_are_one_row_each(ui, size):
    _open_party(ui, EIGHT, size)
    rows = ui.evaluate("""() => [...document.querySelectorAll('[data-play-seats] > div')].map(r => {
      const b = r.getBoundingClientRect()
      return {h: b.height, out: [...r.querySelectorAll('button')].some(k => {
        const x = k.getBoundingClientRect(); return x.right > b.right || x.left < b.left || x.height < 43.5})}})""")
    assert len(rows) == 8 and not [r for r in rows if r["out"]]
    height = 60 if size[0] > 600 else 106          # a phone: Double in and out beside the name, the starts below
    assert max(r["h"] for r in rows) <= height, rows


def test_darts_before_the_double_show_no_points(ui):
    _open_party(ui, ["ann", "bob"], NARROW)
    _rule(ui, "ann", "double in").click()
    _launch(ui)
    card = ui.locator(".pcards .pcard").first
    _dart(ui, S20)
    expect(ui.locator("#darts")).to_contain_text("20")
    expect(card.locator(".sc-visit")).to_have_count(0)
    expect(card).to_contain_text("Double in")
    expect(card.locator(".pcard-score")).to_have_text("501")
    _dart(ui, D20)
    expect(card.locator(".sc-visit")).to_have_text("40")
    expect(card.locator(".pcard-score")).to_have_text("461")
    expect(card).not_to_contain_text("Double in")


SIZES = [NARROW, WIDE, LYING, (390, 844)]


def _catch_up(ui):
    """The switch on the setup sheet: its block (label, key, note)."""
    return ui.locator("#play-opts-body > div").filter(has_text="Catch-up round")


@pytest.mark.parametrize("size", SIZES)
def test_the_catch_up_switch_is_on_and_in_view_before_the_game(ui, size):
    _open_party(ui, EIGHT, size)
    block = _catch_up(ui)
    key = block.get_by_role("button")
    expect(key).to_have_text("On")
    expect(key).to_have_attribute("aria-pressed", "true")
    expect(block).to_contain_text("still gets their turn")
    # nothing scrolled, nothing opened: the whole block is on the screen, above the players' rows
    box = block.bounding_box()
    assert box["y"] >= 0 and box["y"] + box["height"] <= size[1], box
    assert box["y"] + box["height"] <= ui.locator("[data-play-seats]").bounding_box()["y"]


def test_switched_off_the_choice_is_sent_and_kept(ui):
    _open_party(ui, ["ann", "bob"], NARROW)
    _catch_up(ui).get_by_role("button").click()
    expect(_catch_up(ui)).to_contain_text("ends on the first finish")
    assert _launch(ui)["catch_up"] is False
    _post(ui, "/game/abandon")
    _open_party(ui, ["ann", "bob"], NARROW)
    expect(_catch_up(ui).get_by_role("button")).to_have_text("Off")


def _to_the_last_visit(ui, names, size):
    """301, any dart may finish: everybody opens with 180, then Ann finishes with her sixth dart."""
    _open_party(ui, names, size)
    ui.locator("#play-opts-body > div").filter(has_text="Handicap").get_by_role("button").click()
    ui.locator("#play-opts-body button", has_text="301").click()
    ui.locator("#play-opts-body > div").filter(has_text="Double out").get_by_role("button").click()
    cfg = _launch(ui)
    assert (cfg["start"], cfg["double_out"], cfg["catch_up"]) == (301, False, True)
    for _ in names:
        _whole_visit(ui, T20, T20, T20)
    _whole_visit(ui, T20, T20, S1)


T20, S1, MISS = (0.0, 103.0), (15.45, 47.55), (0.0, 200.0)


def _hold(ui, *spots):
    for x, y in spots:
        _post(ui, "/review/add", {"contact_mm": {"x": x, "y": y}})


def _whole_visit(ui, *spots):
    _hold(ui, *spots)
    _post(ui, "/visit/commit")
    _post(ui, "/visit/new")


def test_the_players_after_the_first_finish_still_throw_and_the_page_says_what_they_need(ui):
    _to_the_last_visit(ui, ["ann", "bob", "cat"], NARROW)
    cards = ui.locator(".pcards .pcard")
    expect(cards.nth(1)).to_have_class(re.compile("is-turn"))
    expect(ui.locator("#msg")).to_have_text("ann finished (6) — bob can win in ≤2 or tie in 3")
    _whole_visit(ui, MISS, MISS, MISS)
    expect(cards.nth(2)).to_have_class(re.compile("is-turn"))
    _hold(ui, T20, T20, S1)
    expect(ui.locator("#msg")).to_contain_text("ann and cat share the win")
    _post(ui, "/visit/commit")
    expect(ui.locator("#msg")).to_have_text(
        "🏁 ann and cat share the win — check the last dart, then See results")
    expect(ui.locator("#match-board")).to_contain_text("#1 ann (6) · #1 cat (6)")
    ui.click("#results")
    expect(ui.locator("#summary-title")).to_have_text("🏆 ann and cat share the win!")


def test_the_last_players_miss_names_the_winner_and_no_leg(ui):
    _to_the_last_visit(ui, ["ann", "bob"], (390, 844))
    _hold(ui, MISS)                              # 121 is out of reach with two darts
    expect(ui.locator("#msg")).to_contain_text("ann wins")
    expect(ui.locator("#msg")).not_to_contain_text("leg won")
    expect(ui.locator("#msg")).to_contain_text("confirm visit")
    _whole_visit(ui)                             # confirmed and pulled: nothing is left to confirm
    expect(ui.locator("#msg")).to_have_text("🏁 ann wins — See results")


@pytest.mark.parametrize("how", ["skip", "pull"])
def test_a_skip_or_an_early_pull_can_end_the_game_and_leads_to_the_results(ui, how):
    _to_the_last_visit(ui, ["ann", "bob"], NARROW)
    expect(ui.locator("#msg")).to_contain_text("bob can win")
    if how == "skip":
        ui.click("#skip-player")
    else:
        _whole_visit(ui, T20)
    expect(ui.locator("#results")).to_be_visible()
    expect(ui.locator("#msg")).to_contain_text("ann wins")
    expect(ui.locator("#skip-player")).to_be_hidden()


# --- Play for 2nd and 3rd place ---

def _block(ui, label):
    return ui.locator("#play-opts-body > div").filter(has_text=label)


@pytest.mark.parametrize("size", SIZES)
def test_the_places_switch_is_off_and_in_view_from_three_players_on(ui, size):
    _open_party(ui, EIGHT, size)
    block = _block(ui, "Play for 2nd and 3rd place")
    expect(block.get_by_role("button")).to_have_text("Off")
    box = block.bounding_box()
    assert box["y"] >= 0 and box["y"] + box["height"] <= size[1], box
    block.get_by_role("button").click()
    expect(block).to_contain_text("at most 3 rounds for each place")


@pytest.mark.parametrize("size", [(360, 740), NARROW, LYING], ids=lambda s: "%dx%d" % s)
def test_a_double_tap_answers_one_question(ui, size):
    """Handicap shows and hides the rows over it: what lies under the finger then is not answered."""
    _open_party(ui, ["ann", "bob", "cat"], size)
    answers = "() => [...document.querySelectorAll('#play-opts-body button')].map(b => (b.ariaLabel || b.textContent) + ' ' + b.ariaPressed)"
    before = ui.evaluate(answers)
    key = _block(ui, "Handicap").get_by_role("button")
    key.scroll_into_view_if_needed()
    at = key.bounding_box()
    ui.mouse.dblclick(at["x"] + at["width"] / 2, at["y"] + at["height"] / 2)
    if _block(ui, "Handicap").get_by_role("button").inner_text() == "Off":
        ui.wait_for_timeout(500)
        _block(ui, "Handicap").get_by_role("button").click()
    assert ui.evaluate(answers) == before


def test_two_players_are_not_offered_places(ui):
    _open_party(ui, ["ann", "bob"], NARROW)
    expect(_catch_up(ui)).to_be_visible()
    expect(_block(ui, "Play for 2nd and 3rd place")).to_have_count(0)


def _ann_wins(ui, names, size=NARROW):
    """301, any dart may finish, no catch-up round: Ann wins with her sixth dart, the others have 121."""
    _open_party(ui, names, size)
    for label in ("Catch-up round", "Play for 2nd and 3rd place", "Handicap"):
        _block(ui, label).get_by_role("button").click()
    ui.locator("#play-opts-body button", has_text="301").click()
    _block(ui, "Double out").get_by_role("button").click()
    cfg = _launch(ui)
    assert (cfg["places"], cfg["catch_up"], cfg["double_out"]) == (True, False, False)
    for _ in names:
        _whole_visit(ui, T20, T20, T20)
    _hold(ui, T20, T20, S1)


def test_the_page_says_who_won_and_what_the_others_play_for(ui):
    _ann_wins(ui, ["ann", "bob", "cat", "dan"])
    msg, cards = ui.locator("#msg"), ui.locator(".pcards .pcard")
    _post(ui, "/visit/commit")
    expect(ui.locator("#results")).to_be_hidden()
    _post(ui, "/visit/new")
    expect(msg).to_have_text("ann wins — now for 2nd place, round 1 of 3")
    expect(cards.nth(0)).to_contain_text("1st place")
    expect(cards.nth(1)).to_have_class(re.compile("is-turn"))
    _whole_visit(ui, T20, T20, S1)
    expect(msg).to_have_text("bob is 2nd — now for 3rd place, round 1 of 3")
    expect(cards.nth(1)).to_contain_text("2nd place")
    _whole_visit(ui, MISS, MISS, MISS)
    _whole_visit(ui, S1, S1, S1)
    expect(msg).to_have_text("Playing for 3rd place, round 2 of 3")
    for _ in range(2):
        _whole_visit(ui, MISS, MISS, MISS)
        _whole_visit(ui, MISS, MISS, MISS)
    expect(ui.locator("#match-board")).to_contain_text(
        "#1 ann (6) · #2 bob (6) · #3 dan (118 left) · #4 cat (121 left)")
    expect(msg).to_contain_text("ann wins")
    ui.click("#results")
    expect(ui.locator("#summary-title")).to_have_text("🏆 ann wins!")


def test_a_new_game_while_places_are_played_for_says_that_the_win_counts(ui):
    _ann_wins(ui, ["ann", "bob", "cat"])
    _post(ui, "/visit/commit")
    _post(ui, "/visit/new")
    ui.locator("#newgame").scroll_into_view_if_needed()
    ui.click("#newgame")
    expect(ui.locator("#abandon-what-won")).to_be_visible()
    expect(ui.locator("#abandon-what-won")).to_contain_text("ann wins, and that counts")
    expect(ui.locator("#abandon-what")).to_be_hidden()
    expect(ui.locator("#abandon-yes")).to_have_text("End game & continue")


@pytest.mark.parametrize("size", [(360, 740), NARROW, LYING], ids=lambda s: "%dx%d" % s)
def test_after_the_win_the_game_can_end_with_its_results_instead_of_a_new_game(ui, size):
    _ann_wins(ui, ["ann", "bob", "cat"], size)
    _post(ui, "/visit/commit")
    _post(ui, "/visit/new")
    ui.locator("#newgame").scroll_into_view_if_needed()
    ui.click("#newgame")
    keys = [ui.locator(k) for k in ("#abandon-no", "#abandon-see", "#abandon-yes")]
    expect(keys[1]).to_have_text("See results")
    for key in keys:
        expect(key).to_be_visible()
        box = key.bounding_box()
        assert box["height"] >= 44 and box["x"] >= 0 and box["x"] + box["width"] <= size[0], box
        assert key.evaluate("e => e.scrollWidth <= e.clientWidth && e.scrollHeight <= e.clientHeight")
    keys[1].click()
    expect(ui.locator("#abandon-pane")).to_be_hidden()
    expect(ui.locator("#summary-title")).to_have_text("🏆 ann wins!")
    ui.click("#summary-play-again")                                 # the whole party, once more
    assert _order(ui) == ["bob", "cat", "ann"]


def test_before_anybody_has_won_there_are_no_results_to_see(ui):
    _start(ui, NAMES[:5], NARROW)
    ui.locator("#newgame").scroll_into_view_if_needed()
    ui.click("#newgame")
    expect(ui.locator("#abandon-what")).to_be_visible()
    expect(ui.locator("#abandon-see")).to_be_hidden()


@pytest.mark.parametrize("size", [NARROW, (360, 780)])
def test_the_longest_status_line_keeps_the_cell_at_three_lines(ui, size):
    names = ["Annika", "Roberta", "Frieda", "Zoe"]
    _ann_wins(ui, names, size)
    msg = ui.locator("#msg")
    for spots, said in (((), "Annika wins — now for 2nd place, round 1 of 3"),
                        ((T20, T20, S1), "Roberta is 2nd — now for 3rd place, round 1 of 3")):
        _whole_visit(ui, *spots)
        expect(msg).to_have_text(said)
        assert ui.evaluate("() => document.getElementById('msg').scrollHeight") < 60, said


def _order(ui):
    expect(ui.locator("#summary-pane")).to_be_hidden(timeout=10_000)
    expect(ui.locator(".pcards .pcard.is-turn")).to_have_count(1, timeout=10_000)     # the new game
    return [n.split()[0] for n in ui.locator(".pcards .pcard-name").all_inner_texts()]


def _result_without(ui, names, *leaving, size=NARROW):
    """Ann wins, then these players leave, and the result is open."""
    _ann_wins(ui, names, size)
    _post(ui, "/visit/commit")
    _post(ui, "/visit/new")
    for name in leaving:
        _post(ui, "/game/sit-out", {"seat": names.index(name), "sitting": True})
    ui.click("#results")
    expect(ui.locator("#summary-title")).to_have_text("🏆 ann wins!")


@pytest.mark.parametrize("size", [(360, 740), NARROW, LYING], ids=lambda s: "%dx%d" % s)
def test_the_next_game_starts_without_who_left_and_the_result_says_so(ui, size):
    _result_without(ui, ["ann", "bob", "cat"], "bob", size=size)
    card = ui.locator("#summary-sat-out")
    expect(card).to_contain_text("bob sat out. Tap to choose who is in the next game.")
    key = card.get_by_role("button", name="bob · out")
    box = key.bounding_box()                                        # in view as the result opens
    assert box["height"] >= 44 and box["x"] >= 0 and box["x"] + box["width"] <= size[0], box
    assert box["y"] + box["height"] <= ui.locator(".sum-bar").bounding_box()["y"], box
    expect(ui.locator("#summary-play-shuffle")).to_be_hidden()      # two are left
    ui.click("#summary-play-again")
    assert _order(ui) == ["cat", "ann"]


def test_a_player_who_left_can_be_brought_back_into_the_next_game(ui):
    _result_without(ui, ["ann", "bob", "cat", "dan"], "bob", "dan")
    card = ui.locator("#summary-sat-out")
    expect(card).to_contain_text("bob and dan sat out. Tap to choose who is in the next game.")
    card.get_by_role("button", name="dan · out").click()
    expect(card.get_by_role("button", pressed=True)).to_have_text(["dan · in"])
    expect(ui.locator("#summary-play-shuffle")).to_be_visible()
    card.get_by_role("button", name="bob · out").click()
    expect(card.get_by_role("button", pressed=True)).to_have_text(["bob · in", "dan · in"])
    ui.click("#summary-play-again")
    assert _order(ui) == ["bob", "cat", "dan", "ann"]


def test_a_tap_on_the_wrong_name_is_taken_back_by_the_same_tap(ui):
    _result_without(ui, ["ann", "bob", "cat", "dan"], "bob", "dan")
    keys = ui.locator("#summary-sat-out-keys button")
    where = lambda: [k.bounding_box() for k in keys.all()]     # noqa: E731
    expect(keys).to_have_text(["bob · out", "dan · out"])
    before = where()
    keys.nth(0).click()
    expect(keys).to_have_text(["bob · in", "dan · out"])
    assert where() == before                                        # a tap moves no key
    keys.nth(0).click()
    expect(keys).to_have_text(["bob · out", "dan · out"])
    ui.click("#summary-play-again")
    assert _order(ui) == ["cat", "ann"]


def test_another_game_starts_without_who_left_too(ui):
    _result_without(ui, ["ann", "bob", "cat", "dan"], "bob", "dan")
    ui.locator("#summary-sat-out").get_by_role("button", name="dan · out").click()
    ui.click("#summary-play-pick")
    expect(ui.locator("#play-root")).to_be_visible(timeout=10_000)
    assert json.loads(ui.evaluate("() => localStorage.getItem('dt_play_lineup')")) == ["ann", "cat", "dan"]


def test_repeat_on_the_finished_board_starts_without_who_left(ui):
    _ann_wins(ui, ["ann", "bob", "cat"])
    _post(ui, "/visit/commit")
    _post(ui, "/visit/new")
    _post(ui, "/game/sit-out", {"seat": 1, "sitting": True})
    expect(ui.locator("#match-board")).to_contain_text("#2 cat (121 left) · #3 bob (121 left, sat out)")
    ui.click("#repeatgame")
    if ui.locator("#abandon-yes").is_visible():
        ui.click("#abandon-yes")
    expect(ui.locator(".pcards .pcard")).to_have_count(2, timeout=10_000)
    assert _order(ui) == ["cat", "ann"]


def test_one_player_alone_is_offered_no_next_game(ui):
    _open_party(ui, ["ann", "bob"], NARROW)
    _block(ui, "Handicap").get_by_role("button").click()
    ui.wait_for_timeout(450)                                        # 170 lies there now: sooner is a double tap
    ui.locator("#play-opts-body button", has_text="170").click()
    assert _launch(ui)["start"] == 170
    _post(ui, "/game/sit-out", {"seat": 1, "sitting": True})
    _hold(ui, T20, T20, (0.0, 0.0))
    _post(ui, "/visit/commit")
    ui.click("#results")
    card, again = ui.locator("#summary-sat-out"), ui.locator("#summary-play-again")
    expect(card).to_contain_text(
        "bob sat out, and one player alone is no game. Tap bob to play again.")
    expect(again).to_be_hidden()
    card.get_by_role("button", name="bob · out").click()
    again.click()
    assert _order(ui) == ["bob", "ann"]


def test_the_results_tabs_read_in_the_order_of_the_places(ui):
    names = ["ann", "bob", "cat"]
    for name in names:
        _post(ui, "/roster", {"player": name})
    _post(ui, "/game/new", {"mode": "party501", "config": {
        "players": names, "start": 170, "double_out": False, "catch_up": False}})
    ui.reload(wait_until="domcontentloaded")
    game_is_on(ui)
    _whole_visit(ui, S1, S1, S1)
    _whole_visit(ui, T20, S1, S1)
    _hold(ui, T20, T20, (0, 0))                 # cat, the last to throw, is out
    _post(ui, "/visit/commit")
    _post(ui, "/visit/new")
    ui.click("#results")
    tabs = ui.locator("#summary-tabs button")
    expect(tabs).to_have_text([re.compile("^1st cat"), re.compile("^2nd bob"), re.compile("^3rd ann")])
    expect(tabs.first).to_have_class(re.compile("accent"))
