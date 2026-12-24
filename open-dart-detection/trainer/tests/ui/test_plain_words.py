"""Plain words on a player's screens.

A player reads what the board does, never how it is built: no key format (npub…, nsec…), no
"registry", no package name, no build stamp ("fe 0.11.104 · server ?"), no folder
path, and no bare "mm" ("closest mm wins", "tightest grouping (mm)") — a measurement says its number
("12 mm"); the camera and calibration screens keep their measuring words. The
Player ID shows as "ID ✓" with Copy; a detail that helps a report may sit behind a closed "Details"
disclosure, which is not on the screen until it is opened.

Measured on the rendered text (what is drawn, so a closed disclosure does not count) of every pane a
player reads outside the game panel, in portrait.

Standing rule: HTTP, DOM ids and user-visible text only.
"""
import re

import pytest

from trainer.tests.ui.pane_tour import PANES, PORTRAIT, open_pane

INTERNAL = [
    (r"\bnpub1", "a key format"), (r"\bnsec1", "a key format"), (r"registry", "the model registry"),
    (r"dart-room-bridge", "a package name"), (r"\badd-on\b", "a package"), (r"\bfe \d", "a build stamp"),
    (r"server \?", "a build stamp"), (r"/mnt/|/var/|/home/", "a folder path"),
]
MM = (r"(?<![\d.])(?<![\d.] )\bmm\b", "a bare unit: a measurement says its number (12 mm)")
MEASURING = {"cameras", "calibration", "orientation"}


@pytest.mark.parametrize("pane", sorted(PANES))
def test_no_internal_word_on_a_players_screen(ui, pane):
    roots = open_pane(ui, pane, PORTRAIT)
    text = ui.evaluate("(roots) => roots.flatMap(s => [...document.querySelectorAll(s)])"
                       ".map(e => e.innerText).join('\\n')", roots)
    if pane.startswith("player-id"):   # the screen and its steps share its head
        # the one exception: the Player ID screen's head shows the
        # short form of the ID under "ID ✓" — never the full key, never anything else of the kind
        head = ui.evaluate("() => document.getElementById('claim-npub-short')?.innerText || ''")
        assert not re.search(r"npub1[0-9a-z]{20,}", head), head
        text = text.replace(head, "") if head else text
    words = INTERNAL + ([] if pane in MEASURING else [MM])
    found = ["%s (%s): …%s…" % (m.group(0), why, text[max(0, m.start() - 30):m.end() + 30].replace("\n", " "))
             for pat, why in words for m in re.finditer(pat, text)]
    assert not found, "%s says internal words: %s" % (pane, found)


def test_the_player_id_reads_id_ok_and_copy_still_copies_the_whole_key(ui, context):
    """The head says "ID ✓"; Copy puts the full key on the clipboard.
    Beside it the short form of the ID, npub1 + a few characters … a few characters — never the full key."""
    from playwright.sync_api import expect
    if "player-id" not in PANES:
        pytest.skip("identity is not available here")
    context.grant_permissions(["clipboard-read", "clipboard-write"])
    open_pane(ui, "player-id", PORTRAIT)
    head = ui.locator("#claim-linked")
    expect(head).to_be_visible()
    expect(head).to_contain_text("ID ✓")
    short = re.search(r"npub1[0-9a-z]{4,8}…[0-9a-z]{4,8}", head.inner_text())
    assert short, "the short form of the ID shows beside ID ✓: %r" % head.inner_text()
    assert not re.search(r"npub1[0-9a-z]{20,}", head.inner_text()), "never the full key on the screen"
    ui.click("#claim-npub-copy")
    copied = ui.evaluate("() => navigator.clipboard.readText()")
    assert re.fullmatch(r"npub1[0-9a-z]{58}", copied or ""), copied
    head_s = short.group(0)
    assert copied.startswith(head_s.split("…")[0]) and copied.endswith(head_s.split("…")[1]), (head_s, copied)
