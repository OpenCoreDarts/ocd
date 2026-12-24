"""A button is held busy only by a write IT started (lib/press; CI).

The press guard swallows a second press of a button "whose write is under way". It used to count
EVERY write on the page as that button's: Players' ✕, pressed while an Add was still posting,
stayed held for as long as any write was in flight, and the next Add (a new write before the old
one settled) kept it held. The ✕ of the NEXT visit was then swallowed and the Players screen stayed
over the start screen — test-trainer-ui-browser failed on a loaded runner in tests that add two or
three players (`_ensure_players`), and a player tapping ✕ quickly after Add saw nothing happen.

Deterministic here: the board answers Add slowly, so it is still in flight at both ✕.
"""
import re

from playwright.sync_api import expect


def test_close_while_an_add_is_still_posting_closes_the_players_screen_every_time(ui):
    def slow(route):
        if route.request.method == "POST":
            ui.wait_for_timeout(2500)                # the board takes its time to add
        route.continue_()
    ui.route(re.compile(r".*/roster$"), slow)
    chip, pane = ui.locator("#user-chip"), ui.locator("#user-pane")

    chip.click()
    expect(pane).to_be_visible()
    expect(chip).not_to_have_attribute("aria-busy", "true")      # the chip's own press is over
    ui.fill("#user-add", "pkann")
    ui.click("#user-add-go", no_wait_after=True)
    ui.click("#user-close", no_wait_after=True)                  # while that Add is still posting
    expect(pane).to_be_hidden(timeout=1000)

    chip.click()                                                 # the next visit, Add still posting
    expect(pane).to_be_visible()
    ui.click("#user-close", no_wait_after=True)
    expect(pane).to_be_hidden(timeout=1000)                      # before: ✕ swallowed, pane stays up
    ui.unroute_all(behavior="wait")                              # let the slow Add answer before teardown
