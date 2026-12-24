"""A failed roster/identity call must be SAID. Both used to be try{}catch(e){} with no r.ok
check: a failed add showed "✓ ready", and a failed /identity/forget dropped the name while the
key stayed on the board — the opposite of what the confirm dialog promised."""
from playwright.sync_api import expect


def _fail(route):
    if route.request.method == "POST":
        route.fulfill(status=500, content_type="application/json", body='{"detail":"disk full"}')
    else:
        route.continue_()


def test_a_failed_add_does_not_say_ready(ui):
    ui.route("**/roster", _fail)
    ui.click("#user-chip")
    ui.fill("#user-add", "Annabel")
    ui.click("#user-add-go")
    expect(ui.locator("#user-msg")).to_contain_text("could not add Annabel")
    expect(ui.locator("#user-msg")).not_to_contain_text("ready")


def test_a_failed_forget_removes_nothing(ui):
    # a player whose ✕ deletes a key: not a board-made ID, whose ✕ keeps it
    from trainer.tests.conftest import LIVE_APPS
    LIVE_APPS[ui.evaluate("location.origin")].state.ctx.bindings.mark_open(["bertram"])
    ui.click("#user-chip")
    ui.fill("#user-add", "Bertram")
    ui.click("#user-add-go")
    expect(ui.locator("#user-msg")).to_contain_text("added")        # the add succeeded
    ui.route("**/identity/forget", _fail)
    ui.on("dialog", lambda d: d.accept())
    row = ui.locator("#user-list > div").filter(has_text="Bertram")   # entered capitals stay
    row.locator(".roster-rm").click()
    expect(ui.locator("#user-msg")).to_contain_text("nothing removed")
    expect(ui.locator("#user-list")).to_contain_text("Bertram")
