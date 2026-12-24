

# --- links into the running mode -------------------------------------------------
# The switch page is the one thing always reachable on the board, so it is where you go looking for
# whichever UI is up. Both targets are on the SAME host as this page, just a different port.

def _ui():
    from pathlib import Path
    return (Path(__file__).resolve().parents[1] / "switch_ui.html").read_text()


def test_each_mode_has_a_link_into_its_ui():
    s = _ui()
    assert 'id="open-autodarts"' in s and 'id="open-trainer"' in s
    assert "3180" in s, "autodarts board manager port"
    assert "8788" in s, "the board's port"
    assert "s.trainer_port" in s


def test_the_link_follows_the_browser_s_own_host():
    """Hardcoding an address breaks for whoever is on another network. The board answered THIS
    request, so its hostname is the one that works."""
    s = _ui()
    assert "location.hostname" in s
    assert "192.168." not in s, "no hardcoded address may appear"


def test_a_link_shows_only_for_the_mode_that_is_RUNNING():
    """Offering to open a UI that is not up is worse than offering nothing — it looks broken."""
    s = _ui()
    assert "showOpen('autodarts', auto" in s
    assert "showOpen('trainer',   trainer" in s
    assert "a.open.shown" in s and "a.open {" in s.replace("\n", " ") or "a.open {" in s


def test_the_mode_buttons_are_still_buttons_not_links():
    """The big button switches the board. If a mis-tap navigated away instead of switching, the
    failure would be worse than an extra tap target — so the link is deliberately separate."""
    s = _ui()
    assert '<button class="mode" id="btn-autodarts"' in s
    assert '<button class="mode" id="btn-trainer"' in s


def test_a_pin_answer_asks_for_the_pin_and_retries_with_it():
    """A PIN board's power answer is admin_pin, wrong_pin or wait. The page then shows a small
    PIN field and a retry, in the board's own words. An open board never takes this path."""
    s = _ui()
    assert "This board has a PIN. Enter it to turn the board off." in s
    assert "This board has a PIN. Enter it to restart the board." in s
    assert "Wrong PIN. Try again." in s
    assert "Wrong PIN. Try again in 1 minute." in s
    assert "Wrong PIN. Try again in " in s and " seconds." in s
    assert 'id="power-pin"' in s and 'id="power-pin-input"' in s and 'id="power-pin-retry"' in s
    assert "admin_pin" in s and "wrong_pin" in s and "=== 'wait'" in s
    assert "A PIN is 4 to 6 digits." in s
    assert "pin" in s and "/api/power" in s
    assert "This board has a PIN. Enter it to switch modes." in s
    assert "This board has a PIN. Enter it to change the cameras." not in s
    assert "/api/cameras" in s
