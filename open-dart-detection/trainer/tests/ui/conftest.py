"""Playwright fixtures for the trainer UI characterization suite.

These tests are the safety net for the module split: they assert USER-VISIBLE
BEHAVIOUR and stable element ids only — never JS source strings — so they must
pass unchanged before and after the refactor.

Standing rule: no test may reference an app global or a JS source string.
Drive HTTP endpoints, DOM ids, and user-visible text only. That property is why
the suite can prove a type=module / ESM split did not change behaviour.
"""
import pytest


@pytest.fixture
def ui(live_server, page):
    """A browser page on the app, start screen up."""
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(live_server, wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="visible", timeout=10_000)
    return page


@pytest.fixture
def can_send(page):
    """The board says a report can leave it. The boards of these fixtures are offline, and an offline
    board shows a card in place of the form; use this where a test is about the form or its picture."""
    page.route("**/feedback/connected", lambda r: r.fulfill(json={"connected": True}))


@pytest.fixture
def ui_auto(live_server_auto, page):
    """`ui` against an auto-commit rig (AUTO=true, no batch review)."""
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(live_server_auto, wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="visible", timeout=10_000)
    return page


@pytest.fixture
def ui_manual(live_server_manual, page):
    """`ui` against a manual-mode rig (AUTO=false, no batch review)."""
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(live_server_manual, wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="visible", timeout=10_000)
    return page


@pytest.fixture
def ui_attached(live_server_attached, page):
    """`ui` against a board whose stats server is set, so Restore is offered (/)."""
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(live_server_attached, wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="visible", timeout=10_000)
    return page
