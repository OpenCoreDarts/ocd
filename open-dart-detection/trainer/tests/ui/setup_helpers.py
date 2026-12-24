"""Shared setup-pane steps for the browser tests.

Since the home rework a named player slot is a compact row
"colour · name · from home · ID · Change"; its name field is in the page but hidden. A test
changes a player the way a person does: Change, then type.
"""


def open_slot(page, i: int) -> None:
    """Press Change on slot `i` when it is the compact row; no-op when it is already open."""
    ch = page.locator('[data-change="%d"]' % i)
    if ch.count() and ch.is_visible():
        ch.click()


def fill_slot(page, i: int, name: str) -> None:
    open_slot(page, i)
    page.fill("#slot-%d" % i, name)
