"""The frame round the score of whoever throws: thick, in the opposite of the player's colour, and
clear of everything beside it. The same on every score display."""
import re

import pytest
from playwright.sync_api import expect

from trainer.tests.ui.test_party501 import _TWO_FRAMES, LYING, NARROW, WIDE, _post
from trainer.tests.ui.test_three_seat_layout import _open
from trainer.tests.ui.three_seat_states import cards

PHONE = (412, 915)
# Red and cyan are each other's opposite: one player's frame has the other one's colour.
COLOURS = {"ann": "#ff0000", "bob": "#00ffff", "cat": "#ff5200", "dan": "#80ff00", "eve": "#ffffff"}
OPPOSITE = {"ann": "rgb(0, 255, 255)", "bob": "rgb(255, 0, 0)", "cat": "rgb(0, 173, 255)"}
GREEN = "rgb(110, 231, 183)"             # a white card: the page's own colour for "it is your turn"

_FRAME = """() => {
  const on = [...document.querySelectorAll('.sc-card.is-turn')].filter(e => e.offsetParent)
  const card = on[0], c = getComputedStyle(card), px = v => parseFloat(v) || 0
  const m = c.boxShadow.match(/^(rgba?\\([^)]*\\)) 0px 0px 0px ([\\d.]+)px$/) || [], out = px(m[2])
  const inside = c.outlineStyle === 'solid' ? Math.min(px(c.outlineWidth), -px(c.outlineOffset)) : 0
  const r = card.getBoundingClientRect(), ring = {l: r.left - out, r: r.right + out, t: r.top - out, b: r.bottom + out}
  // 2 px of the panel stay between the frame and whatever is beside it
  const near = [...document.querySelectorAll('.sc-card, #darts > *, .mb-line, #status-bar, #leg-chalk, [data-mu="game-line"]')]
    .filter(e => e !== card && e.offsetParent && e.textContent.trim()).filter(e => { const q = e.getBoundingClientRect()
      return q.width && q.left < ring.r + 1.5 && q.right > ring.l - 1.5 && q.top < ring.b + 1.5 && q.bottom > ring.t - 1.5 })
  const under = [], walk = document.createTreeWalker(card, NodeFilter.SHOW_TEXT)
  while (walk.nextNode()) { const t = walk.currentNode, box = document.createRange(); if (!t.textContent.trim()) continue
    box.selectNodeContents(t); const q = box.getBoundingClientRect(), f = getComputedStyle(t.parentElement); if (!q.width) continue
    const ink = px(f.fontSize) * .72, mid = (q.top + q.bottom) / 2      // a line's box is taller than its capitals
    if (mid - ink / 2 < r.top + inside + 1 || mid + ink / 2 > r.bottom - inside - 1 || q.left < r.left + inside + 1) under.push(t.textContent.trim()) }
  let cut = ring.l < 0 || ring.r > innerWidth
  for (let e = card.parentElement; e; e = e.parentElement) if (getComputedStyle(e).overflow !== 'visible' && e !== document.body && e !== document.documentElement) {
    const q = e.getBoundingClientRect(); cut ||= ring.l < q.left - .5 || ring.r > q.right + .5 || ring.t < q.top - .5 || ring.b > q.bottom + .5 }
  return {n: on.length, colours: [m[1], c.outlineColor], thick: out + inside, cut, under, near: near.map(e => e.id || e.className),
          other: [...document.querySelectorAll('.sc-card:not(.is-turn)')].map(e => getComputedStyle(e).boxShadow)}
}"""


def _game(ui, names, size, mode="match501", **config):
    for name in names:
        _post(ui, "/roster", {"player": name})
        _post(ui, "/roster/color", {"player": name, "color": COLOURS[name]})
    ui.set_viewport_size({"width": size[0], "height": size[1]})
    _post(ui, "/game/new", {"mode": mode, "player": names[0], "config": {"players": list(names), **config}})
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="hidden", timeout=10_000)
    own = COLOURS[names[0]]
    ui.wait_for_function("(c) => [...document.querySelectorAll('.is-turn, .cr-on .cr-name')].some(e => e.style.background === c)",
                         timeout=8_000, arg="rgb(%d, %d, %d)" % tuple(int(own[i:i + 2], 16) for i in (1, 3, 5)))


def _check(frame, colour, least):
    assert frame["n"] == 1 and frame["colours"] == [colour, colour], frame
    assert frame["thick"] >= least and not frame["cut"] and not frame["near"] and not frame["under"], frame
    assert set(frame["other"]) <= {"none"}, frame


@pytest.mark.parametrize("size", [PHONE, NARROW, WIDE, LYING], ids=lambda s: "%dx%d" % s)
@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_the_throwers_frame_is_thick_and_in_the_opposite_colour(ui, n, size):
    names = ["ann", "bob", "cat", "dan"][:n]
    _game(ui, names, size)
    for name in names[:3]:
        expect(ui.locator(".sc-card.is-turn .pcard-name").first).to_have_text(name)
        ui.evaluate(_TWO_FRAMES)
        _check(ui.evaluate(_FRAME), OPPOSITE[name], 9)
        for x in (0.0, 5.0, 10.0):
            _post(ui, "/review/add", {"contact_mm": {"x": x, "y": 50.0}})
        _post(ui, "/visit/new")


def test_a_white_card_keeps_the_green_frame(ui):
    _game(ui, ["eve", "ann"], WIDE)
    expect(ui.locator(".sc-card.is-turn .pcard-name").first).to_have_text("eve")
    _check(ui.evaluate(_FRAME), GREEN, 9)


@pytest.mark.parametrize("mode", ["killer", "around_the_clock", "gotcha", "golf"])
def test_every_card_game_has_the_same_frame(ui, mode):
    _game(ui, ["ann", "bob", "cat"], WIDE, mode)
    expect(ui.locator(".sc-card.is-turn .pcard-name").first).to_have_text("ann")
    ui.evaluate(_TWO_FRAMES)
    _check(ui.evaluate(_FRAME), OPPOSITE["ann"], 9)


def test_the_cricket_row_has_it_too(ui):
    _game(ui, ["ann", "bob"], WIDE, "cricket")
    row = ui.locator("#match-board tr.cr-on")
    expect(row).to_contain_text("ann")
    got = row.evaluate("e => { const c = getComputedStyle(e); return [c.outlineColor, parseFloat(c.outlineWidth), parseFloat(c.outlineOffset)] }")
    assert got[0] == OPPOSITE["ann"] and got[1] >= 4 and got[2] == -got[1], got


@pytest.mark.parametrize("size", [PHONE, NARROW, WIDE, LYING], ids=lambda s: "%dx%d" % s)
@pytest.mark.parametrize("n", [2, 3, 4])
def test_the_online_cards_have_the_same_frame(browser, live_server, n, size):
    body = cards(["Ann", "Bob", "Cat", "Dan"][:n], thrower=0)
    ctx, page, _ = _open(browser, live_server, body, {"width": size[0], "height": size[1]})
    try:
        expect(page.locator("#match-ui-root [data-mu-seat='0']")).to_have_class(re.compile("is-turn"), timeout=5_000)
        page.evaluate(_TWO_FRAMES)
        _check(page.evaluate(_FRAME), "rgb(255, 155, 0)", 9)      # seat 0 is blue
    finally:
        ctx.close()
