"""Every game mode must start and put a live board on screen. 15 modes is where
silent feature loss hides during a refactor.

Standing rule: HTTP, DOM ids, user-visible text only — never app globals.
Mode tiles use display labels (not data-mode); match501 is folded into the 501
setup ("make it a 501 match" with 2 players).
"""
import pytest
from playwright.sync_api import expect

from trainer.games.registry import modes as registry_modes
from trainer.tests.ui.setup_helpers import fill_slot
from trainer.tests.ui.test_setup_roster import _ensure_players as _add_players

# Authoritative list at runtime — re-query, don't trust a hard-coded copy.
MODES = list(registry_modes())

# Tile label shown on the start screen (BOARD_LABELS / LABELS in index.html).
# match501 has no tile — started via 501 setup (see start_mode).
TILE_LABEL = {
    "count_up": "Count-Up",
    "around_the_clock": "Around the Clock",
    "bobs_27": "Bob's 27",
    "shanghai": "Shanghai",
    "x01": "501 · double-out",
    "hs3": "High Score 3",
    "treble20": "Treble 20",
    "group_builder": "Group Builder",
    "jdc": "JDC Challenge",
    "checkout": "Checkout 121",
    "finishing50": "Finishing 50",
    "around_the_world": "Around the World",
    "checkout_routes": "Checkout Routes",
    "bermuda": "Bermuda Triangle",
    "cricket": "Cricket",
    "treble20_until": "Treble 20 · until",
}


def _ensure_players(page, names):
    """Create named players via the user manager — the one helper, which waits for each Add's row
    before ✕ (test_setup_roster._ensure_players)."""
    _add_players(page, names)


def _start_overlay_gone(page):
    page.wait_for_selector("#board-svg", state="visible", timeout=10_000)
    page.wait_for_function(
        "() => getComputedStyle(document.getElementById('start')).display === 'none'",
        timeout=10_000,
    )


def _ensure_signed_in(page, names):
    """Ranked match501 requires claimed identities (setup blocks otherwise).
    /identity/new mints a local keypair and marks the name claimed on this rig. From the second
    ID on, the board waits for a resident's tap: the first resident approves."""
    for name in names:
        page.evaluate(
            """async (name) => {
                const r = await fetch('/identity/new', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({player: name}),
                });
                const b = await r.json().catch(() => ({}));
                if (b.code === 'resident_approval') {
                    await fetch('/identity/approve', {
                        method: 'POST',
                        headers: {'Content-Type': 'application/json'},
                        body: JSON.stringify({pending_id: b.pending_id, approver: b.residents[0].npub}),
                    });
                }
            }""",
            name,
        )


def start_mode(page, mode: str):
    """Open the mode's setup pane and start. match501 uses the 501 match path."""
    if mode == "match501":
        _ensure_players(page, ["alice", "bob"])
        _ensure_signed_in(page, ["alice", "bob"])
        page.locator("#modes button").filter(has_text=TILE_LABEL["x01"]).first.click()
        page.wait_for_selector("#setup-pane", state="visible")
        # 2 players → match checkbox appears
        page.locator(".setup-n[data-n='2']").click()
        # Names first: Ranked only exists between signed-in players, so the switch is locked
        # (and reads off) until the board has confirmed both — then it is on by default.
        fill_slot(page, 0, "alice")
        fill_slot(page, 1, "bob")
        cb = page.locator("#setup-ranked")          # the Ranked switch (a real checkbox)
        expect(cb).to_be_enabled()
        if not cb.is_checked():
            cb.check()
        # Ranked defaults to bulloff_nearest; pick Random so layout helpers enter leg 1 directly.
        page.locator("[data-opt='starter'] button[data-v='random']").click()
        page.click("#setup-start")
        _start_overlay_gone(page)
        return

    label = TILE_LABEL[mode]
    _ensure_players(page, ["chartest"])
    # Cricket defaults to 2 players in showSetup — needs a second name.
    if mode == "cricket":
        _ensure_players(page, ["chartest", "partner"])

    page.locator("#modes button").filter(has_text=label).first.click()
    page.wait_for_selector("#setup-pane", state="visible")

    if mode == "cricket":
        fill_slot(page, 0, "chartest")
        fill_slot(page, 1, "partner")
    else:
        # Solo modes: slot-0 is prefilled from #name after user create.
        slot0 = page.locator("#slot-0")
        if slot0.count() and not (slot0.input_value() or "").strip():
            slot0.fill("chartest")

    page.click("#setup-start")
    _start_overlay_gone(page)


# Party modes live on the Play shelf only (HIDDEN from Trainer home tiles).
PARTY_MODES = {"party501", "gotcha", "killer", "tictactoe", "golf", "pin_sniper", "beat_score", "scram"}
TILE_MODES = [m for m in MODES if m not in PARTY_MODES]


def test_registry_has_twenty_five_modes():
    """Sanity: the suite's parametrize list matches the server registry size (22 with
    golf and pin_sniper; 24 with beat_score and scram; 25 with Party 501)."""
    assert len(MODES) == 25, MODES
    assert "party501" in MODES
    assert {"beat_score", "scram"} <= set(MODES)
    assert {"golf", "pin_sniper"} <= set(MODES)
    assert "match501" in MODES and "x01" in MODES
    assert PARTY_MODES <= set(MODES)


@pytest.mark.parametrize("mode", TILE_MODES)
def test_mode_starts_and_shows_a_board(ui, mode):
    start_mode(ui, mode)
    expect(ui.locator("#board-svg")).to_be_visible()
    # Start screen must leave the way once a game is live.
    assert ui.evaluate(
        "() => getComputedStyle(document.getElementById('start')).display"
    ) == "none"


def test_cricket_active_row_wears_the_501_ring_and_others_dim(ui):
    """"the same highlight as around the score of the active
    player in 501" — a green ring around the WHOLE active row (tr.cr-on), and the
    inactive players' colors translucent (asked as "33% transparent", tuned live to
    45% alpha + a 2px ring: "still too low on transparency. the highlight is too
    thick"). Alpha on the background only (never a row filter), so the ✕ marks keep
    full ink — the legibility rule survives. Bottom corners of the table
    sit square (top-only radius)."""
    start_mode(ui, "cricket")
    ui.wait_for_selector("#match-board .cr", state="visible")
    box = ui.evaluate("""() => {
      const rows = [...document.querySelectorAll('#match-board .cr tbody tr')];
      const on = rows.filter(r => r.classList.contains('cr-on'));
      const off = rows.filter(r => !r.classList.contains('cr-on'));
      const bg = r => getComputedStyle(r.querySelector('.cr-name')).backgroundColor;
      const wrap = getComputedStyle(document.querySelector('#match-board .cr-wrap'));
      return {n: rows.length, non: on.length,
              ow: on.length ? getComputedStyle(on[0]).outlineWidth : '',
              activeBg: on.length ? bg(on[0]) : '', idleBg: off.length ? bg(off[0]) : '',
              radii: [wrap.borderTopLeftRadius, wrap.borderBottomLeftRadius,
                      wrap.borderBottomRightRadius]};
    }""")
    assert box["n"] >= 2 and box["non"] == 1, "exactly one active row: %s" % box
    assert box["ow"] == "2px", "active row has no 501-style ring: %s" % box
    # chartest (slot 0, active) keeps the full palette color; partner (slot 1) at 45% alpha.
    assert box["activeBg"] == "rgb(255, 82, 0)", box
    assert box["idleBg"] == "rgba(128, 255, 0, 0.45)", box
    assert box["radii"][0] != "0px", "table lost its top rounding: %s" % box
    assert box["radii"][1] == "0px" and box["radii"][2] == "0px", (
        "bottom corners must be square: %s" % box)
