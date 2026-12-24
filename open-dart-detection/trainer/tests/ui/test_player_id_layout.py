"""The Player ID screen's order: each state shows only what
belongs to it, in one order — the header with the short ID and ✕, one main card with at most one
primary action, "On this board" as a quiet list with Remove last and set apart, and "More" folded.

The state matrix, driven against a real board (a throwaway one, never a rig):
  none          a plain player without an ID: Create my player ID, I already have one
  made          a board-made ID not backed up: Back up your ID → Show my 12 words
  made_backed   a board-made ID backed up: Backed up ✓, no Show my 12 words
  key           words typed in here: the paper check, never Create / I already have one
  guest         a live guest pass: the pass, Change my name, Remove from this board
  household     lives here: the household pass, Change my name, Remove from this board, More
  closed        a name whose ID has no proof here: Guest pass (QR), I already have one, Free this name, More
  ended_guest   an ended guest: the pass ended, Free this name
"""
import re

import pytest
from playwright.sync_api import expect

from trainer import identity
from trainer.identity import generate
from trainer.tests.ui.test_player_id_screen import _open_player_id

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

# every control of the start step whose showing depends on the state
CONTROLS = ["claim-intro", "claim-new", "claim-have", "claim-closed", "claim-closed-guest",
            "claim-linked", "claim-backup", "claim-backup-show", "claim-backed", "claim-guest",
            "claim-rename", "claim-switch", "claim-free", "claim-guest-free", "claim-forget",
            "claim-guest-end", "claim-more"]

EXPECT = {
    "none": {"claim-intro", "claim-new", "claim-have"},
    "made": {"claim-linked", "claim-backup", "claim-backup-show", "claim-rename", "claim-switch",
             "claim-forget", "claim-more"},
    "made_backed": {"claim-linked", "claim-backed", "claim-rename", "claim-switch", "claim-forget",
                    "claim-more"},
    "key": {"claim-linked", "claim-rename", "claim-switch", "claim-forget", "claim-more"},
    "guest": {"claim-guest", "claim-rename", "claim-guest-end"},
    "household": {"claim-guest", "claim-rename", "claim-guest-end", "claim-more"},
    "closed": {"claim-closed", "claim-closed-guest", "claim-have", "claim-free", "claim-more"},
    "ended_guest": {"claim-guest", "claim-guest-free"},
}
# the one primary action of a state; the others have none (nothing there asks to be done next)
PRIMARY = {"none": "claim-new", "made": "claim-backup-show", "closed": "claim-closed-guest"}
# the last row of "On this board", set apart in the danger tone
LAST_ROW = {"made": "claim-forget", "made_backed": "claim-forget", "key": "claim-forget",
            "guest": "claim-guest-end", "household": "claim-guest-end"}


def _dialogs(ui):
    ui.on("dialog", lambda d: d.accept())


def _reload(ui):
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="visible")


def _open_row(ui, name, cls=".roster-id"):
    if not ui.locator("#user-pane").is_visible():
        ui.click("#user-chip")
    ui.locator("#user-list .roster-row[data-name='%s']" % name).locator(cls).click()
    expect(ui.locator("#claim-pane")).to_be_visible()
    expect(ui.locator("#claim-who")).to_have_text(name)


def _state_none(ui, live_server):
    _open_player_id(ui, "lynone", plain=True)


def _state_made(ui, live_server):
    _open_player_id(ui, "lymade")


def _state_made_backed(ui, live_server):
    _open_player_id(ui, "lybacked")
    ui.locator("#claim-backup-show").click()
    if ui.locator("#claim-approve").is_visible():                      # someone lives on the shared board
        ui.locator("#claim-approve-list button").first.click()
    expect(ui.locator("#claim-words")).to_be_visible()
    ui.locator("#claim-done").click()
    expect(ui.locator("#claim-backed")).to_have_text("Backed up ✓")


def _state_key(ui, live_server):
    words, _i = generate()
    assert ui.request.post(live_server + "/identity/import", data={"player": "lykey", "words": words}).ok
    _open_player_id(ui, "lykey")


def _guest(live_server, name):
    from trainer.tests.test_guest_endpoints import _parent, phone
    from trainer.tests.ui.test_players_row_fit import _http
    opened = _http(live_server, "/guest/open", {})
    ch = _http(live_server, "/api/guest/v1/challenge/%s" % opened["nonce"])
    _http(live_server, "/api/guest/v1/accept", {"nonce": opened["nonce"],
                                               "event": phone(ch, name=name, parent=_parent(name))})
    _http(live_server, "/guest/confirm", {"nonce": opened["nonce"], "host_key": opened["host_key"]})


def _state_guest(ui, live_server):
    _guest(live_server, "lyguest")
    _reload(ui)
    _open_row(ui, "lyguest")


def _state_household(ui, live_server):
    from trainer.tests.ui.test_household_pane import _arrive, _open_household, _resident
    _resident(ui, "lyowner")
    _open_household(ui)
    _arrive(ui, name="lyhome", seed="lyhome")
    ui.locator("#guest-resident-list .resident-tap").first.click()
    expect(ui.locator("#guest-pane")).to_be_hidden()
    _open_row(ui, "lyhome")


def _state_closed(ui, live_server):
    words, _i = generate()
    assert ui.request.post(live_server + "/identity/import", data={"player": "lyclosed", "words": words}).ok
    assert ui.request.post(live_server + "/identity/forget", data={"player": "lyclosed"}).ok
    _reload(ui)
    _open_row(ui, "lyclosed", ".roster-closed-id")


def _state_ended_guest(ui, live_server):
    from trainer.tests.ui.test_players_row_fit import _ended_guest
    _ended_guest(live_server, name="lyended")
    _reload(ui)
    _open_row(ui, "lyended", ".roster-closed-id")


SETUP = {"none": _state_none, "made": _state_made, "made_backed": _state_made_backed,
         "key": _state_key, "guest": _state_guest, "household": _state_household,
         "closed": _state_closed, "ended_guest": _state_ended_guest}


def _visible(ui):
    return {i for i in CONTROLS if ui.locator("#" + i).is_visible()}


@pytest.mark.parametrize("state", list(SETUP))
def test_each_state_shows_only_its_own_controls(ui, live_server, state):
    """The bug that started it: a player who already has an ID was offered
    Create my player ID and I already have one. Each state shows exactly its own controls."""
    _dialogs(ui)
    SETUP[state](ui, live_server)
    expect(ui.locator("#claim-init")).to_be_visible()
    ui.wait_for_function("() => !document.getElementById('claim-pane').dataset.loading")
    assert _visible(ui) == EXPECT[state], (state, sorted(_visible(ui) ^ EXPECT[state]))


@pytest.mark.parametrize("state", list(SETUP))
def test_one_primary_action_one_way_out_and_remove_last(ui, live_server, state):
    """At most one primary action (exactly one where something asks to be done next), ✕ top right as
    the one way out — no Cancel inside the screen — and Remove last in "On this board", set apart."""
    _dialogs(ui)
    SETUP[state](ui, live_server)
    ui.wait_for_function("() => !document.getElementById('claim-pane').dataset.loading")
    prim = ui.evaluate("""() => [...document.querySelectorAll('#claim-init [data-primary]')]
        .filter(e => e.offsetParent !== null).map(e => e.id)""")
    assert prim == ([PRIMARY[state]] if state in PRIMARY else []), (state, prim)
    x = ui.locator("#claim-close")
    expect(x).to_be_visible()
    assert x.inner_text().strip() == "✕" and x.get_attribute("aria-label") == "Close"
    box = x.bounding_box()
    vw = ui.viewport_size["width"]
    assert box and box["width"] >= 46 and box["height"] >= 46 and box["x"] + box["width"] > vw - 120 and box["y"] < 90
    labels = ui.evaluate("""() => [...document.querySelectorAll('#claim-pane button')]
        .filter(e => e.offsetParent !== null).map(e => e.textContent.trim())""")
    assert "Cancel" not in labels and "Done" not in labels, labels
    rows = ui.evaluate("""() => [...document.querySelectorAll('#claim-board-list > *')]
        .filter(e => e.offsetParent !== null).map(e => e.id)""")
    if state in LAST_ROW:
        assert rows and rows[-1] == LAST_ROW[state], (state, rows)
        last = ui.locator("#" + LAST_ROW[state])
        assert "cl-danger" in (last.get_attribute("class") or "")
    heights = ui.evaluate("""() => [...document.querySelectorAll('#claim-board-list .cl-row')]
        .filter(e => e.offsetParent !== null).map(e => Math.round(e.getBoundingClientRect().height))""")
    assert all(h >= 46 for h in heights) and len(set(heights)) <= 1, heights


def test_more_is_folded_and_holds_restore_and_a_different_id(ui_attached, live_server_attached):
    """"More", folded: Restore history from central and Use a different ID (12 words) — the second
    only while the board-made ID is not backed up (the board takes other words for it then).

    An attached board (/). The default live server is detached, and hides Restore."""
    _state_made(ui_attached, live_server_attached)
    expect(ui_attached.locator("#claim-restore")).to_be_hidden()
    expect(ui_attached.locator("#claim-other")).to_be_hidden()
    ui_attached.locator("#claim-more > summary").click()
    expect(ui_attached.locator("#claim-restore")).to_be_visible()
    expect(ui_attached.locator("#claim-other")).to_have_text("Use a different ID (12 words)")
    ui_attached.locator("#claim-other").click()
    expect(ui_attached.locator("#claim-import")).to_be_visible()


def test_more_holds_restore_and_personal_archive(ui_attached, live_server_attached):
    """More stays folded. Open, it still holds Restore history from central, and Personal archive
    sits after it. This needs an attached board: the default server is detached, which hides Restore."""
    _state_made(ui_attached, live_server_attached)
    ui_attached.wait_for_function("() => !document.getElementById('claim-pane').dataset.loading")
    expect(ui_attached.locator("#claim-archive")).to_be_hidden()
    ui_attached.locator("#claim-more > summary").click()
    expect(ui_attached.locator("#claim-restore")).to_have_text("Restore history from central")
    expect(ui_attached.locator("#claim-archive")).to_have_text("Personal archive")
    order = ui_attached.evaluate(
        """() => [...document.querySelectorAll('#claim-more .cl-list > button')].map(b => b.id)""")
    assert order.index("claim-restore") < order.index("claim-archive"), order


def test_the_way_out_hides_while_the_words_show(ui, live_server):
    """The words are shown once: ✕ (and so Escape) is not offered while they are on the screen."""
    _dialogs(ui)
    _open_player_id(ui, "lywords")
    ui.locator("#claim-backup-show").click()
    if ui.locator("#claim-approve").is_visible():
        ui.locator("#claim-approve-list button").first.click()
    expect(ui.locator("#claim-words")).to_be_visible()
    expect(ui.locator("#claim-close")).to_be_hidden()
    ui.keyboard.press("Escape")
    expect(ui.locator("#claim-words")).to_be_visible()


@pytest.mark.parametrize("size", [{"width": 800, "height": 1280}, {"width": 1280, "height": 800},
                                  {"width": 400, "height": 850}])
def test_nothing_leaves_the_screen_on_the_tablet_or_a_phone(ui, live_server, size):
    """SM-T510 portrait and landscape, and a phone: no card, row or button reaches past the edge."""
    ui.set_viewport_size(size)
    _open_player_id(ui, "lysize%d" % size["width"])
    ui.wait_for_function("() => !document.getElementById('claim-pane').dataset.loading")
    ui.locator("#claim-more > summary").click()
    out = ui.evaluate("""() => [...document.querySelectorAll('#claim-pane .su-head, #claim-pane .su-card, #claim-pane button')]
        .filter(e => e.offsetParent !== null).filter(e => { const r = e.getBoundingClientRect()
          return r.right > innerWidth + 1 || r.left < -1 }).map(e => e.id || e.className)""")
    assert not out, (size, out)


def test_a_board_that_does_not_answer_offers_no_way_in(ui, live_server):
    """Rule: without the board's answer the screen offers nothing to tap but ✕ — before, an
    unanswered status painted the no-ID state and offered Create my player ID."""
    _state_none(ui, live_server)
    ui.click("#claim-close")
    ui.route("**/identity/status*", lambda r: r.fulfill(status=500, content_type="application/json",
                                                         body='{"detail": "x"}'))
    _open_row(ui, "lynone")
    ui.wait_for_function("() => !document.getElementById('claim-pane').dataset.loading")
    assert _visible(ui) == set()
    expect(ui.locator("#claim-restore-msg")).not_to_be_empty()
    expect(ui.locator("#claim-close")).to_be_visible()


def test_the_screen_is_the_page_shell_with_the_cross_outside_the_scroller(ui, live_server):
    """The Player ID screen: an opaque page, one scroller, the title in the head
    row, and ✕ outside the part that scrolls, on a tablet and on a phone."""
    _state_made(ui, live_server)
    for size in ({"width": 1280, "height": 800}, {"width": 400, "height": 850}):
        ui.set_viewport_size(size)
        assert ui.locator("#claim-pane .pg-body").count() == 1
        assert ui.locator("#claim-pane .su-head .su-title").count() == 1
        assert ui.locator("#claim-pane .su-head #claim-close").count() == 1
        bg = ui.evaluate("() => getComputedStyle(document.getElementById('claim-pane')).backgroundColor")
        assert not bg.startswith("rgba") or bg.endswith(", 1)"), bg
        in_scroller = ui.evaluate("""() => { let e = document.getElementById('claim-close').parentElement
            for (; e && e !== document.body; e = e.parentElement) {
              const o = getComputedStyle(e).overflowY
              if (o === 'auto' || o === 'scroll') return true
            } return false }""")
        assert not in_scroller


def test_in_players_the_id_button_is_the_way_to_the_screen_and_the_name_stays_the_pick(ui, live_server):
    """in Players a tap on the NAME picks the player (the quick pick, unchanged);
    the button beside it opens their Player ID screen and says so — a drawn chevron and its label, in
    every state that opens the screen (ID ✓, Back up ID, Save ID, a closed name)."""
    _dialogs(ui)
    from trainer.tests.ui.test_setup_roster import _ensure_plain_players, _ensure_players
    _ensure_players(ui, ["lyaffmade"])
    _ensure_plain_players(ui, ["lyaffplain"])
    words, _i = generate()
    assert ui.request.post(live_server + "/identity/import", data={"player": "lyaffshut", "words": words}).ok
    assert ui.request.post(live_server + "/identity/forget", data={"player": "lyaffshut"}).ok
    _reload(ui)
    ui.click("#user-chip")
    for name, cls in (("lyaffmade", ".roster-id"), ("lyaffplain", ".roster-id"), ("lyaffshut", ".roster-closed-id")):
        el = ui.locator("#user-list .roster-row[data-name='%s'] %s" % (name, cls))
        expect(el).to_have_class(re.compile(r"\broster-open-id\b"))
        assert el.get_attribute("aria-label").endswith("%s’s Player ID" % name)
        assert ui.evaluate("e => getComputedStyle(e, '::after').content", el.element_handle()) not in ("none", "normal", "")
    ui.locator("#user-list .roster-row[data-name='lyaffmade'] .roster-id").click()
    expect(ui.locator("#claim-who")).to_have_text("lyaffmade")
    ui.click("#claim-close")
    ui.locator("#user-list .roster-row[data-name='lyaffplain'] .roster-name").click()
    expect(ui.locator("#claim-pane")).to_be_hidden()
    expect(ui.locator("#name")).to_have_value("lyaffplain")
