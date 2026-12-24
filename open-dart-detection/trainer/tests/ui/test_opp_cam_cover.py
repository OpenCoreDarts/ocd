"""The thrower's camera over the board before their first dart, with three or more seats.

Drives the board page's online path (/status|/poll → renderView → app/opp_cam) with a faked host:
on the hosted page the hub's script puts the opponent's shared camera into #opp-cam-video and marks
the cover data-feed="live"; here the test does that, with a canvas stream (video only). The cover is
the whole board or nothing; their first dart and a tap give the board back.
"""
import copy
import json
from typing import Any

from playwright.sync_api import expect

from .test_online_match_paint import _BOUND

# Two seats, this board is seat 0 ("ann"), the opponent's visit has no dart yet.
_WAIT: dict[str, Any] = copy.deepcopy(_BOUND)
_ONLINE: dict[str, Any] = _WAIT["online"]
_ONLINE.update({
    "slot": 0, "last_seq": 10, "waiting_on": "opponent_throwing", "waiting_for": "Owen", "bull": None,
    "opponent_board": {"name": "Owen"}, "open_visit": {"seat": None, "darts": []},
})

# The host's half, faked: a video-only stream into the cover while the page wants it.
_FAKE_HOST = """(sharing) => {
  const cover = document.getElementById('opp-cam');
  const video = document.getElementById('opp-cam-video');
  const canvas = document.createElement('canvas'); canvas.width = 64; canvas.height = 48;
  const g = canvas.getContext('2d'); let n = 0;
  setInterval(() => { g.fillStyle = n++ % 2 ? '#0a0' : '#00a'; g.fillRect(0, 0, 64, 48); }, 50);
  const stream = canvas.captureStream(10);
  // `sharing`: the seats that share a camera (default: every seat). The real host plays the wanted
  // seat's camera and names it in data-feed-cam (the publisher's identity).
  const sync = () => {
    const want = cover.getAttribute('data-want');
    if (want && (!sharing || sharing.includes(want))) {
      if (!video.srcObject) { video.srcObject = stream; video.play().catch(() => {}); }
      if (cover.getAttribute('data-feed-cam') !== `cam-${want}-x`) cover.setAttribute('data-feed-cam', `cam-${want}-x`);
      if (cover.getAttribute('data-feed') !== 'live') cover.setAttribute('data-feed', 'live');
    } else {
      if (cover.hasAttribute('data-feed')) cover.removeAttribute('data-feed');
      if (cover.hasAttribute('data-feed-cam')) cover.removeAttribute('data-feed-cam');
    }
  };
  new MutationObserver(sync).observe(cover, { attributes: true, attributeFilter: ['data-want'] });
  sync();
}"""


def _serve(ui, state):
    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=json.dumps(state["body"]))
    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)


def _at(seq, **online):
    body: dict[str, Any] = copy.deepcopy(_WAIT)
    body["rev"] = seq
    body_online: dict[str, Any] = body["online"]
    body_online.update({"last_seq": seq, **online})
    return body


def test_their_camera_covers_the_whole_board_until_their_first_dart(ui):
    state = {"body": _at(10)}
    _serve(ui, state)
    ui.reload(wait_until="domcontentloaded")
    cover = ui.locator("#opp-cam")
    expect(ui.locator("#match-ui-root")).to_be_visible(timeout=10_000)
    expect(cover).to_have_attribute("data-want", "seat-1", timeout=5_000)
    expect(cover).to_be_hidden()                      # wanted, but nobody shares: the board
    ui.evaluate(_FAKE_HOST)
    expect(cover).to_be_visible(timeout=5_000)
    ui.wait_for_function("() => document.getElementById('opp-cam-video').currentTime > 0", timeout=5_000)
    # Full cover or nothing: exactly the board column, and the whole board under it.
    col, box, svg = (ui.locator(s).bounding_box() for s in ("#board-col", "#opp-cam", "#board-svg"))
    assert col and box and svg
    assert (box["x"], box["y"], box["width"], box["height"]) == (col["x"], col["y"], col["width"], col["height"])
    assert box["x"] <= svg["x"] and box["y"] <= svg["y"]
    assert box["x"] + box["width"] >= svg["x"] + svg["width"] and box["y"] + box["height"] >= svg["y"] + svg["height"]
    assert ui.evaluate("() => document.getElementById('opp-cam-video').muted")
    # Their first dart lands: the board.
    state["body"] = _at(11, open_visit={"seat": 1, "darts": [{"score": "T20", "ring": "triple", "sector": 20}]})
    expect(cover).to_be_hidden(timeout=5_000)
    expect(cover).not_to_have_attribute("data-want", "seat-1")


def test_a_tap_shows_the_board_until_their_next_visit(ui):
    state = {"body": _at(10)}
    _serve(ui, state)
    ui.reload(wait_until="domcontentloaded")
    cover = ui.locator("#opp-cam")
    expect(cover).to_have_attribute("data-want", "seat-1", timeout=10_000)
    ui.evaluate(_FAKE_HOST)
    expect(cover).to_be_visible(timeout=5_000)
    cover.click()
    expect(cover).to_be_hidden()
    state["body"] = _at(11)                           # still before their first dart
    ui.wait_for_timeout(1200)
    expect(cover).to_be_hidden()
    state["body"] = _at(12, is_my_turn=True, waiting_on=None, waiting_for=None)    # my visit
    for _ in range(2):                                # the page has read it (a tap already let go)
        with ui.expect_response(lambda r: "/poll" in r.url or "/status" in r.url, timeout=5_000):
            pass
    expect(cover).to_be_hidden()
    state["body"] = _at(20)                           # their next visit
    expect(cover).to_be_visible(timeout=5_000)


# Three seats (3+ players): ann (seat 0, this board),
# Bea (1), Cid (2). The replica's `display_current` is the seat at the oche.
def _three(seq, holder, nxt=None, **online):
    body = _at(seq, **online)
    body["state"].update({
        "players": ["ann", "Bea", "Cid"], "remaining": [301, 140, 200], "legs": [0, 0, 0],
        "darts": [6, 6, 6], "three_dart_avg": [100.0, 90.3, 80.0],
        "display_current": holder, "display_current_player": ["ann", "Bea", "Cid"][holder],
        "current": holder if nxt is None else nxt,
    })
    body_online = body["online"]
    body_online.pop("opponent_board", None)
    body_online["other_boards"] = [{"seat": 1, "name": "Bea"}, {"seat": 2, "name": "Cid"}]
    return body


def test_three_seats_the_throwers_camera_and_none_on_my_visit(ui):
    state = {"body": _three(10, 1, waiting_for="Bea")}
    _serve(ui, state)
    ui.reload(wait_until="domcontentloaded")
    cover = ui.locator("#opp-cam")
    expect(cover).to_have_attribute("data-want", "seat-1", timeout=10_000)
    ui.evaluate(_FAKE_HOST)
    expect(cover).to_be_visible(timeout=5_000)       # Bea throws: Bea's camera
    state["body"] = _three(11, 2, waiting_for="Cid")
    expect(cover).to_have_attribute("data-want", "seat-2", timeout=5_000)
    expect(cover).to_have_attribute("data-feed-cam", "cam-seat-2-x", timeout=5_000)
    expect(cover).to_be_visible()                    # Cid throws: Cid's camera
    state["body"] = _three(12, 0, is_my_turn=True, waiting_on=None, waiting_for=None)
    expect(cover).not_to_have_attribute("data-want", "seat-2", timeout=5_000)
    expect(cover).to_be_hidden()                     # my visit: the board


def test_three_seats_a_thrower_without_a_camera_and_a_miss(ui):
    state = {"body": _three(10, 2, waiting_for="Cid")}
    _serve(ui, state)
    ui.reload(wait_until="domcontentloaded")
    cover = ui.locator("#opp-cam")
    expect(cover).to_have_attribute("data-want", "seat-2", timeout=10_000)
    ui.evaluate(_FAKE_HOST, ["seat-1"])           # only Bea shares
    ui.wait_for_timeout(600)
    expect(cover).to_be_hidden()                     # Cid shares nothing: no other seat instead
    state["body"] = _three(11, 1, waiting_for="Bea")
    expect(cover).to_be_visible(timeout=5_000)
    state["body"] = _three(12, 1, waiting_for="Bea",
                           open_visit={"seat": 1, "darts": [{"score": "T20", "ring": "triple", "sector": 20}]})
    expect(cover).to_be_hidden(timeout=5_000)        # her first scoring dart: the board
    state["body"] = _three(13, 1, waiting_for="Bea", open_visit={"seat": 1, "darts": [
        {"score": "T20", "ring": "triple", "sector": 20}, {"score": "MISS", "ring": "miss", "sector": None}]})
    expect(cover).to_be_hidden(timeout=5_000)        # a visible miss keeps the board close-up
    state["body"] = _three(14, 1, waiting_for="Bea", open_visit={"seat": 1, "darts": [
        {"score": "T20", "ring": "triple", "sector": 20}, {"score": "BO", "ring": "miss", "sector": None, "bounce": True}]})
    expect(cover).to_be_visible(timeout=5_000)       # a bounce-out brings it back
