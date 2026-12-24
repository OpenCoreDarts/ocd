"""One detached board, one browser, the whole walk.

The board is booted with no stats server (`DT_CENTRAL_URL=""`, so the app's submitter is
NullCentral) and dart-room off. A socket wrap in this process and a page route in the
browser refuse anything that is not loopback and remember it. The last test asserts both
lists are empty.

Playwright drives the committed bundle. The sentence, the ID line and the hidden Restore
row are asserted as the source paints them; a stale bundle fails those three and nothing
else here is patched into the minified file.
"""
import errno
import ipaddress
import json
import math
import os
import re
import socket
import time
import warnings
from typing import Any, cast
from urllib.parse import urlparse

import pytest
from playwright.sync_api import expect

from calibration.board_geometry import score_parts
from trainer import identity
from trainer.games.registry import pickable_modes
from trainer.server import create_app
from trainer.tests.conftest import StubMonitor, _blank_frames, _serve
from trainer.tests.ui.setup_helpers import fill_slot
from trainer.tests.ui.test_modes import PARTY_MODES, TILE_LABEL

SENTENCE = "This board has no stats server."
BAD_MSG = re.compile(r"fail|error|could not|not synced|uploading|needs connection|no stats server", re.I)
TWO_SIDES = {"tictactoe", "scram"}

SOCKET_LEAKS = []
BROWSER_LEAKS = []
FINDINGS = []
STARTED = 0.0
PLAYERS = []
_ORIG = {}
# A datagram connect() does not send. guest.lan_ipv4 uses one to learn this box's
# own interface (routes/guest.py); only a stream connect off-box is a leak.
_DATAGRAM = socket.SOCK_DGRAM


def _host(address):
    if isinstance(address, str) or address is None:
        return None
    if isinstance(address, tuple) and address:
        host = address[0]
        return host.decode("ascii", "replace") if isinstance(host, bytes) else host
    return None


def _loopback(host):
    if host is None:
        return True
    text = str(host).strip().lower()
    if text in ("localhost", "127.0.0.1", "::1"):
        return True
    if text.startswith("::ffff:"):
        text = text[7:]
    try:
        return ipaddress.ip_address(text.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def _install_guard():
    if _ORIG:
        return

    def connect(self, address):
        if not _loopback(_host(address)) and self.type != _DATAGRAM:
            SOCKET_LEAKS.append("connect %r" % (address,))
            raise OSError(errno.ECONNREFUSED, os.strerror(errno.ECONNREFUSED))
        return _ORIG["connect"](self, address)

    def connect_ex(self, address):
        if not _loopback(_host(address)) and self.type != _DATAGRAM:
            SOCKET_LEAKS.append("connect_ex %r" % (address,))
            return errno.ECONNREFUSED
        return _ORIG["connect_ex"](self, address)

    def create_connection(address, *args, **kwargs):
        if not _loopback(_host(address)):
            SOCKET_LEAKS.append("create_connection %r" % (address,))
            raise OSError(errno.ECONNREFUSED, os.strerror(errno.ECONNREFUSED))
        return _ORIG["create_connection"](address, *args, **kwargs)

    _ORIG["connect"] = socket.socket.connect
    _ORIG["connect_ex"] = socket.socket.connect_ex
    _ORIG["create_connection"] = socket.create_connection
    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    # The double stands in for the stdlib function. Its parameters stay open so every
    # calling shape still reaches the loopback check; cast keeps that assignable.
    socket.create_connection = cast(Any, create_connection)


def _remove_guard():
    if not _ORIG:
        return
    socket.socket.connect = _ORIG["connect"]
    socket.socket.connect_ex = _ORIG["connect_ex"]
    socket.create_connection = _ORIG["create_connection"]
    _ORIG.clear()


@pytest.fixture(scope="module")
def board_url(tmp_path_factory):
    global STARTED
    STARTED = time.monotonic()
    data = tmp_path_factory.mktemp("detached-board")
    backups = data / "backups"
    backups.mkdir()
    previous = {k: os.environ.get(k) for k in ("DT_CENTRAL_URL", "DT_DART_ROOM")}
    os.environ["DT_CENTRAL_URL"] = ""
    os.environ["DT_DART_ROOM"] = "0"
    _install_guard()
    app = create_app(str(data), capture_fn=_blank_frames, ts_fn=lambda: "1",
                     monitor=StubMonitor(), batch_review=True, telemetry_start=False)
    gen = _serve(app)
    try:
        url = next(gen)
        yield {"url": url, "backups": str(backups)}
    finally:
        try:
            next(gen)
        except StopIteration:
            pass
        _remove_guard()
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@pytest.fixture(scope="module")
def board(browser, board_url):
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    page = context.new_page()
    page.set_default_timeout(10_000)

    def guard(route):
        host = urlparse(route.request.url).hostname
        if _loopback(host):
            route.continue_()
        else:
            BROWSER_LEAKS.append(route.request.url)
            route.abort()

    page.route("**/*", guard)
    page.goto(board_url["url"], wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="visible")
    page._detached_backups = board_url["backups"]  # noqa: SLF001 — the one folder this module exports
    try:
        yield page
    finally:
        context.close()


@pytest.fixture(scope="module", autouse=True)
def _roster(board):
    for name in ("Ada", "Bea", "Cal"):
        board.click("#user-chip")
        board.wait_for_selector("#user-pane", state="visible")
        board.fill("#user-add", name)
        board.click("#user-add-go")
        # The row's data-name is the shown name (entered capitals kept).
        expect(board.locator("#user-list .roster-row[data-name='%s']" % name)).to_be_visible()
        board.click("#user-close")
    body = board.request.get(_base(board) + "/roster").json()
    PLAYERS[:] = [p["name"] for p in body["players"] if not p.get("guest")][:3]
    assert len(PLAYERS) >= 3, body
    _home(board)


def _base(page):
    u = urlparse(page.url)
    return "%s://%s" % (u.scheme, u.netloc)


def _post(page, path, body):
    resp = page.request.post(
        _base(page) + path,
        headers={"Content-Type": "application/json"},
        data=json.dumps(body),
    )
    if not resp.ok:
        raise AssertionError("%s -> %s %s" % (path, resp.status, resp.text()[:300]))
    return resp


def _status(page):
    resp = page.request.get(_base(page) + "/status")
    assert resp.ok, resp.text()[:300]
    return resp.json()


def _mm(score):
    for r in (3, 10, 60, 103, 130, 166, 190):
        for deg in range(0, 360, 3):
            x = r * math.cos(math.radians(deg))
            y = r * math.sin(math.radians(deg))
            if score_parts(x, y)[0] == score:
                return {"x": x, "y": y}
    raise AssertionError("no point scores %s" % score)


def _click_if_visible(page, sel):
    el = page.locator(sel)
    if el.count() and el.is_visible():
        el.evaluate("el => el.click()")
        return True
    return False


# A Player ID screen sits over Players, and both cover the view bar. Close from the top.
_PANES = (
    ("#claim-pane", "#claim-close"),
    ("#guest-pane", "#guest-close"),
    ("#play-opts-pane", "#play-opts-cancel"),
    ("#lb-pane", "#lb-close"),
    ("#settings-pane", "#settings-close"),
    ("#stats-pane", "#stats-close"),
    ("#orient-pane", "#orient-close"),
    ("#calib-pane", "#calib-close"),
    ("#user-pane", "#user-close"),
)


def _close_panes(page):
    for _ in range(2):
        for pane, close in _PANES:
            panel = page.locator(pane)
            if panel.count() and panel.is_visible():
                page.locator(close).evaluate("el => el.click()")


def _home(page):
    """Back to the Trainer start screen, abandoning a live game the way New game does.

    A finished game can leave the start screen up while the board still calls it in
    progress (import refuses then). New game releases that, with the abandon question
    only while a game is still being played."""
    _close_panes(page)
    if page.locator("#abandon-yes").is_visible():
        page.locator("#abandon-yes").evaluate("el => el.click()")
    elif _status(page).get("mode"):
        page.locator("#newgame").evaluate("el => el.click()")
        try:
            page.locator("#abandon-yes").wait_for(state="visible", timeout=2500)
            page.locator("#abandon-yes").evaluate("el => el.click()")
        except Exception:
            pass
    page.locator("#view-trainer").evaluate("el => el.click()")
    page.locator("#start").wait_for(state="visible")


def _live_game(st):
    state = st.get("state") if isinstance(st.get("state"), dict) else {}
    return state.get("game") or st.get("mode")


def _wait_live(page, ok):
    deadline = time.monotonic() + 8
    last = {}
    while time.monotonic() < deadline:
        last = _status(page)
        if ok(last):
            return last
        time.sleep(0.1)
    raise AssertionError("board never showed the game: mode=%r state=%r" % (
        last.get("mode"), (last.get("state") or {}).get("game") if isinstance(last.get("state"), dict) else None))


def _start_gone(page):
    page.wait_for_selector("#board-svg", state="visible")
    page.wait_for_function(
        "() => getComputedStyle(document.getElementById('start')).display === 'none'")


def _home_mode(page, mode):
    page.locator("#modes button").filter(has_text=TILE_LABEL[mode]).first.click()
    page.wait_for_selector("#setup-pane", state="visible")
    if mode == "cricket":
        fill_slot(page, 0, PLAYERS[0])
        fill_slot(page, 1, PLAYERS[1])
    else:
        one = page.locator(".setup-n[data-n='1']")
        if one.count() and one.is_visible():
            one.click()
        slot0 = page.locator("#slot-0")
        if slot0.count() and not (slot0.input_value() or "").strip():
            fill_slot(page, 0, PLAYERS[0])
    page.click("#setup-start")
    _start_gone(page)


def _match501(page):
    page.locator("#modes button").filter(has_text=TILE_LABEL["x01"]).first.click()
    page.wait_for_selector("#setup-pane", state="visible")
    page.locator(".setup-n[data-n='2']").click()
    fill_slot(page, 0, PLAYERS[0])
    fill_slot(page, 1, PLAYERS[1])
    ranked = page.locator("#setup-ranked")
    expect(ranked).to_be_enabled()
    if not ranked.is_checked():
        ranked.check()
    # Ranked defaults to bulloff_nearest; pick Random so _match501 tests leg 1 (_bulloff tests bull-off).
    page.locator("[data-opt='starter'] button[data-v='random']").click()
    page.click("#setup-start")
    _start_gone(page)


def _party(page, mode, claim=False):
    tile_mode = "killer" if mode == "killer_claim" else mode
    if tile_mode == "killer":
        names = PLAYERS[:3]
    elif tile_mode in TWO_SIDES:
        names = PLAYERS[:2]
    else:
        names = PLAYERS[:2]
    page.evaluate("(names) => localStorage.setItem('dt_play_lineup', JSON.stringify(names))", names)
    page.locator("#view-play").click()
    page.wait_for_selector("#play-root", state="visible")
    tile = page.locator("button.play-shelf-tile[data-mode='%s']" % tile_mode)
    expect(tile).to_be_visible()
    tile.click()
    page.wait_for_selector("#play-opts-pane", state="visible")
    if claim:
        page.locator("#play-opts-body").get_by_role("button", name="Weak-hand throw").click()
    page.click("#play-opts-start")
    _start_gone(page)


def _bulloff(page):
    """One unranked 501, the way the who-throws-first screen opens a bull-off.

    Ranked stays locked until both Player IDs are known. Clicking the bull-off
    before that lands on the friendly row, and the switch then coming on starts
    a ranked match on Random instead."""
    page.locator("#modes button").filter(has_text=TILE_LABEL["x01"]).first.click()
    page.wait_for_selector("#setup-pane", state="visible")
    page.locator(".setup-n[data-n='2']").click()
    fill_slot(page, 0, PLAYERS[0])
    fill_slot(page, 1, PLAYERS[1])
    ranked = page.locator("#setup-ranked")
    expect(ranked).to_be_enabled()
    if ranked.is_checked():
        ranked.uncheck()
    row = page.locator("[data-opt='match_starter']")
    expect(row).to_be_visible()
    row.locator("button[data-v='bulloff_nearest']").click()
    page.click("#setup-start")
    _start_gone(page)


def _start(page, mode):
    if mode == "bulloff":
        _bulloff(page)
        return lambda st: _live_game(st) == "bulloff"
    if mode == "killer_claim":
        _party(page, mode, claim=True)
        return lambda st: _live_game(st) == "killer_claim"
    if mode == "match501":
        _match501(page)
    elif mode in PARTY_MODES:
        _party(page, mode)
    elif mode in TILE_LABEL:
        _home_mode(page, mode)
    else:
        raise AssertionError("no on-screen start for %s" % mode)
    return lambda st: st.get("mode") == mode or _live_game(st) == mode


def _turn(page):
    st = _status(page)
    cap = int(st.get("visit_cap") or 1)
    cap = min(max(cap, 1), 3)
    before = (st.get("throws_in_session"), st.get("player"), st.get("throw_in_visit"),
              st.get("is_over"), (st.get("state") or {}).get("round")
              if isinstance(st.get("state"), dict) else None)
    spot = _mm("S20")
    for _ in range(cap):
        resp = page.request.post(
            _base(page) + "/review/add",
            headers={"Content-Type": "application/json"},
            data=json.dumps({"contact_mm": spot}),
        )
        if resp.status == 409 and "pull the darts" in resp.text():
            # Checkout 121 (and a won leg) close the visit before the card is full.
            break
        if not resp.ok:
            raise AssertionError("/review/add -> %s %s" % (resp.status, resp.text()[:300]))
    _post(page, "/visit/new", {})
    after = _status(page)
    now = (after.get("throws_in_session"), after.get("player"), after.get("throw_in_visit"),
           after.get("is_over"), (after.get("state") or {}).get("round")
           if isinstance(after.get("state"), dict) else None)
    if now == before and not after.get("is_over"):
        raise AssertionError("a visit did not change the turn (%s -> %s)" % (before, now))


def _note(page, where):
    el = page.locator("#msg")
    if not el.count():
        return
    text = (el.inner_text() or "").strip()
    if text and BAD_MSG.search(text):
        FINDINGS.append("%s: #msg %r" % (where, text))


def _lb_text(page):
    """The words in the list once "loading…" is gone. The click writes that word only
    after the group lookup, so this is called once that request has answered."""
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        text = page.locator("#lb-list").inner_text()
        if text and "loading" not in text.lower():
            return text
        time.sleep(0.05)
    raise AssertionError("leaderboard stayed on loading: %r" % page.locator("#lb-list").inner_text())


def _scope(page, label):
    with page.expect_response(lambda r: "/leaderboard?" in r.url):
        page.locator("#lb-scope button").filter(has_text=label).evaluate("el => el.click()")
    return _lb_text(page)


def test_every_mode_and_both_opening_phases_paint(board):
    """Every pickable mode, then bull-off and Killer's claim: the UI starts it, a visit
    changes the turn, and the board is on screen."""
    bad = []
    modes = list(pickable_modes()) + ["bulloff", "killer_claim"]
    for mode in modes:
        try:
            expect_game = _start(board, mode)
            st = _wait_live(board, expect_game)
            assert _live_game(st), mode
            expect(board.locator("#board-svg")).to_be_visible()
            _turn(board)
            _note(board, mode)
        except Exception as e:
            bad.append("%s: %s" % (mode, e))
        try:
            _home(board)
        except Exception as e:
            bad.append("home after %s: %s" % (mode, e))
    assert not bad, "\n".join(bad)


def test_leaderboards_say_there_is_no_stats_server(board):
    _home(board)
    joined = board.request.post(
        _base(board) + "/settings/groups",
        headers={"Content-Type": "application/json"},
        data=json.dumps({"passphrase": "pub", "name": "Pub"}),
    )
    assert joined.ok, joined.text()[:300]
    with board.expect_response(lambda r: "/leaderboard?" in r.url):
        board.click("#show-lb")
    board.wait_for_selector("#lb-pane", state="visible")
    local = _lb_text(board)
    assert SENTENCE not in local, local
    group = _scope(board, "Group")
    glob = _scope(board, "Global")
    with board.expect_response(lambda r: "/leaderboard?" in r.url):
        board.locator("#lb-games button").filter(has_text="X01").evaluate("el => el.click()")
    with board.expect_response(lambda r: "/elo" in r.url):
        board.locator("#lb-tags button").filter(has_text="Elo").evaluate("el => el.click()")
    elo = _lb_text(board)
    missing = [("Group", group), ("Global", glob), ("Match 501", elo)]
    bad = ["%s showed %r" % (name, text) for name, text in missing if SENTENCE not in text]
    assert not bad, "\n".join(bad)
    _home(board)


def _finish_one_count_up(page, player):
    """One finished Count-Up, the same posts the player-stats tests use. The ID line
    is painted on that view; a player with no finished game only gets the empty line."""
    _post(page, "/game/new", {"mode": "count_up", "player": player,
                              "config": {"players": [player], "rounds": 1}})
    spot = _mm("S20")
    for _ in range(3):
        _post(page, "/review/add", {"contact_mm": spot})
    _post(page, "/visit/commit", {})


def test_stats_shows_the_id_check_alone(board):
    _home(board)
    try:
        _finish_one_count_up(board, PLAYERS[0])
        board.click("#show-stats")
        board.wait_for_selector("#stats-pane", state="visible")
        board.wait_for_selector("#stats-player-sel")
        pane = board.locator("#stats-pane").inner_text()
        assert SENTENCE not in pane, pane
        # Option values are lookup keys; the visible label is "Ada · N darts".
        board.select_option("#stats-player-sel", PLAYERS[0].lower())
        board.locator("#stats-pane").get_by_text("🔑 ID ✓").wait_for()
        text = board.locator("#stats-pane").inner_text()
        assert "🔑 ID ✓" in text
        assert "no central stats yet" not in text, text
    finally:
        _home(board)


def test_players_offer_no_restore(board):
    _home(board)
    board.click("#user-chip")
    board.wait_for_selector("#user-pane", state="visible")
    assert "Restore history" not in board.locator("#user-pane").inner_text()
    board.locator("#user-list button[aria-label='Settings for %s']" % PLAYERS[0]).click()
    board.wait_for_selector("#claim-pane", state="visible")
    # The screen hides every row until /identity/status answers. More is where Restore sits.
    board.wait_for_function(
        "() => document.getElementById('claim-pane').dataset.loading !== '1'")
    more = board.locator("#claim-more")
    expect(more).to_be_visible()
    more.evaluate("el => { el.open = true }")
    expect(board.locator("#claim-restore")).to_be_hidden()
    _home(board)


def test_a_guest_pass_opens_and_lands(board):
    _home(board)
    board.click("#user-chip")
    board.wait_for_selector("#user-pane", state="visible")
    board.click("#user-guest-go")
    expect(board.locator("#guest-pane")).to_be_visible()
    if not identity.AVAILABLE:
        FINDINGS.append("guest pass not completed: crypto libraries are not installed")
        _home(board)
        return
    from trainer.tests.test_guest_endpoints import _parent, phone
    opened = _post(board, "/guest/open", {})
    nonce = opened.json()["nonce"]
    challenge = board.request.get(_base(board) + "/api/guest/v1/challenge/%s" % nonce)
    assert challenge.ok, challenge.text()[:300]
    accepted = _post(board, "/api/guest/v1/accept", {
        "nonce": nonce, "event": phone(challenge.json(), name="Jöhn", parent=_parent())})
    assert accepted.ok
    confirmed = _post(board, "/guest/confirm", {
        "nonce": nonce, "host_key": opened.json()["host_key"]})
    assert confirmed.ok, confirmed.text()[:300]
    _click_if_visible(board, "#guest-close")
    _click_if_visible(board, "#user-close")
    board.click("#user-chip")
    expect(board.locator("#user-list")).to_contain_text(re.compile("jöhn", re.I))
    _home(board)


def test_calibration_pane_opens(board):
    _home(board)
    board.click("#calib-start")
    expect(board.locator("#calib-pane")).to_be_visible()
    try:
        board.wait_for_function(
            """() => {
              const t = (document.getElementById('calib-body') || {}).textContent || '';
              return t && t.indexOf('Capturing') < 0;
            }""",
            timeout=15_000)
    except Exception:
        FINDINGS.append("calibration: still on the capturing line")
    text = (board.locator("#calib-body").inner_text() or "").strip()
    if text and BAD_MSG.search(text):
        FINDINGS.append("calibration: %s" % text[:240])
    _home(board)


def test_a_backup_round_trips(board):
    _home(board)
    folder = board._detached_backups
    board.click("#start-settings")
    board.wait_for_selector("#settings-pane", state="visible")
    board.locator("#backup-dir").fill(folder)
    board.click("#backup-export")
    expect(board.locator("#backup-msg")).to_contain_text("wrote", timeout=15_000)
    board.once("dialog", lambda d: d.accept())
    board.locator("#backup-list button", has_text="Import").first.click()
    expect(board.locator("#backup-msg")).to_contain_text("imported", timeout=15_000)
    _home(board)


def test_nothing_left_the_box(board):
    elapsed = time.monotonic() - STARTED
    warnings.warn("detached board walk %.0f s; findings: %s" % (
        elapsed, "; ".join(FINDINGS) if FINDINGS else "none"))
    assert SOCKET_LEAKS == [], SOCKET_LEAKS
    assert BROWSER_LEAKS == [], BROWSER_LEAKS
