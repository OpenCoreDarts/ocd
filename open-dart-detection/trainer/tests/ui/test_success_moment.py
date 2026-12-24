"""The success moment: a checkout lights up the big score, once, briefly.

in Finishing 50: a checkout should light up the zero — a checkout was
easy to miss. Review rule: feedback is a framework, one
derivation site — the board's `preview_success`, never per mode.

Standing rule: DOM ids, HTTP endpoints and user-visible text only — never app globals.
"""
from playwright.sync_api import expect

from trainer.tests.ui.test_visit_flow import _post_json, _mm
from trainer.tests.ui.test_manual_tap_preview import _client_at_board_mm


def _start(page, mode, config, players=("smtest",)):
    _post_json(page, "/game/new", {"mode": mode, "player": players[0],
                                   "config": {"players": list(players), **config}})
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="hidden", timeout=10_000)


def test_a_checkout_pulses_the_big_score_once_and_then_it_is_gone(ui):
    _start(ui, "finishing50", {})
    lit = ui.locator("#objective.success-moment #gscore")
    _post_json(ui, "/review/add", {"contact_mm": _mm("S10")})           # a dart on the way: 40 left
    expect(ui.locator("#gscore")).to_have_text("40")
    expect(lit).to_have_count(0)
    # count every time the pulse switches on (a DOM observer, no app globals)
    ui.locator("#objective").evaluate("""o => { o.dataset.pulses = '0';
        new MutationObserver(() => { if (o.classList.contains('success-moment') && !o._lit) {
            o.dataset.pulses = String(+o.dataset.pulses + 1); }
          o._lit = o.classList.contains('success-moment'); })
        .observe(o, { attributes: true, attributeFilter: ['class'] }); }""")
    _post_json(ui, "/review/add", {"contact_mm": _mm("D20")})           # 50 out
    expect(ui.locator("#gscore")).to_have_text("0")
    expect(lit).to_have_count(1, timeout=3_000)
    expect(lit).to_have_count(0, timeout=3_000)                         # the pulse ends
    ui.wait_for_timeout(2_000)                                          # more ticks, same darts
    expect(lit).to_have_count(0)
    expect(ui.locator("#objective")).to_have_attribute("data-pulses", "1")   # fired once


# Count the pulse's FRESH starts: a card the next repaint re-creates joins the running pulse (its
# animationstart reports the time already run), so only a real new pulse starts at ~0 s.
_COUNT_FRESH = """sel => { const root = () => document.documentElement;
  if (root()) { root().dataset.fresh = '0'; root().dataset.lit = ''; }
  document.addEventListener('animationstart', e => {
    if (!/^success-(pulse|glow)$/.test(e.animationName) || !e.target.closest(sel)) return;
    if (e.elapsedTime > 0.05) return;
    const b = root();
    b.dataset.fresh = String((+b.dataset.fresh || 0) + 1);
    const card = e.target.closest('.pcard');
    b.dataset.lit = card ? card.querySelector('.pcard-name').textContent.trim() : e.target.id;
  }, true); }"""


def test_the_match_winning_dart_pulses_the_winners_card_once(ui):
    """Gap 1: once the game is over no card is on turn, so the last dart lit nothing. The winner's
    card (the game's own `winner`) glows — once, though the commit repaints the cards inside the
    800 ms and its events carry the same verdict (batch review pulsed at the preview already)."""
    _start(ui, "match501", {"start": 50, "legs_to_win": 1}, players=("ann", "bob"))
    for _ in range(3):
        _post_json(ui, "/review/add", {"contact_mm": _mm("S1")})        # ann: 47 left
    _post_json(ui, "/visit/commit", {})
    _post_json(ui, "/visit/new", {})
    expect(ui.locator("#match-board .pcard.is-turn")).to_contain_text("bob")
    ui.evaluate(_COUNT_FRESH, "#match-board")
    lit = ui.locator("#match-board .pcard.success-moment")
    _post_json(ui, "/review/add", {"contact_mm": _mm("BULL")})          # bob: 50 out, match over
    expect(lit).to_have_count(1, timeout=3_000)
    expect(lit).to_contain_text("bob")
    _post_json(ui, "/visit/commit", {})                                 # the pull: a repaint
    expect(lit).to_have_count(0, timeout=3_000)                         # the pulse ends
    ui.wait_for_timeout(1_500)                                          # more ticks, same event
    expect(lit).to_have_count(0)
    expect(ui.locator("html")).to_have_attribute("data-fresh", "1")     # fired once
    expect(ui.locator("html")).to_have_attribute("data-lit", "bob")


def test_an_auto_commit_checkout_pulses_the_big_score_once(ui_manual):
    """Gap 3: without batch review the dart commits at once — no preview. The committed event
    carries the board's verdict (`success`), and the same moment fires from it."""
    ui = ui_manual
    _start(ui, "finishing50", {}, players=("autotest",))
    ui.evaluate(_COUNT_FRESH, "#objective")

    def throw(score, p):                    # tap the bed, then Save: the dart commits at once
        ui.mouse.click(*_client_at_board_mm(ui, p["x"], p["y"]))
        expect(ui.locator("#dart-score")).to_have_text("🎯 " + score)
        ui.locator("#save").click()

    throw("S10", _mm("S10"))                                            # 40 left
    expect(ui.locator("#gscore")).to_have_text("40")
    expect(ui.locator("html")).to_have_attribute("data-fresh", "0")
    throw("D20", {"x": 0.0, "y": 166.0})                                # 50 out
    expect(ui.locator("#objective.success-moment")).to_have_count(1, timeout=3_000)
    expect(ui.locator("#objective.success-moment")).to_have_count(0, timeout=3_000)
    ui.wait_for_timeout(1_500)
    expect(ui.locator("html")).to_have_attribute("data-fresh", "1")


def test_an_auto_commit_caught_up_from_the_board_pulses_once_and_not_on_reload(ui_auto):
    """Gap 3, the catch-up path: a dart committed with this tab not the one that sent it reaches
    the tab through /poll's rev gap and /status, which re-serves the board's last events (the path
    a dart the board commits by itself takes when its envelope is missed). It pulses once — and a
    reload, which re-serves the same events, does not pulse again."""
    ui = ui_auto
    _start(ui, "finishing50", {}, players=("autotest",))
    ui.evaluate(_COUNT_FRESH, "#objective")
    _post_json(ui, "/throw", {"confirmed_mm": _mm("S10")})              # 40 left
    _post_json(ui, "/throw", {"confirmed_mm": {"x": 0.0, "y": 166.0}})  # D20: 50 out
    _post_json(ui, "/visit/new", {})                                    # the pull: the tab catches up
    expect(ui.locator("#objective.success-moment")).to_have_count(1, timeout=3_000)
    expect(ui.locator("#objective.success-moment")).to_have_count(0, timeout=3_000)
    ui.wait_for_timeout(1_500)
    expect(ui.locator("html")).to_have_attribute("data-fresh", "1")
    # a reload: no pulse (the counter is in place before the app's first paint)
    ui.add_init_script("(%s)('#objective')" % _COUNT_FRESH)
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="hidden", timeout=10_000)      # the game, painted
    ui.wait_for_timeout(1_500)
    expect(ui.locator("#objective.success-moment")).to_have_count(0)
    assert ui.evaluate("() => document.documentElement.dataset.fresh || '0'") == "0"
