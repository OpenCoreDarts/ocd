"""The players list sits on a column grid.

On Play's "Who's playing?" every row was a pill sized to its content, so the ID badge, the "?" and the Stats
chip started at a different x on every row. Now every row is the list's full width and its parts are
columns: seat · colour · name (truncates) · ID state · its action (the "?", or Renew on a closed
row: a row never has both) · Stats. Players (the Trainer's list,
the same row with Settings, Global and ✕) is held to the same grid.

Measured on the board's tablet (SM-T510: 800×1280 CSS px portrait, 1280×800 landscape) with the
four ID states side by side and a long name. The states come from /identity/status, answered here
per name so each row is the state it is named for. Standing rule: HTTP, DOM ids, user-visible text.
"""
import json
import time
import urllib.parse
import urllib.request

import pytest
from playwright.sync_api import expect

TABLET_PORTRAIT = {"width": 800, "height": 1280}
TABLET_LANDSCAPE = {"width": 1280, "height": 800}
# tablets narrower than that one in portrait: the keys' own widths leave no room for a name beside them
NARROW_TABLETS = [{"width": 600, "height": 960}, {"width": 640, "height": 1024}, {"width": 720, "height": 1280},
                  {"width": 767, "height": 1024}]

# longer than the name column at the title size (16 px since; it was cut at 18 px with "-the-third")
LONG = "bartholomew-von-dartington-the-third-of-dartshire"
# name -> the /identity/status answer that gives that row its state
STATES = {
    "bobby": {"claimed": True, "npub": "npub1jonas"},                                   # ID ✓
    "camille": {"claimed": True, "made_here": True, "backed_up": False,
                "npub": "npub1camille"},                                                # Back up ID + ?
    "tester2": {"guest": True, "locked": True, "exp": 1},                               # 🔒 guest ended + Renew
    LONG: {"claimed": True, "made_here": True, "backed_up": False, "npub": "npub1long"},  # a long name
    "ann": {"claimed": True, "npub": "npub1ana"},
    "alex": {"closed": True},                                                          # 🔒 needs their ID + Renew
    "chelsea": {"guest": True, "exp": int(time.time()) + 5 * 3600 + 120},               # 🔑 5h 2m
}
SHORT = 8   # a name this long or shorter is never cut on the tablet


def _http(base, path, body):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.read()


GUESTS = {"tester2", "chelsea"}   # listed under "Guests" in Players, as on the board


def _seed(ui):
    base = ui.evaluate("location.origin")
    for name in STATES:
        _http(base, "/roster", {"player": name})

    def roster(route):
        if route.request.method != "GET":
            route.continue_()
            return
        resp = route.fetch()
        body = resp.json()
        for p in body.get("players") or []:
            if p.get("name") in GUESTS:
                p["guest"] = True
        route.fulfill(response=resp, body=json.dumps(body))
    ui.route("**/roster", roster)

    def status(route):
        name = route.request.url.split("player=", 1)[-1]
        name = urllib.parse.unquote(name)
        body = STATES.get(name)
        if body is None:
            route.continue_()
            return
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
    ui.route("**/identity/status?player=*", status)


# One record per row: its box, and the left x of each column's first box.
_MEASURE = """(sel) => [...document.querySelectorAll(sel)].map(r => {
  const box = el => { if (!el || el.offsetParent === null) return null; const b = el.getBoundingClientRect();
                      return {x: Math.round(b.left), r: Math.round(b.right), t: Math.round(b.top), b: Math.round(b.bottom)} };
  const id = r.querySelector('.roster-idcell') || r.querySelector('.roster-id, .roster-closed-id');
  const badge = r.querySelector('.roster-idcell > *') || r.querySelector('.roster-id, .roster-closed-id');
  const name = r.querySelector('.roster-name');
  const parts = [...r.querySelectorAll('.roster-swatch, .roster-name, .roster-id, .roster-closed-id, .roster-renew,'
                + ' .roster-id-help, .roster-settings, .roster-stats, .roster-global, .roster-rm')].map(box).filter(Boolean);
  return {
    name: r.dataset.name, row: box(r), id: box(id), badge: box(badge),
    seat: box(r.parentElement && r.parentElement.querySelector(':scope > .play-check')),
    settings: box(r.querySelector('.roster-settings')),
    help: box(r.querySelector('.roster-id-act')),
    swatch: box(r.querySelector('.roster-swatch')),
    nameBox: box(name),
    stats: box(r.querySelector('.roster-stats')),
    parts,
    idOverflow: id ? id.scrollWidth - id.clientWidth : 0,
    nameCut: name ? name.scrollWidth > name.clientWidth : false,
  }
})"""


def _assert_grid(rows, where, full_width=None, n=None):
    assert len(rows) >= (n or len(STATES)), (where, rows)
    first = rows[0]
    for row in rows:
        label = "%s row %s" % (where, row["name"])
        # every row the same width, from the same left edge
        assert abs(row["row"]["x"] - first["row"]["x"]) <= 1, (label, row["row"], first["row"])
        assert abs(row["row"]["r"] - first["row"]["r"]) <= 1, (label, row["row"], first["row"])
        # the columns: the ID state, the "?" slot and Stats start at one x on every row
        assert row["stats"] and abs(row["stats"]["x"] - first["stats"]["x"]) <= 1, (label, row["stats"], first["stats"])
        assert row["id"] and abs(row["id"]["x"] - first["id"]["x"]) <= 1, (label, row["id"], first["id"])
        assert row["help"] and abs(row["help"]["x"] - first["help"]["x"]) <= 1, (label, row["help"], first["help"])
        # the badge itself (ID ✓ / Back up ID / 🔒 guest ended / a pass) starts at the column's left
        # edge: a cell that lines up while the badge inside it floats right is not aligned
        assert row["badge"] and abs(row["badge"]["x"] - first["badge"]["x"]) <= 1, (label, row["badge"], first["badge"])
        assert abs(row["badge"]["x"] - row["id"]["x"]) <= 1, (label, "badge not at its column's left", row["badge"], row["id"])
        if first["settings"]:
            assert row["settings"] and abs(row["settings"]["x"] - first["settings"]["x"]) <= 1, (label, row["settings"], first["settings"])
        if first["seat"]:
            # Play: the seat (1, 2 or ○) is the first column, one x and one width on every row
            assert row["seat"] and abs(row["seat"]["x"] - first["seat"]["x"]) <= 1, (label, row["seat"], first["seat"])
            assert abs(row["seat"]["r"] - first["seat"]["r"]) <= 1, (label, row["seat"], first["seat"])
        assert row["idOverflow"] <= 1, (label, "the ID state spills out of its column")
        # one line: every control overlaps the first one vertically
        t0, b0 = row["parts"][0]["t"], row["parts"][0]["b"]
        off = [p for p in row["parts"] if p["t"] >= b0 or p["b"] <= t0]
        assert not off, (label, "wraps", off)
        # nothing sticks out of the row
        assert max(p["r"] for p in row["parts"]) <= row["row"]["r"] + 1, (label, row["parts"])
        # a long name truncates; a short one is read whole
        if len(row["name"]) <= SHORT:
            assert not row["nameCut"], (label, "a short name is cut")
    if full_width is not None:
        assert abs(first["row"]["r"] - full_width) <= 1, (where, first["row"], full_width)
    long_row = next(r for r in rows if r["name"] == LONG)
    assert long_row["nameCut"], (where, "the long name should truncate, not push the columns", long_row)


@pytest.mark.parametrize("viewport", [TABLET_PORTRAIT, TABLET_LANDSCAPE], ids=["portrait", "landscape"])
def test_play_lineup_rows_share_one_column_grid(ui, viewport):
    ui.set_viewport_size(viewport)
    _seed(ui)
    ui.click("#view-play")
    expect(ui.locator("#play-lineup .roster-row[data-name='tester2'] .roster-renew")).to_be_visible()
    expect(ui.locator("#play-lineup .roster-row[data-name='camille'] .roster-id")).to_have_text("Back up ID")
    expect(ui.locator("#play-lineup .roster-row[data-name='bobby'] .roster-id")).to_have_text("ID ✓")
    expect(ui.locator("#play-lineup .roster-row[data-name='camille'] .roster-id-help")).to_be_visible()
    rows = ui.evaluate(_MEASURE, "#play-lineup .roster-row")
    right = ui.evaluate("Math.round(document.getElementById('play-lineup').getBoundingClientRect().right)")
    _assert_grid(rows, "play %dx%d" % (viewport["width"], viewport["height"]), full_width=right)


@pytest.mark.parametrize("viewport", [TABLET_PORTRAIT, TABLET_LANDSCAPE], ids=["portrait", "landscape"])
def test_players_list_rows_share_one_column_grid(ui, viewport):
    ui.set_viewport_size(viewport)
    _seed(ui)
    ui.click("#user-chip")
    expect(ui.locator("#user-pane")).to_be_visible()
    expect(ui.locator("#user-list .roster-row[data-name='tester2'] .roster-renew")).to_be_visible()
    expect(ui.locator("#user-list .roster-row[data-name='camille'] .roster-id-help")).to_be_visible()
    rows = ui.evaluate(_MEASURE, "#user-list .roster-row")
    _assert_grid(rows, "players %dx%d" % (viewport["width"], viewport["height"]))


@pytest.mark.parametrize("viewport", NARROW_TABLETS, ids=lambda v: str(v["width"]))
def test_a_narrower_tablet_reads_every_name_in_players(ui, viewport):
    """Below the width the keys need beside a name, the name has the row's first line and the keys
    stand under it, still on one column grid. Before, the name was what the keys left over: one
    letter and dots."""
    ui.set_viewport_size(viewport)
    _seed(ui)
    ui.click("#user-chip")
    expect(ui.locator("#user-pane")).to_be_visible()
    expect(ui.locator("#user-list .roster-row[data-name='tester2'] .roster-renew")).to_be_visible()
    expect(ui.locator("#user-list .roster-row[data-name='camille'] .roster-id-help")).to_be_visible()
    rows = ui.evaluate(_MEASURE, "#user-list .roster-row")
    assert len(rows) >= len(STATES), rows
    first = rows[0]
    for row in rows:
        label = "%d row %s" % (viewport["width"], row["name"])
        if len(row["name"]) <= SHORT:
            assert not row["nameCut"], (label, "a short name is cut", row)
        assert max(p["r"] for p in row["parts"]) <= row["row"]["r"] + 1, (label, row)
        assert row["idOverflow"] <= 1, (label, "the ID state spills out of its column")
        assert row["nameBox"]["x"] >= row["swatch"]["r"], (label, "the colour covers the name", row)
        for col in ("badge", "help", "settings", "stats"):
            assert row[col] and abs(row[col]["x"] - first[col]["x"]) <= 1, (label, col, row[col], first[col])
        # the keys are one line of their own
        t0, b0 = row["badge"]["t"], row["badge"]["b"]
        off = [c for c in ("settings", "stats") if row[c]["t"] >= b0 or row[c]["b"] <= t0]
        assert not off, (label, "the keys wrap", off, row)


@pytest.mark.parametrize("viewport", NARROW_TABLETS, ids=lambda v: str(v["width"]))
def test_a_narrower_tablet_reads_every_name_in_play(ui, viewport):
    """Play's lineup has fewer keys on the row (no Settings, Global or ✕), so one line still holds."""
    ui.set_viewport_size(viewport)
    _seed(ui)
    ui.click("#view-play")
    expect(ui.locator("#play-lineup .roster-row[data-name='tester2'] .roster-renew")).to_be_visible()
    expect(ui.locator("#play-lineup .roster-row[data-name='camille'] .roster-id")).to_have_text("Back up ID")
    rows = ui.evaluate(_MEASURE, "#play-lineup .roster-row")
    _assert_grid(rows, "play %d" % viewport["width"])


def test_the_question_mark_still_opens_the_explainer_under_the_row(ui):
    """The "?" slot keeps: one tap opens the explainer inside the row, under its controls,
    across the row's full width."""
    ui.set_viewport_size(TABLET_PORTRAIT)
    _seed(ui)
    ui.click("#view-play")
    row = ui.locator("#play-lineup .roster-row[data-name='camille']")
    row.locator(".roster-id-help").click()
    box = row.locator(".roster-id-explainer")
    expect(box).to_be_visible()
    rb, bb, hb = row.bounding_box(), box.bounding_box(), row.locator(".roster-stats").bounding_box()
    assert rb and bb and hb
    assert bb["y"] >= hb["y"] + hb["height"] - 1, (bb, hb)
    assert bb["width"] > rb["width"] * 0.8, (bb, rb)


def _seat(ui, name):
    ui.locator("#play-lineup .play-line-row:has(.roster-row[data-name='%s']) .play-check" % name).click()
    expect(ui.locator("#play-lineup .play-line-row:has(.roster-row[data-name='%s']) .play-check" % name)
           ).to_have_attribute("aria-pressed", "true")


def _seated_two(ui):
    """On the tablet: bobby 1, camille 2, and the Stats line above the card."""
    _seat(ui, "bobby")
    _seat(ui, "camille")
    stats = ui.locator("#play-lineup .roster-row[data-name='camille'] .roster-stats")
    stats.click()
    expect(stats).to_have_attribute("aria-pressed", "false")
    stats.click()
    expect(stats).to_have_attribute("aria-pressed", "true")


def _seated_all(ui):
    for name in ("bobby", "camille", "ann", "chelsea"):   # PLAY_CAP; closed rows cannot be seated
        _seat(ui, name)


def _rotated(ui):
    _seated_two(ui)
    ui.click("#play-rotate")
    expect(ui.locator("#play-lineup .play-line-row").first.locator(".roster-row")).to_have_attribute("data-name", "camille")


def _shuffled(ui):
    _seated_all(ui)
    ui.click("#play-shuffle")


def _cleared(ui):
    _seated_two(ui)
    ui.click("#play-clear")
    expect(ui.locator("#play-lineup .play-check[aria-pressed='true']")).to_have_count(0)


def _added(ui):
    _seated_two(ui)
    ui.fill("#play-add", "newbie")
    ui.click("#play-add-go")
    expect(ui.locator("#play-lineup .roster-row[data-name='newbie']")).to_be_visible()


PLAY_STATES = {"two_seated": _seated_two, "all_seated": _seated_all, "rotated": _rotated,
               "shuffled": _shuffled, "cleared": _cleared, "added": _added}


@pytest.mark.parametrize("viewport", [TABLET_PORTRAIT, TABLET_LANDSCAPE], ids=["portrait", "landscape"])
@pytest.mark.parametrize("state", list(PLAY_STATES))
def test_play_lineup_stays_on_the_grid_with_seats(ui, viewport, state):
    """The grid holds in every lineup state the board goes through: players seated (orange 1, 2),
    all seats taken, after Rotate / Shuffle / Clear, after adding a player — each re-renders the
    lineup, and the seat column is part of the same grid."""
    ui.set_viewport_size(viewport)
    _seed(ui)
    ui.click("#view-play")
    expect(ui.locator("#play-lineup .roster-row[data-name='tester2'] .roster-renew")).to_be_visible()
    expect(ui.locator("#play-lineup .roster-row[data-name='camille'] .roster-id")).to_have_text("Back up ID")
    PLAY_STATES[state](ui)
    ui.wait_for_timeout(300)   # let the status refresh after the change repaint the lineup
    rows = ui.evaluate(_MEASURE, "#play-lineup .roster-row")
    right = ui.evaluate("Math.round(document.getElementById('play-lineup').getBoundingClientRect().right)")
    _assert_grid(rows, "play %s %dx%d" % (state, viewport["width"], viewport["height"]), full_width=right,
                 n=len(STATES) + (1 if state == "added" else 0))
