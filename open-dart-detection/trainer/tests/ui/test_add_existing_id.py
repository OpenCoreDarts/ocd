"""Players → Type my 12 words (one step).

Under Add, **Type my 12 words** opens the Player ID screen's words step for the typed name (or asks
for the name there) and puts that ID on the board — no board-made ID first. Every refusal is today's
line; ← Back takes the player back to Players.

Standing rule: HTTP, DOM ids, user-visible text only (plus the board's own key files on disk).
"""
import pytest
from playwright.sync_api import expect

from trainer import identity
from trainer.identity import generate
from trainer.tests.ui.test_setup_roster import _ensure_players

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

LABEL = "Type my 12 words"



def _npub(out, name) -> str:
    ident = identity.load(str(out), name)
    assert ident is not None, name
    return ident.npub

def _players(ui):
    if not ui.locator("#user-pane").is_visible():
        ui.click("#user-chip")
    expect(ui.locator("#user-pane")).to_be_visible()
    ui.wait_for_function("() => !document.getElementById('user-list').innerText.includes('loading')")


def _roster_posts(ui) -> list:
    """Every roster write the page sends (Add's POST /roster mints a board-made ID)."""
    sent: list = []
    ui.on("request", lambda r: sent.append((r.url, r.post_data or ""))
          if r.method == "POST" and "/roster" in r.url else None)
    return sent


def _out_dir(ui):
    from trainer.tests.conftest import LIVE_APPS
    return LIVE_APPS[ui.evaluate("location.origin")].state.ctx.out_dir


def test_the_button_sits_beside_add(ui, live_server):
    _players(ui)
    have = ui.locator("#user-add-have")
    expect(have).to_have_text(LABEL)
    expect(have).to_be_visible()
    a, h = ui.locator("#user-add-go").bounding_box(), have.bounding_box()
    assert a and h and h["height"] >= 40, h
    # quieter than Add: not the filled ok colour
    assert "bg-ok" not in (have.get_attribute("class") or "")


def test_a_typed_name_and_the_words_put_the_id_on_without_making_one(ui, live_server):
    words, ident = generate()
    sent = _roster_posts(ui)
    _players(ui)
    ui.fill("#user-add", "exann")
    ui.click("#user-add-have")
    expect(ui.locator("#claim-import")).to_be_visible()
    expect(ui.locator("#claim-who")).to_have_text("exann")
    expect(ui.locator("#claim-import-name-row")).to_be_hidden()        # the name is already typed
    expect(ui.locator("#claim-close")).to_be_hidden()                  # the words step hides ✕
    ui.fill("#claim-phrase", words)
    ui.click("#claim-import-go")
    expect(ui.locator("#claim-init")).to_be_visible()
    expect(ui.locator("#claim-restore-msg")).to_have_text("Player ID linked ✓")
    expect(ui.locator("#claim-npub")).to_have_text("ID ✓")      # the head says ID ✓
    assert ui.locator("#claim-npub").get_attribute("data-full") == ident.npub
    expect(ui.locator("#claim-words-check")).to_be_visible()           # a key typed in: the paper question
    assert [u for u, _ in sent] == [], sent                            # no Add: nothing minted first
    out = _out_dir(ui)
    assert _npub(out, "exann") == ident.npub
    assert identity.load_words(out, "exann") is None
    status = ui.request.get(live_server + "/identity/status?player=exann").json()
    assert status["claimed"] is True and not status.get("made_here")
    ui.click("#claim-close")
    expect(ui.locator("#user-pane")).to_be_visible()
    row = ui.locator("#user-list .roster-row[data-name='exann']")
    expect(row.locator(".roster-id")).to_contain_text("ID ✓")
    expect(ui.locator("#name")).to_have_value("exann")


def test_an_empty_name_is_asked_for_in_the_words_step(ui, live_server):
    words, ident = generate()
    _players(ui)
    ui.click("#user-add-have")
    expect(ui.locator("#claim-import")).to_be_visible()
    expect(ui.locator("#claim-import-name-row")).to_be_visible()
    ui.fill("#claim-phrase", words)
    ui.click("#claim-import-go")
    expect(ui.locator("#claim-import-msg")).to_have_text('names need 3+ letters ("player" is reserved)')
    ui.fill("#claim-import-name", "exbea")
    ui.click("#claim-import-go")
    expect(ui.locator("#claim-restore-msg")).to_have_text("Player ID linked ✓")
    expect(ui.locator("#claim-who")).to_have_text("exbea")
    assert _npub(_out_dir(ui), "exbea") == ident.npub


def test_a_name_bound_to_another_id_is_refused_with_todays_line(ui, live_server):
    words, _ = generate()
    other, _ = generate()
    _players(ui)
    ui.fill("#user-add", "excal")
    ui.click("#user-add-have")
    ui.fill("#claim-phrase", words)
    ui.click("#claim-import-go")
    expect(ui.locator("#claim-restore-msg")).to_have_text("Player ID linked ✓")
    ui.click("#claim-close")
    _players(ui)
    ui.fill("#user-add", "excal")
    ui.click("#user-add-have")
    ui.fill("#claim-phrase", other)
    ui.click("#claim-import-go")
    if ui.locator("#claim-approve").is_visible():                      # never: the name is refused first
        raise AssertionError("a bound name reached a resident's tap")
    expect(ui.locator("#claim-import-msg")).to_have_text("This name belongs to another Player ID on this board.")


def test_wrong_words_say_todays_line_and_back_returns_to_players(ui, live_server):
    _players(ui)
    ui.fill("#user-add", "exdan")
    ui.click("#user-add-have")
    ui.fill("#claim-phrase", "these are not the words")
    ui.click("#claim-import-go")
    expect(ui.locator("#claim-import-msg")).to_have_text("invalid player ID words")
    ui.click("#claim-import-back")
    expect(ui.locator("#claim-pane")).to_be_hidden()
    expect(ui.locator("#user-pane")).to_be_visible()
    assert ui.locator("#user-list .roster-row[data-name='exdan']").count() == 0   # nothing was added
    assert identity.load(_out_dir(ui), "exdan") is None
    assert ui.locator("#claim-phrase").input_value() == ""                        # the words left the page


def test_words_of_an_id_already_here_land_under_its_own_name(ui, live_server):
    words, _ = generate()
    _players(ui)
    ui.fill("#user-add", "exeva")
    ui.click("#user-add-have")
    ui.fill("#claim-phrase", words)
    ui.click("#claim-import-go")
    expect(ui.locator("#claim-restore-msg")).to_have_text("Player ID linked ✓")
    ui.click("#claim-close")
    _players(ui)
    ui.fill("#user-add", "exevi")
    ui.click("#user-add-have")
    ui.fill("#claim-phrase", words)
    ui.click("#claim-import-go")
    expect(ui.locator("#claim-restore-msg")).to_have_text("Player ID linked ✓")
    expect(ui.locator("#claim-who")).to_have_text("exeva")
    ui.click("#claim-close")
    expect(ui.locator("#user-pane")).to_be_visible()
    assert ui.locator("#user-list .roster-row[data-name='exevi']").count() == 0
    assert identity.load(_out_dir(ui), "exevi") is None


def test_where_someone_lives_a_resident_taps_and_then_the_id_is_on(ui, live_server):
    _ensure_players(ui, ["exfay"])
    home, _ = generate()
    words, ident = generate()
    _players(ui)
    ui.fill("#user-add", "exgus")
    ui.click("#user-add-have")
    ui.fill("#claim-phrase", home)
    ui.click("#claim-import-go")                                       # the first ID: no resident yet
    expect(ui.locator("#claim-restore-msg")).to_have_text("Player ID linked ✓")
    ui.click("#claim-close")
    _players(ui)
    ui.fill("#user-add", "exhal")
    ui.click("#user-add-have")
    ui.fill("#claim-phrase", words)
    ui.click("#claim-import-go")
    expect(ui.locator("#claim-approve")).to_be_visible()
    assert identity.load(_out_dir(ui), "exhal") is None                # parked until the tap
    ui.locator("#claim-approve-list button").filter(has_text="exgus").click()
    expect(ui.locator("#claim-restore-msg")).to_have_text("Player ID linked ✓")
    assert _npub(_out_dir(ui), "exhal") == ident.npub
    assert identity.load_words(_out_dir(ui), "exhal") is None


def test_a_resident_tap_for_an_id_already_here_lands_under_its_own_name(ui, live_server):
    """Where someone lives, the words of an ID the board knows (its key removed) wait for the tap and
    then go under that ID's own name — never the typed one, which must not become the current player
    (the next game start would make it a board-made ID: the throwaway key again)."""
    home, _ = generate()
    words, ident = generate()
    for name, w in (("exhome", home), ("exold", words)):
        r = ui.request.post(live_server + "/identity/import", data={"player": name, "words": w})
        assert r.status == 200 or r.json()["code"] == "resident_approval", r.text()
        if r.status != 200:
            alex = identity.from_mnemonic(home).npub
            ok = ui.request.post(live_server + "/identity/approve",
                                 data={"pending_id": r.json()["pending_id"], "approver": alex})
            assert ok.status == 200, ok.text()
    assert ui.request.post(live_server + "/identity/forget", data={"player": "exold"}).status == 200
    _players(ui)
    ui.fill("#user-add", "exnew")
    ui.click("#user-add-have")
    ui.fill("#claim-phrase", words)
    ui.click("#claim-import-go")
    expect(ui.locator("#claim-approve")).to_be_visible()
    ui.locator("#claim-approve-list button").filter(has_text="exhome").click()
    expect(ui.locator("#claim-restore-msg")).to_have_text("Player ID linked ✓")
    expect(ui.locator("#claim-who")).to_have_text("exold")
    expect(ui.locator("#name")).to_have_value("exold")
    assert _npub(_out_dir(ui), "exold") == ident.npub
    assert identity.load(_out_dir(ui), "exnew") is None
    ui.click("#claim-close")
    expect(ui.locator("#user-pane")).to_be_visible()
    assert ui.locator("#user-list .roster-row[data-name='exnew']").count() == 0
