"""Smoke test proving the browser harness reaches a real trainer server."""
from playwright.sync_api import expect


def test_start_screen_is_visible(ui):
    expect(ui.locator("#start")).to_be_visible()
    expect(ui.locator("#modes")).to_be_visible()
