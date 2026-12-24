"""The setup pane must let you SWAP the player, not just confirm the current one.

With 1 player the picker offered nothing but the name
already in the box. Cause: slot 0 is prefilled from #name and the only picker was
`<input list="roster-dl">` — a datalist filters its own suggestions by the input's
current value, so a prefilled slot suggests exactly one name (itself). Slot 1 is
born empty, which is why 2 players "worked".

Standing rule: DOM ids and user-visible text only — never app globals.
"""
from playwright.sync_api import expect

from trainer.tests.ui.setup_helpers import open_slot


def _ensure_players(page, names):
    """Create players via the user manager. The LAST one becomes the default (#name).

    Each Add's row is waited for before ✕: Add is held busy until ITS post is answered
    (lib/press), so the next visit's Add pressed while a slow post is still under way is a
    double tap and posts nothing — on a loaded runner the next player was silently missing."""
    for name in names:
        page.click("#user-chip")
        page.wait_for_selector("#user-pane", state="visible")
        page.fill("#user-add", name)
        page.click("#user-add-go")
        expect(page.locator('#user-list .roster-row[data-name="%s"]' % name)).to_be_visible()
        page.click("#user-close")


def _ensure_plain_players(page, names):
    """Players WITHOUT a Player ID. Every player added now gets one; the
    board leaves a name plain when its history holds IDs it could not tell apart (an OPEN name in
    bindings.json) — set that up in-process, then add them the usual way."""
    from trainer.tests.conftest import LIVE_APPS
    app = LIVE_APPS[page.evaluate("location.origin")]
    app.state.ctx.bindings.mark_open(names)
    _ensure_players(page, names)


def _open_solo_setup(page):
    page.locator("#modes button").filter(has_text="Count-Up").first.click()
    page.wait_for_selector("#setup-pane", state="visible")


def test_solo_setup_can_switch_to_another_roster_player(ui):
    """1 player, prefilled slot, no way to pick anyone else."""
    _ensure_players(ui, ["rosteralice", "rosterbob"])
    _open_solo_setup(ui)

    # Precondition: slot 0 holds the current player, so the datalist alone is useless here.
    expect(ui.locator("#slot-0")).to_have_value("rosterbob")
    # Home rework: a named slot is the compact row; Change opens the
    # roster — the July case is still one tap away, never a dead end.
    expect(ui.locator("#setup-roster")).to_be_hidden()
    open_slot(ui, 0)

    chip = ui.locator("#setup-roster button", has_text="rosteralice")
    expect(chip).to_be_visible()
    chip.click()
    expect(ui.locator("#slot-0")).to_have_value("rosteralice")
    expect(ui.locator('[data-change="0"]')).to_be_visible()   # back to the compact row


def test_roster_chip_fills_the_slot_you_last_touched(ui):
    """With more slots the chips must target the focused one, not always slot 0."""
    _ensure_players(ui, ["rosteralice", "rosterbob"])
    _open_solo_setup(ui)
    ui.locator(".setup-n[data-n='2']").click()

    ui.locator("#slot-1").click()                      # focus slot 1
    ui.locator("#setup-roster button", has_text="rosteralice").click()

    expect(ui.locator("#slot-1")).to_have_value("rosteralice")
    expect(ui.locator("#slot-0")).to_have_value("rosterbob")   # untouched


def test_a_name_already_used_in_another_slot_cannot_be_picked_twice(ui):
    """Two slots with one name is rejected at start — don't offer the dead end."""
    _ensure_players(ui, ["rosteralice", "rosterbob"])
    _open_solo_setup(ui)
    ui.locator(".setup-n[data-n='2']").click()

    ui.locator("#slot-1").click()
    # taken by slot 0: the chip is disabled, so there is nothing to tap
    expect(ui.locator("#setup-roster button", has_text="rosterbob")).to_be_disabled()

    expect(ui.locator("#slot-1")).to_have_value("")


def test_two_players_aim_the_chips_at_the_empty_slot(ui):
    """after "2", the chips still aimed at slot 0 — the home's player, now a
    compact row — and a tap replaced that player unseen."""
    _ensure_players(ui, ["rosteralice", "rosterbob"])
    _open_solo_setup(ui)
    ui.locator(".setup-n[data-n='2']").click()
    ui.locator("#setup-roster button", has_text="rosteralice").click()
    expect(ui.locator("#slot-1")).to_have_value("rosteralice")
    expect(ui.locator("#slot-0")).to_have_value("rosterbob")


def test_a_new_setup_starts_from_the_home_player(ui):
    """a name typed in the previous setup came back as "the player from
    home"; Start would have used it."""
    _ensure_players(ui, ["rosteralice", "rosterbob"])
    _open_solo_setup(ui)
    open_slot(ui, 0)
    ui.fill("#slot-0", "someoneelse")
    ui.click("#setup-cancel")
    _open_solo_setup(ui)
    expect(ui.locator("#slot-0")).to_have_value("rosterbob")
    expect(ui.locator(".su-from")).to_be_visible()
