"""The results screen: one primary, Play again; the rest quiet; on the shell's edge.

The old fills were a rainbow: Leaderboards was an info fill, Share an
ok-green fill, Feedback a magenta fill, Play again and Pick another game both accent fills, the title
"🏁 Game over", the stat labels 10 px and the Player ID card a narrow centred card above full-width
stat cards. Now: ONE filled key, Play again (accent); Leaderboards, Share, Shuffle and Pick
another game are quiet keys with their icon; 💬 is a head icon beside ✕; the Player ID card
stands on the stats' column; the keys sit in one bar right under the work.

Standing rule: HTTP, DOM ids and user-visible text only.
"""
import pytest
from playwright.sync_api import expect

from trainer.tests.ui.pane_tour import PORTRAIT, SIZES, open_result

PHONE = {"width": 412, "height": 915}

_LOOK = """() => {
  const tok = (n) => 'rgb(' + getComputedStyle(document.documentElement).getPropertyValue(n).trim().split(/\\s+/).join(', ') + ')'
  const accent = tok('--c-accent')
  const seen = (e) => e.checkVisibility({visibilityProperty: true, opacityProperty: true}) && e.getBoundingClientRect().width > 1
  const keys = [...document.querySelectorAll('#summary-pane button')].filter(seen)
  const R = (sel) => { const e = document.querySelector(sel); if (!e || !seen(e)) return null
    const r = e.getBoundingClientRect(); return {left: r.left, right: r.right, top: r.top, bottom: r.bottom} }
  return {
    // a chosen chip (whose numbers are shown) is a state, not an action
    filled: keys.filter(b => b.getAttribute('aria-pressed') !== 'true' && getComputedStyle(b).backgroundColor === accent).map(b => b.id || b.textContent.trim()),
    title: document.getElementById('summary-title').textContent.trim(),
    fbInHead: !!document.querySelector('#summary-pane .su-head #summary-fb'),
    nudge: R('#summary-id-nudge'), hero: R('#summary-hero'),
    vw: innerWidth,
  }
}"""


@pytest.mark.parametrize("size", SIZES + [pytest.param(PHONE, id="phone")])
@pytest.mark.parametrize("from_play", [False, True], ids=["trainer", "play"])
def test_play_again_is_the_one_filled_key_and_feedback_is_in_the_head(ui, size, from_play):
    ui.set_viewport_size(size)
    open_result(ui, from_play=from_play)
    again = ui.locator("#summary-play-again")
    expect(again).to_be_visible()
    for quiet in ("#summary-lb", "#summary-share"):
        expect(ui.locator(quiet)).to_be_visible()
    m = ui.evaluate(_LOOK)
    assert m["filled"] == ["summary-play-again"], "one filled key, Play again: %s" % m["filled"]
    assert m["fbInHead"], "💬 is a head icon beside ✕"
    assert "🏁" not in m["title"], m["title"]
    # the Player ID card stands on the stats' column, not a narrow centred card above it
    assert m["nudge"] and m["hero"], "the strong game asks to keep it"
    assert abs(m["nudge"]["left"] - m["hero"]["left"]) <= 1, (m["nudge"], m["hero"])
    assert abs(m["nudge"]["right"] - m["hero"]["right"]) <= 1, (m["nudge"], m["hero"])


def test_play_again_from_a_trainer_game_starts_the_same_game(ui):
    from trainer.tests.ui.test_summary import _base
    ui.set_viewport_size(PORTRAIT)
    open_result(ui)

    def status():
        return ui.request.get(_base(ui) + "/status").json()
    before = status()["run_id"]
    ui.click("#summary-play-again")
    expect(ui.locator("#summary-pane")).to_be_hidden(timeout=10_000)
    expect(ui.locator("#board-svg")).to_be_visible(timeout=10_000)
    for _ in range(50):
        st = status()
        if st["run_id"] != before and st["mode"]:
            break
        ui.wait_for_timeout(100)
    assert st["run_id"] != before, "a new game started"
    assert st["mode"] == "x01" and not st["is_over"], (st["mode"], st["is_over"])


def test_no_play_again_when_the_stored_game_is_not_the_one_on_the_result(ui):
    """A game started elsewhere (the API, another tablet) leaves this tablet's last game stale:
    Play again would start a different game than the one shown, so it is not offered."""
    ui.set_viewport_size(PORTRAIT)
    ui.evaluate("() => localStorage.setItem('dt_last_game', JSON.stringify({mode: 'cricket',"
                " players: ['someone'], cfg: {players: ['someone']}}))")
    from trainer.tests.ui.test_id_nudges import _checkout_170
    from trainer.tests.ui.test_summary import _open_recap
    _checkout_170(ui, "tourann")
    _open_recap(ui)
    expect(ui.locator("#summary-recap")).to_be_visible(timeout=10_000)
    expect(ui.locator("#summary-play-again")).to_be_hidden()
    expect(ui.locator("#summary-lb")).to_be_visible()


def test_pick_another_game_after_a_trainer_game_shows_the_start_screen(ui):
    """A result always has a way back to where its game was started: after a Trainer game the
    quiet key Pick another game ends the finished game and shows the start screen."""
    from trainer.tests.ui.test_summary import _base
    ui.set_viewport_size(PORTRAIT)
    open_result(ui)
    pick = ui.locator("#summary-play-pick")
    expect(pick).to_be_visible()
    expect(ui.locator("#summary-play-shuffle")).to_be_hidden()
    pick.click()
    expect(ui.locator("#summary-pane")).to_be_hidden(timeout=10_000)
    expect(ui.locator("#start")).to_be_visible(timeout=10_000)
    expect(ui.locator("#play-root")).to_be_hidden()
    st = ui.request.get(_base(ui) + "/status").json()
    assert not st.get("mode"), "the finished game is ended, the board is free: %s" % st.get("mode")


def test_pick_another_game_after_a_play_game_shows_plays_home(ui):
    ui.set_viewport_size(PORTRAIT)
    open_result(ui, from_play=True)
    ui.click("#summary-play-pick")
    expect(ui.locator("#summary-pane")).to_be_hidden(timeout=10_000)
    expect(ui.locator("#play-root")).to_be_visible(timeout=10_000)


def _players_after(ui, key):
    ui.click(key)
    expect(ui.locator("#summary-pane")).to_be_hidden(timeout=10_000)
    expect(ui.locator(".pcards .pcard.is-turn")).to_have_count(1, timeout=10_000)     # the new game
    return [n.split()[0] for n in ui.locator(".pcards .pcard-name").all_inner_texts()]


def test_play_again_lets_the_next_player_start(ui):
    open_result(ui, from_play=True)
    expect(ui.locator("#summary-play-shuffle")).to_be_hidden()      # with two there is no other order
    assert _players_after(ui, "#summary-play-again") == ["tourbob", "tourann"]


def test_three_players_can_shuffle_who_throws_when(ui):
    names = ["tourann", "tourbob", "tourcat"]
    open_result(ui, from_play=True, players=names)
    key = ui.locator("#summary-play-shuffle")
    expect(key).to_have_text("Shuffle & rematch")
    now = _players_after(ui, "#summary-play-shuffle")
    assert sorted(now) == names and now != names


@pytest.mark.parametrize("size", SIZES)
def test_the_result_is_on_the_shells_edge_with_its_bar_under_the_work(ui, size):
    """The result screen is on the shell: the head, the work and the bar share the
    edge, in portrait and landscape (measured by the shell test's own probe)."""
    from trainer.tests.ui.test_shell_edges import _MEASURE, _shell_edge
    ui.set_viewport_size(size)
    edge, right = _shell_edge(ui)
    open_result(ui)
    m = ui.evaluate(_MEASURE, "#summary-pane")
    assert m["title"] == edge, (m["title"], edge)
    assert m["right"] == right, (m["right"], right)
    assert not m["astray"], m["astray"]
    assert m["left"] >= edge - 1 and m["far"] <= right + 1, m
    assert m["bar"] and m["bar"]["left"] == edge, m["bar"]
    if not m["scrolls"]:        # a short result: the bar right under the work
        assert m["bar"]["top"] >= m["workBottom"] - 1 and m["bar"]["top"] - m["workBottom"] <= 48, m


_FLOAT = """() => {
  const pane = document.getElementById('summary-pane')
  const bar = pane.querySelector('.sum-bar'), sc = pane.querySelector('.pg-body')
  const r = () => bar.getBoundingClientRect()
  const before = r().top
  sc.scrollTop = sc.scrollHeight
  const after = r().top
  const last = [...sc.querySelectorAll('*')].filter(e => e.getBoundingClientRect().height > 1)
    .reduce((m, e) => Math.max(m, e.getBoundingClientRect().bottom), 0)
  return {inScroller: sc.contains(bar), scrolls: sc.scrollHeight > sc.clientHeight + 1,
          before, after, bottom: r().bottom, vh: innerHeight, scBottom: sc.getBoundingClientRect().bottom, last}
}"""


@pytest.mark.parametrize("size", SIZES + [pytest.param(PHONE, id="phone")])
def test_the_bar_floats_at_the_foot_while_the_result_scrolls(ui, size):
    """The bar stands outside the result's scroller: while the result scrolls, the bar stays at the
    foot of the screen and the end of the result scrolls up to stand above it, never under it."""
    ui.set_viewport_size(size)
    open_result(ui, from_play=True)
    expect(ui.locator("#summary-play-again")).to_be_visible()
    m = ui.evaluate(_FLOAT)
    assert not m["inScroller"], "the bar scrolls away with the result"
    assert m["before"] == m["after"], ("the bar moved while the result scrolled", m)
    assert m["bottom"] <= m["vh"] + 1, ("the bar is off the screen", m)
    if m["scrolls"]:
        assert m["bottom"] >= m["vh"] - 40, ("a long result's bar stands at the foot", m)
        assert m["scBottom"] <= m["before"] + 1, ("the result runs under the bar", m)


_BAR = """() => {
  const seen = (e) => e.checkVisibility({visibilityProperty: true, opacityProperty: true}) && e.getBoundingClientRect().width > 1
  const pane = document.getElementById('summary-pane')
  const x = [...pane.querySelectorAll('.su-head button')].filter(seen)
  const bar = [...pane.querySelectorAll('.su-bar')].find(seen)
  const natural = (b) => { const f = b.style.flex, w = b.style.width   // its words' own width
    b.style.flex = 'none'; b.style.width = 'max-content'; const n = b.getBoundingClientRect().width
    b.style.flex = f; b.style.width = w; return n }
  const keys = [...bar.querySelectorAll('button')].filter(seen).map(b => { const r = b.getBoundingClientRect()
    return {id: b.id, left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width} })
  const nat = [...bar.querySelectorAll('button')].filter(seen).map(natural)
  keys.forEach((k, i) => { k.natural = nat[i] })
  return {edge: document.getElementById('summary-title').getBoundingClientRect().left,
          right: Math.max(...x.map(b => b.getBoundingClientRect().right)), keys}
}"""


@pytest.mark.parametrize("size", SIZES + [pytest.param(PHONE, id="phone")])
@pytest.mark.parametrize("from_play", [False, True], ids=["trainer", "play"])
def test_the_bar_spans_the_column_and_play_again_ends_it(ui, size, from_play):
    """The results bar. The bar is one
    deliberate bar across the content column (/ 's setup bar): every row of keys starts on
    the shell's left edge and ends on its right edge (no ragged cluster on the left), the quiet keys
    share their row evenly, and ▶ Play again is where the eye ends — the last key, on the right edge
    of the bottom row, and the widest — still the one filled key."""
    ui.set_viewport_size(size)
    open_result(ui, from_play=from_play)
    expect(ui.locator("#summary-play-again")).to_be_visible()
    m = ui.evaluate(_BAR)
    keys, edge, right = m["keys"], m["edge"], m["right"]
    rows = {}
    for k in keys:
        rows.setdefault(round(k["top"]), []).append(k)
    for top, row in rows.items():
        row.sort(key=lambda k: k["left"])
        assert abs(row[0]["left"] - edge) <= 1, ("a row does not start on the shell's edge", edge, row)
        assert abs(row[-1]["right"] - right) <= 1, ("a row does not end on the shell's right edge", right, row)
        # evenly: each quiet key has the row's share, unless its words need more (it is then exactly
        # as wide as its words, never wider)
        quiet = [k for k in row if k["id"] != "summary-play-again"]
        share = min(k["width"] for k in quiet) if quiet else 0
        for k in quiet:
            assert k["width"] <= share + 2 or abs(k["width"] - k["natural"]) <= 2, \
                ("a quiet key takes more than its share of the row", k, row)
    again = next(k for k in keys if k["id"] == "summary-play-again")
    last = max(keys, key=lambda k: (round(k["bottom"]), k["right"]))
    assert last["id"] == "summary-play-again", ("Play again is not where the bar ends", keys)
    assert all(again["width"] >= k["width"] - 1 for k in keys), ("Play again is not the widest key", keys)
    assert ui.evaluate(_LOOK)["filled"] == ["summary-play-again"]
