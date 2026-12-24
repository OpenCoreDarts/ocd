"""The 3-block practice session: started from Home's practice tile, counted on the
result of the block's game, which then offers the next block; End clears it. HTTP, DOM ids and the
words on screen only — never app globals (the session itself is read from the tablet's storage)."""
import json

from playwright.sync_api import expect

from trainer.tests.ui.test_summary import _post


def _finish(page, mode, who, config=None):
    _post(page, "/game/new", {"mode": mode, "player": who,
                              "config": {"players": [who], "rounds": 1, **(config or {})}})
    for _ in range(3):
        _post(page, "/review/add", {"contact_mm": {"x": 0.0, "y": 103.0}})
    _post(page, "/visit/commit", {})


def _home(page):
    page.reload(wait_until="domcontentloaded")
    expect(page.locator("#results")).to_be_visible(timeout=10_000)
    page.locator("#newgame").evaluate("el => el.click()")
    expect(page.locator("#start")).to_be_visible(timeout=10_000)


def _session(page):
    raw = page.evaluate("() => localStorage.getItem('dt_practice_session')")
    return json.loads(raw) if raw else None


def test_a_session_starts_from_home_and_the_result_offers_the_next_block(ui):
    who = "sessann"                                   # a named player: the unnamed one has no tile
    ui.evaluate("n => localStorage.setItem('dt_name', n)", who)
    _finish(ui, "count_up", who)                      # a finished game: Home has a practice tile
    _home(ui)
    go = ui.locator("#home-session-go")
    expect(go).to_be_visible(timeout=10_000)
    expect(go).to_have_text("3-block session")
    expect(ui.locator("#home-practice")).to_contain_text("Group Builder → ")
    go.click()
    expect(ui.locator("#setup-pane")).to_be_visible(timeout=10_000)
    expect(ui.locator("#setup-title")).to_contain_text("Group Builder")
    s = _session(ui)
    assert s and s["step"] == 0 and [b["key"] for b in s["blocks"]] == ["warmup", "focus", "match"]

    _finish(ui, "group_builder", who)                 # the warm-up, played
    ui.reload(wait_until="domcontentloaded")
    expect(ui.locator("#results")).to_be_visible(timeout=10_000)
    ui.locator("#results").click()
    nxt = ui.locator("#summary-practice-next")
    expect(nxt).to_be_visible(timeout=10_000)
    expect(nxt).to_have_text("Next block (2/3): Focus — " + s["blocks"][1]["label"])
    expect(ui.locator("#summary-play-again")).to_be_attached()       # Play again stays the second choice
    assert _session(ui)["step"] == 1
    # the same result again does not count twice
    ui.reload(wait_until="domcontentloaded")
    ui.locator("#results").click()
    expect(nxt).to_be_visible(timeout=10_000)
    assert _session(ui)["step"] == 1
    text = (ui.locator("#summary-practice").inner_text() + " "
            + ui.locator("#summary-practice-keys").inner_text()).lower()
    for word in ("tired", "fatigue", "stop", "break"):
        assert word not in text

    ui.locator("#summary-practice-end").click()
    expect(ui.locator("#summary-practice")).to_be_hidden()
    expect(nxt).to_be_hidden()                       # the bar's keys go with the session
    expect(ui.locator("#summary-practice-end")).to_be_hidden()
    assert _session(ui) is None
