"""Player ID nudges: the result's "Keep this one" card after a strong game,
"Not now" for a week on the board, the explainer first on the Player ID screen and behind the
roster's "?", and the one-time paper check for a key on this board.

Standing rule: HTTP, DOM ids, user-visible text only — never app globals.
"""
from playwright.sync_api import expect

from trainer.identity import generate
from trainer.tests.ui.test_player_id_screen import _open_player_id
from trainer.tests.ui.test_summary import _base, _mm, _open_recap, _post

TITLE = "Your Player ID: your darts, yours forever."
# The old card said "Keep this one: save your Player ID (30 s)"; every player gets an ID, so the
# card asks for its backup.
HEAD = "Keep this one: back up your Player ID (30 s)"


def _checkout_170(page, player, *others):
    """A 170 straight-out game finished in one visit: T20 T20 Bull, a 170 checkout. The first
    player throws it; `others` never get a turn."""
    _post(page, "/game/new", {"mode": "x01", "player": player,
                              "config": {"players": [player, *others], "start": 170, "double_out": False,
                                         "catch_up": False}})
    for score in ("T20", "T20", "BULL"):
        _post(page, "/review/add", {"contact_mm": _mm(score)})
    _post(page, "/visit/commit", {})


def _weak_count_up(page, player):
    _post(page, "/game/new", {"mode": "count_up", "player": player,
                              "config": {"players": [player], "rounds": 1}})
    for _ in range(3):
        _post(page, "/review/add", {"contact_mm": _mm("S1")})
    _post(page, "/visit/commit", {})


def test_a_strong_game_asks_to_keep_it_and_save_id_opens_that_players_id_screen(ui):
    _checkout_170(ui, "keeper")
    _open_recap(ui)
    card = ui.locator("#summary-id-nudge")
    expect(card).to_be_visible(timeout=10_000)
    expect(ui.locator("#summary-id-nudge-why")).to_have_text("170 checkout.")
    expect(ui.locator("#summary-id-nudge-head")).to_have_text(HEAD)
    expect(ui.locator("#summary-id-nudge-save")).to_have_text("Back up ID")
    expect(ui.locator("#summary-id-nudge-later")).to_have_text("Not now")
    # one card at most: the older Save ID line stays away
    expect(ui.locator("#summary-play-nudge")).to_be_hidden()
    ui.click("#summary-id-nudge-save")
    expect(ui.locator("#claim-pane")).to_be_visible()
    expect(ui.locator("#summary-pane")).to_be_hidden()
    expect(ui.locator("#claim-who")).to_have_text("keeper")
    # keeper's ID was made when the game started: the screen offers its backup
    expect(ui.locator("#claim-backup")).to_be_visible()
    expect(ui.locator("#claim-backup-show")).to_have_text("Show my 12 words")
    # Cancel returns to the result
    ui.click("#claim-close")
    expect(ui.locator("#summary-pane")).to_be_visible()


def test_not_now_counts_on_the_board_for_every_tablet(ui, context):
    _checkout_170(ui, "later")
    _open_recap(ui)
    expect(ui.locator("#summary-id-nudge")).to_be_visible(timeout=10_000)
    with ui.expect_response(lambda r: r.url.endswith("/identity/nudge")) as resp:
        ui.click("#summary-id-nudge-later")
    assert resp.value.ok
    expect(ui.locator("#summary-id-nudge")).to_be_hidden()
    st = ui.request.get(_base(ui) + "/identity/status?player=later").json()
    assert st["nudge_snoozed"] is True
    # another tablet on the same board, the same result: no card
    other = context.new_page()
    other.set_viewport_size({"width": 1280, "height": 800})
    other.goto(_base(ui), wait_until="domcontentloaded")
    other.wait_for_function(
        "() => getComputedStyle(document.getElementById('start')).display === 'none'", timeout=10_000)
    expect(other.locator("#results")).to_be_visible(timeout=10_000)
    with other.expect_response(lambda r: "/identity/status?player=later" in r.url):
        other.locator("#results").click()
    expect(other.locator("#summary-hero")).to_be_visible(timeout=10_000)
    other.wait_for_timeout(200)
    expect(other.locator("#summary-id-nudge")).to_be_hidden()


def test_a_player_with_an_id_or_a_weak_game_gets_no_card(ui):
    words, _ident = generate()
    _post(ui, "/identity/import", {"player": "hasid", "words": words})
    _checkout_170(ui, "hasid")
    ui.reload(wait_until="domcontentloaded")
    expect(ui.locator("#results")).to_be_visible(timeout=10_000)
    with ui.expect_response(lambda r: "/identity/status?player=hasid" in r.url):
        ui.locator("#results").click()
    expect(ui.locator("#summary-hero")).to_be_visible(timeout=10_000)
    ui.wait_for_timeout(200)
    expect(ui.locator("#summary-id-nudge")).to_be_hidden()
    ui.click("#summary-close")
    _weak_count_up(ui, "weakling")
    _open_recap(ui)
    expect(ui.locator("#summary-hero")).to_be_visible(timeout=10_000)
    ui.wait_for_timeout(500)
    expect(ui.locator("#summary-id-nudge")).to_be_hidden()


def test_the_player_id_screen_opens_with_the_explainer(ui):
    _open_player_id(ui, "explain", plain=True)     # the explainer is for a player without an ID
    intro = ui.locator("#claim-intro")
    expect(intro).to_be_visible()
    expect(intro.locator(".id-explainer-title")).to_have_text(TITLE)
    points = intro.locator("li")
    expect(points).to_have_count(4)
    expect(points.nth(1)).to_have_text(
        'Play on another board as yourself: scan the code, and your games count for you, not for "Guest".')
    # before anything technical: the explainer comes ahead of Create and the 12-words entry
    assert intro.evaluate("el => !!(el.compareDocumentPosition(document.getElementById('claim-new')) & 4)")
    box = intro.bounding_box()
    assert box and box["y"] < ui.locator("#claim-new").bounding_box()["y"]


def test_the_roster_question_mark_opens_the_explainer_in_the_row(ui):
    from trainer.tests.ui.test_setup_roster import _ensure_players
    _ensure_players(ui, ["asker"])
    ui.click("#user-chip")
    ui.wait_for_selector("#user-pane", state="visible")
    row = ui.locator("#user-list .roster-row").filter(has_text="asker").first
    help_btn = row.locator(".roster-id-help")
    expect(help_btn).to_have_text("?")
    expect(help_btn).to_have_attribute("aria-label", "What is a Player ID?")
    box = row.locator(".roster-id-explainer")
    expect(box).to_be_hidden()
    help_btn.click()
    expect(box).to_be_visible()
    expect(box).to_contain_text(TITLE)
    expect(box.locator("li")).to_have_count(4)
    expect(ui.locator("#claim-pane")).to_be_hidden()        # one tap, in place: no screen opens
    help_btn.click()
    expect(box).to_be_hidden()
    # a player with an ID has no "?"
    words, _ident = generate()
    _post(ui, "/identity/import", {"player": "asker", "words": words})
    ui.click("#user-close")
    ui.click("#user-chip")
    row = ui.locator("#user-list .roster-row").filter(has_text="asker").first
    expect(row.locator(".roster-id")).to_have_text("ID ✓")
    expect(row.locator(".roster-id-help")).to_have_count(0)


def test_a_key_on_this_board_is_asked_about_the_paper_once(ui):
    words, _ident = generate()
    _post(ui, "/identity/import", {"player": "paper", "words": words})
    _open_player_id(ui, "paper")
    check = ui.locator("#claim-words-check")
    expect(check).to_be_visible()
    expect(ui.locator("#claim-intro")).to_be_hidden()          # the explainer is for a player without an ID
    expect(ui.locator("#claim-words-ask")).to_have_text("Do you still have your 12 words on paper?")
    expect(ui.locator("#claim-words-yes")).to_have_text("Yes")
    with ui.expect_response(lambda r: r.url.endswith("/identity/nudge")):
        ui.click("#claim-words-help")
    how = ui.locator("#claim-words-how")
    expect(how).to_be_visible()
    expect(how).to_contain_text("This board keeps your key, not your 12 words")
    expect(how).to_contain_text("Settings → Backup")
    expect(how).to_contain_text("Export now also takes this board's key and the player keys")
    # the words it names are the board's own controls
    expect(ui.locator("label").filter(has_text="Export now also takes this board's key and the player keys")).to_have_count(1)
    expect(ui.locator("#backup-export")).to_have_text("Export now")
    ui.click("#claim-close")
    expect(ui.locator("#user-pane")).to_be_visible()             # back to Players
    ui.locator("#user-list > div").filter(has_text="paper").first.locator(".roster-id").click()
    expect(ui.locator("#claim-linked")).to_be_visible()
    expect(check).to_be_hidden()


def test_yes_is_remembered_too(ui):
    words, _ident = generate()
    _post(ui, "/identity/import", {"player": "paperyes", "words": words})
    _open_player_id(ui, "paperyes")
    expect(ui.locator("#claim-words-check")).to_be_visible()
    with ui.expect_response(lambda r: r.url.endswith("/identity/nudge")):
        ui.click("#claim-words-yes")
    expect(ui.locator("#claim-words-check")).to_be_hidden()
    st = ui.request.get(_base(ui) + "/identity/status?player=paperyes").json()
    assert st["words_checked"] is True


def _open_recap_from_play(page, player):
    """Reload as the Play tab (the result's Save ID line is Play's), open the result, and wait for
    the board's answer about the player's ID: a card that is not there has had its chance."""
    page.evaluate("() => localStorage.setItem('ocd-view', 'play')")
    page.reload(wait_until="domcontentloaded")
    results = page.locator("#results")
    expect(results).to_be_visible(timeout=10_000)
    with page.expect_response(lambda r: ("/identity/status?player=" + player) in r.url):
        results.click()
    expect(page.locator("#summary-pane")).to_be_visible(timeout=10_000)
    page.wait_for_timeout(200)


def test_one_card_at_most_with_the_play_line_and_not_now_quiets_both(ui):
    """With a Play result that has its own Save ID line, the strong-game card takes
    its place, Not now quiets both for the week, and a weak Play game still gets the old line."""
    _checkout_170(ui, "playkeep")
    _open_recap_from_play(ui, "playkeep")
    expect(ui.locator("#summary-id-nudge")).to_be_visible()
    expect(ui.locator("#summary-play-nudge")).to_be_hidden()
    with ui.expect_response(lambda r: r.url.endswith("/identity/nudge")):
        ui.click("#summary-id-nudge-later")
    _open_recap_from_play(ui, "playkeep")
    expect(ui.locator("#summary-id-nudge")).to_be_hidden()
    expect(ui.locator("#summary-play-nudge")).to_be_hidden()
    ui.click("#summary-close")
    _weak_count_up(ui, "playweak")
    _open_recap_from_play(ui, "playweak")
    expect(ui.locator("#summary-id-nudge")).to_be_hidden()
    line = ui.locator("#summary-play-nudge")
    expect(line).to_be_visible()
    expect(line).to_contain_text("Back up ID for playweak")      # the Play line asks to back up the ID
