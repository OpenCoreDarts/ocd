"""Every screen that shows a dart reports when it painted it.

On a real board a DecisionWorker owns the pipeline, so /poll only ever answers the lean
{event: false, rev} envelope: a new dart reaches the tablet through the rev-gap re-read of /status,
and that path never reported a paint — the decision log held six darts and no `client_shown`,
from the board's own page. These tests serve the page exactly that shape.
Standing rule: HTTP, DOM ids, user-visible text only — never app globals."""
import json
from urllib.parse import urlparse

from playwright.sync_api import expect


def _base(page):
    u = urlparse(page.url)
    return "%s://%s" % (u.scheme, u.netloc)


def _dart(score="T20", source="step3", x=0.0, y=103.0):
    return {"confirmed_mm": {"x": x, "y": y}, "proposed_mm": {"x": x, "y": y}, "source": source,
            "confidence": 0.95, "bounce": False, "score": score, "sector": 20, "ring": "triple"}


class _Board:
    """The real board's /status, with the rev and the darts this test says; /poll lean, like a
    board whose DecisionWorker owns the loop."""

    def __init__(self, page):
        self.rev, self.held, self.online = 1000, [], None
        self.shown = []
        page.route("**/status", self._status)
        page.route("**/poll*", self._poll)
        page.route("**/client/shown", self._shown)

    def _status(self, route):
        resp = route.fetch()
        body = resp.json()
        body.update({"rev": self.rev, "held": self.held, "batch": True})
        if self.online is not None:
            body["online"] = self.online
        route.fulfill(response=resp, json=body)

    def _poll(self, route):
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"event": False, "rev": self.rev, "motion": False, "fps": {}}))

    def _shown(self, route):
        self.shown.append(json.loads(route.request.post_data or "{}"))
        route.fulfill(status=200, content_type="application/json", body='{"ok": true}')

    def land(self, *darts):
        self.held = self.held + list(darts)
        self.rev += 1


def _start(page):
    r = page.request.post(_base(page) + "/game/new", headers={"Content-Type": "application/json"},
                          data=json.dumps({"mode": "x01", "player": "ann",
                                           "config": {"players": ["ann"], "start": 501}}))
    assert r.ok, r.text()
    board = _Board(page)
    page.reload(wait_until="domcontentloaded")
    page.wait_for_function(
        "() => getComputedStyle(document.getElementById('start')).display === 'none'",
        timeout=10_000)
    return board


def test_a_dart_that_arrives_through_the_rev_gap_reports_its_paint(ui):
    board = _start(ui)
    ui.wait_for_timeout(600)                       # the page has drawn the empty visit
    assert board.shown == [], "the first paint after a load is no new dart"
    board.land(_dart())
    expect(ui.get_by_role("button", name="T20")).to_be_visible(timeout=5_000)   # it did paint
    for _ in range(40):
        if board.shown:
            break
        ui.wait_for_timeout(100)
    assert len(board.shown) == 1, board.shown
    rep = board.shown[0]
    assert rep["held_n"] == 1 and rep["rev"] == board.rev
    assert rep.get("relayed") in (None, False)
    board.land(_dart("S20", y=80.0))
    for _ in range(40):
        if len(board.shown) > 1:
            break
        ui.wait_for_timeout(100)
    assert [r["held_n"] for r in board.shown] == [1, 2]


def test_a_dart_typed_in_by_hand_is_no_paint_report(ui):
    """➕ is the player's own tap: its "paint" says nothing about detection."""
    board = _start(ui)
    ui.wait_for_timeout(600)
    board.land(_dart(source="manual-add"))
    ui.wait_for_timeout(1500)
    assert board.shown == []


def test_the_opponents_darts_are_reported_apart(ui):
    """Online, the opponent's darts arrive through the hub, not this board's detection: their
    paint is reported marked `relayed`, so the lag analysis never mixes the two."""
    board = _start(ui)
    board.online = {"bound": True, "match_id": "m-paint", "hub_status": "live", "is_my_turn": False,
                    "name": "ann", "slot": 0, "headless_game_ui": True,
                    "open_visit": {"seat": 1, "darts": []}}
    board.rev += 1
    ui.wait_for_timeout(1200)
    assert board.shown == []
    board.online = {**board.online, "open_visit": {"seat": 1, "darts": [
        {"score": "T20", "ring": "triple", "sector": 20, "x": 0.0, "y": 103.0}]}}
    board.rev += 1
    expect(ui.get_by_role("button", name="T20")).to_be_visible(timeout=5_000)   # it did paint
    for _ in range(40):
        if board.shown:
            break
        ui.wait_for_timeout(100)
    assert len(board.shown) == 1, board.shown
    assert board.shown[0]["relayed"] is True and board.shown[0]["held_n"] == 1
