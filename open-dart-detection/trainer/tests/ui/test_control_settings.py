"""Settings shows which controller the board is linked to, with Unlink (control API).

Drive ids and visible text only. Settings open from the leaderboard gear.
"""
from urllib.parse import urlparse

from playwright.sync_api import expect


def _hello(response) -> bool:
    return response.request.method == "GET" and urlparse(response.url).path == "/api/control/v1/hello"


def _open(page):
    # the start screen's Settings button (the Group ⚙ opens a Player ID screen)
    if page.locator("#user-pane").is_visible():
        page.click("#user-close")
    with page.expect_response(_hello):
        page.click("#start-settings")
    expect(page.locator("#settings-pane")).to_be_visible()


def test_not_linked_then_linked_then_unlinked_at_the_board(ui):
    _open(ui)
    expect(ui.locator("#control-line")).to_have_text("Not linked")
    expect(ui.locator("#control-unlink")).to_be_hidden()
    r = ui.request.post(ui.url.split("#")[0].rstrip("/") + "/api/control/v1/link",
                        data={"controller_name": "Club app", "controller_kind": "club"})
    assert r.ok
    ui.reload()
    _open(ui)
    expect(ui.locator("#control-line")).to_contain_text("Controlled by: Club app")
    ui.locator("#control-unlink").click()
    expect(ui.locator("#control-line")).to_have_text("Not linked")


def test_the_takeover_switch_is_gone_the_link_arms_it(ui):
    _open(ui)
    expect(ui.locator("#set-takeover")).to_be_hidden()
