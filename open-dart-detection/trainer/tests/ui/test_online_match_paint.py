"""When the board is bound to a hub match, remaining/legs paint on the online card.

The adapter is matchViewFromTrainer (already unit-tested). This drives the
shipped tablet path: /status|/poll → renderView → #match-ui-root.
"""
import json
import re
from typing import Any

from playwright.sync_api import expect


_BOUND: dict[str, Any] = {
    "rev": 1,
    "mode": "match501",
    "player": "ann",
    "is_over": False,
    "batch": True,
    "held": [],
    "state": {
        "game": "match501",
        "players": ["ann", "Owen"],
        "remaining": [301, 140],
        "legs": [1, 2],
        "current": 1,
        "current_player": "Owen",
        "display_current": 1,
        "display_current_player": "Owen",
        "legs_to_win": 3,
        "score": 140,
        "darts": [6, 12],
        "three_dart_avg": [100.0, 90.3],
        "is_over": False,
    },
    "online": {
        "bound": True,
        "match_id": "m-paint",
        "hub_status": "live",
        "is_my_turn": False,
        "name": "ann",
        "play_url": "https://ocdarts.com/match/m-paint",
        "headless_game_ui": True,
    },
    "calibration": {"id": None, "drift": None, "orientation_confirmed": True,
                    "orientation_unconfirmed_cams": []},
}


def test_bound_match_paints_shared_remaining_on_the_board(ui):
    body = json.dumps(_BOUND)

    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=body)

    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)
    ui.reload(wait_until="domcontentloaded")
    root = ui.locator("#match-ui-root")
    expect(root).to_be_visible(timeout=10_000)
    expect(root.locator("[data-mu-seat='0'] [data-mu='remaining']")).to_have_text("301")
    expect(root.locator("[data-mu-seat='1'] [data-mu='remaining']")).to_have_text("140")
    expect(root.locator("[data-mu-seat='0'] [data-mu='player-name']")).to_have_text("ann")
    expect(root.locator("[data-mu-seat='1'] [data-mu='player-name']")).to_have_text("Owen")
    expect(root.locator("[data-mu-seat='0'] [data-mu='legs']")).to_have_text("(1)")
    expect(root.locator("[data-mu-seat='1'] [data-mu='legs']")).to_have_text("(2)")
    expect(root.locator("[data-mu='turn-line']")).to_contain_text("Owen")
    expect(ui.locator("#match-board")).to_be_hidden()
    text = root.inner_text().lower()
    for word in ("home", "away", "remain", "visit"):
        assert word not in text, "description leaked onto the online cards: %r" % text
    # Engine average from MatchView.threeDartAvg — not remaining/darts client maths. The leg's
    # round has its own row on both cards (darts [6, 12]: the slower counter says round 3), and the
    # legs stand before the score in brackets.
    expect(root.locator("[data-mu-seat='0'] [data-mu='avg']")).to_have_text("Ø 100.0")
    expect(root.locator("[data-mu-seat='1'] [data-mu='avg']")).to_have_text("Ø 90.3")
    expect(root.locator("[data-mu-seat='0'] [data-mu-round]")).to_have_text("Rd 3")
    expect(root.locator("[data-mu-seat='1'] [data-mu-round]")).to_have_text("Rd 3")


def test_lean_poll_does_not_blank_the_painted_scoreboard(ui):
    """Quiet /poll ticks omit `online` — the last remaining must stay."""
    payload = {"body": json.dumps(_BOUND)}

    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=payload["body"])

    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)
    ui.reload(wait_until="domcontentloaded")
    root = ui.locator("#match-ui-root")
    expect(root).to_be_visible(timeout=10_000)
    expect(root.locator("[data-mu-seat='0'] [data-mu='remaining']")).to_have_text("301")

    payload["body"] = json.dumps({"rev": 2, "event": False, "disputed": False})
    ui.wait_for_timeout(900)
    expect(root).to_be_visible()
    expect(root.locator("[data-mu-seat='0'] [data-mu='remaining']")).to_have_text("301")
    expect(root.locator("[data-mu-seat='1'] [data-mu='remaining']")).to_have_text("140")


def test_portrait_online_scoreboard_sits_against_the_visit(ui):
    """#online-banner must not grow and leave a dead gap under the two remainings.

    Portrait is the worst case: the side column is full width under the board, and
    a flex-grow banner parks the visit slots at the bottom of the leftover height.
    """
    body = json.dumps(_BOUND)

    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=body)

    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)
    ui.set_viewport_size({"width": 1200, "height": 1920})
    ui.reload(wait_until="domcontentloaded")
    root = ui.locator("#match-ui-root")
    expect(root).to_be_visible(timeout=10_000)
    rb = root.bounding_box()
    db = ui.locator("#darts").bounding_box()
    assert rb and db
    gap = db["y"] - (rb["y"] + rb["height"])
    assert 0 <= gap <= 40, "dead gap between scores and visit: %.0fpx" % gap


def test_portrait_online_session_row_stays_inside_the_viewport(ui):
    """The extra online cards used to push #newgame under the chin / Android nav.
    On a short portrait leftover the session row must stay fully on screen and
    tall enough to tap — same bar as local 501 (a ≥24px)."""
    body = json.dumps(_BOUND)

    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=body)

    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)
    # SM-T510-class leftover after browser chrome (~800×1280 minus ~180).
    ui.set_viewport_size({"width": 800, "height": 1100})
    ui.reload(wait_until="domcontentloaded")
    expect(ui.locator("#match-ui-root")).to_be_visible(timeout=10_000)
    expect(ui.locator("#online-banner")).to_be_visible()
    box = ui.locator("#newgame").bounding_box()
    assert box, "New game / End match missing"
    assert box["height"] >= 24, "session row too short to tap: %.0fpx" % box["height"]
    bottom = box["y"] + box["height"]
    assert bottom <= 1100 + 1, "session row clipped below the viewport: bottom=%.0f" % bottom
    assert box["y"] >= 0, "session row clipped above the viewport: y=%.0f" % box["y"]


def _bound_with(**extra):
    body = json.loads(json.dumps(_BOUND))
    body.update(extra)
    return json.dumps(body)


def test_bound_match_paints_held_darts_in_the_three_slots(ui):
    """Local visit: the three dart fields show T20 from held."""
    body = _bound_with(held=[{
        "score": "T20", "ring": "triple", "sector": 20,
        "confirmed_mm": {"x": 0, "y": 50}, "proposed_mm": {"x": 0, "y": 50},
        "source": "model", "confidence": 1.0, "bounce": False,
    }])

    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=body)

    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)
    ui.reload(wait_until="domcontentloaded")
    expect(ui.locator("#darts")).to_contain_text("T20", timeout=10_000)


def test_bound_match_paints_computer_visit_in_the_three_slots(ui):
    """Computer throws never enter st.held — slots read online.open_visit."""
    online = dict(_BOUND["online"])
    online["is_my_turn"] = False
    online["open_visit"] = {
        "seat": 1,
        "darts": [{"score": "T20", "ring": "triple", "sector": 20, "x": 0, "y": 50}],
    }
    body = _bound_with(held=[], online=online)

    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=body)

    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)
    ui.reload(wait_until="domcontentloaded")
    expect(ui.locator("#darts")).to_contain_text("T20", timeout=10_000)


def test_tab_resume_counts_the_hub_darts_already_in_the_visit(ui):
    """Resume (tab visible again) must read the visit the way /poll does.

    The board restarted mid-visit: the hub kept dart 1 (counted, not correctable)
    and two darts are held locally, so the visit is full and the hint says so. The
    resume path built the message from raw `held` (2 darts) and dropped the counted
    one, so waking the tab replaced "all good? just pull" with the mid-visit line.
    """
    def dart(score, sector, y):
        return {"score": score, "ring": "single", "sector": sector,
                "confirmed_mm": {"x": 0, "y": y}, "proposed_mm": {"x": 0, "y": y},
                "source": "model", "confidence": 1.0, "bounce": False}
    online = dict(_BOUND["online"])
    online.update({
        "is_my_turn": True, "slot": 0, "resumed_darts": 1,
        "open_visit": {"seat": 0, "darts": [
            {"score": "T20", "ring": "triple", "sector": 20, "x": 0, "y": 103}]},
    })
    body = _bound_with(held=[dart("S5", 5, 120), dart("S1", 1, 125)],
                       throw_in_visit=1, visit_cap=3, online=online)

    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=body)

    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)
    ui.reload(wait_until="domcontentloaded")
    msg = ui.locator("#msg")
    expect(msg).to_contain_text("all good? just pull", timeout=10_000)
    with ui.expect_request("**/status"):
        ui.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
    ui.wait_for_timeout(300)
    expect(msg).to_contain_text("all good? just pull")


def test_each_card_shows_its_own_players_round(ui):
    """A board that reports
    `seat_rounds` per player paints each card's own, not the slower player's for both."""
    bound = json.loads(json.dumps(_BOUND))
    bound["state"]["seat_rounds"] = [6, 5]
    body = json.dumps(bound)

    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=body)

    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)
    ui.reload(wait_until="domcontentloaded")
    root = ui.locator("#match-ui-root")
    expect(root).to_be_visible(timeout=10_000)
    expect(root.locator("[data-mu-seat='0'] [data-mu-round]")).to_have_text("Rd 6")
    expect(root.locator("[data-mu-seat='1'] [data-mu-round]")).to_have_text("Rd 5")
    expect(root.locator("[data-mu-seat='0'] [data-mu='avg']")).to_have_text("Ø 100.0")


def test_who_started_the_leg_is_a_dot_on_the_online_card_too(ui):
    """The online card marks the leg's starter with a dot, like who serves in tennis,
    matching the offline card."""
    bound = json.loads(json.dumps(_BOUND))
    bound["leg_starter"] = 1
    body = json.dumps(bound)

    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=body)

    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)
    ui.reload(wait_until="domcontentloaded")
    root = ui.locator("#match-ui-root")
    expect(root).to_be_visible(timeout=10_000)
    expect(root.locator("[data-mu-seat='1'] [data-mu='player-name'] .pcard-first")).to_have_count(1)
    expect(root.locator("[data-mu-seat='0'] [data-mu='player-name'] .pcard-first")).to_have_count(0)
    expect(root.locator("[data-mu-seat='1'] [data-mu='player-name']")).to_have_text("Owen")


def test_the_online_card_shows_first9_from_dart_nine(ui):
    """first 9 on every score display, under Ø."""
    bound = json.loads(json.dumps(_BOUND))
    bound["state"]["first9"] = [60.0, None]
    body = json.dumps(bound)

    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=body)

    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)
    ui.reload(wait_until="domcontentloaded")
    root = ui.locator("#match-ui-root")
    expect(root).to_be_visible(timeout=10_000)
    expect(root.locator("[data-mu-seat='0'] [data-mu-f9]")).to_have_text("F9 60.0")
    expect(root.locator("[data-mu-seat='1'] [data-mu-f9]")).to_have_text("")


def test_the_online_card_shows_the_whole_match_in_brackets(ui):
    """this leg, then the whole match in brackets."""
    bound = json.loads(json.dumps(_BOUND))
    bound["state"]["first9"] = [80.0, None]
    bound["state"]["match_avg"] = [64.8, 55.0]
    bound["state"]["match_first9"] = [77.1, 50.0]
    body = json.dumps(bound)

    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=body)

    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)
    ui.reload(wait_until="domcontentloaded")
    root = ui.locator("#match-ui-root")
    expect(root).to_be_visible(timeout=10_000)
    expect(root.locator("[data-mu-seat='0'] [data-mu='avg']")).to_have_text("Ø 100.0 (64.8)")
    expect(root.locator("[data-mu-seat='0'] [data-mu-f9]")).to_have_text("F9 80.0 (77.1)")
    expect(root.locator("[data-mu-seat='1'] [data-mu-f9]")).to_have_text("F9 (50.0)")


def _bull_waiting(mine_pulled):
    """A bound bull-off with this board's dart in. Until its pull it is this board's own visit
    (the bridge, from the start of the match): on turn, nothing to wait for. Once pulled it
    waits for the opponent."""
    b = json.loads(json.dumps(_BOUND))
    b["mode"] = "bulloff"
    b["state"] = {"game": "bulloff", "players": ["ann", "Owen"], "current": 0,
                  "current_player": "ann", "display_current": 0, "is_over": False}
    b["online"].update({"is_my_turn": not mine_pulled, "slot": 0,
                        "waiting_on": "bull_waiting" if mine_pulled else None,
                        "waiting_for": "Owen" if mine_pulled else None,
                        "bull": {"round": 1, "mine_in": True, "opponent_in": True,
                                 "mine_pulled": mine_pulled, "opponent_pulled": True,
                                 "decided": False, "mode": "bulloff_closest",
                                 "rethrow_reason": None, "last_round": None, "dart_round": 1}})
    return b


def _serve(ui, body_dict):
    body = json.dumps(body_dict)

    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=body)

    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)


def _first_paint(ui):
    """Wait until the page has painted the first /status. The fake clock only moves timers; the
    reply is real network. On a slow runner it landed AFTER run_for(), the 8 s key delay started
    counting from that late paint, and the key never came within the wait (CI, 0.11.9 pipeline:
    "✓ Confirm visit", not "Pulled"). Every bull-off state relabels the save slot
    from the page's built-in "Save throw", so that is the signal."""
    expect(ui.locator("#save")).not_to_have_text("Save throw", timeout=10_000)


def _pulled_key_shown(ui) -> bool:
    return ui.locator("#save").is_visible() and "Pulled" in (ui.locator("#save").text_content() or "")


def test_a_bull_off_waiting_on_my_pull_offers_the_pulled_key(ui):
    """The cameras never saw the bull-off pull, the match waited on
    it for good, and the screen said "pull your darts" with no key to say it was done. The key is
    a manual pull (it photographs the board as empty), so it comes once an automatic pull would
    long have happened — never the moment the dart lands."""
    ui.clock.install()
    _serve(ui, _bull_waiting(False))
    ui.reload(wait_until="domcontentloaded")
    _first_paint(ui)
    ui.clock.run_for(2000)
    assert not _pulled_key_shown(ui), "the key showed while the dart may still be in the board"
    ui.clock.run_for(9000)
    expect(ui.locator("#save")).to_contain_text("Pulled", timeout=5_000)
    # a short instruction at the title size
    expect(ui.locator("#msg")).to_contain_text("Pull your dart")


def test_no_pulled_key_once_the_hub_has_my_bull_pull(ui):
    ui.clock.install()
    _serve(ui, _bull_waiting(True))
    ui.reload(wait_until="domcontentloaded")
    _first_paint(ui)
    ui.clock.run_for(12000)
    assert not _pulled_key_shown(ui)


def test_a_held_bull_dart_is_confirmed_by_the_pull_not_by_ok(ui):
    """the bull-off lifecycle is throw → dart in → pulled; no OK step."""
    b = _bull_waiting(False)
    b["held"] = [{"score": "BULL", "x": 0.5, "y": 0.2, "ring": "bull", "sector": None}]
    ui.clock.install()
    _serve(ui, b)
    ui.reload(wait_until="domcontentloaded")
    _first_paint(ui)
    ui.clock.run_for(11000)
    expect(ui.locator("#save")).to_contain_text("Pulled", timeout=5_000)
    expect(ui.locator("#save")).not_to_contain_text("Confirm")


def test_a_three_seat_match_paints_three_cards_on_the_board(ui):
    """The board of the third player draws every seat's card,
    copies of the same card on three equal columns; a 2-seat match that follows gets two back."""
    three = json.loads(json.dumps(_BOUND))
    three["state"].update({"players": ["ann", "bob", "cam"], "remaining": [321, 501, 441],
                           "legs": [0, 0, 0], "darts": [3, 3, 1], "three_dart_avg": [180.0, 0.0, 180.0],
                           "current": 2, "current_player": "cam", "display_current": 2,
                           "display_current_player": "cam", "legs_to_win": 1, "score": 441})
    three["online"].update({"name": "cam", "slot": 2, "is_my_turn": True})
    state = {"body": json.dumps(three)}

    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=state["body"])

    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)
    ui.reload(wait_until="domcontentloaded")
    root = ui.locator("#match-ui-root")
    expect(root).to_be_visible(timeout=10_000)
    expect(root.locator("[data-mu-seat]")).to_have_count(3)
    expect(root.locator("[data-mu-seat='2'] [data-mu='player-name']")).to_have_text("cam")
    expect(root.locator("[data-mu-seat='2'] [data-mu='remaining']")).to_have_text("441")
    expect(root.locator("[data-mu-seat='0'] [data-mu='remaining']")).to_have_text("321")
    grid = root.locator("[data-mu-seat='0']").locator("xpath=..")
    expect(grid).to_have_class(re.compile(r"\bgrid-cols-3\b"))
    widths = [root.locator("[data-mu-seat='%d']" % s).bounding_box()["width"] for s in range(3)]
    assert max(widths) - min(widths) < 1.5, widths
    # back to two seats: two cards, two columns
    state["body"] = json.dumps({**_BOUND, "rev": 2})
    expect(root.locator("[data-mu-seat]")).to_have_count(2, timeout=10_000)
    expect(grid).to_have_class(re.compile(r"\bgrid-cols-2\b"))


def _tap_mode(open_visit, **over):
    online = {**_BOUND["online"], "is_my_turn": False, "open_visit": open_visit}
    return _bound_with(**{"held": [], "batch": False, "auto": False, "online": online, **over})


def test_a_board_played_by_tapping_shows_the_opponents_visit(ui_manual):
    """Its own darts are saved one by one; the opponent's still come from the match, as on every board."""
    bodies = [_tap_mode({"seat": 1, "darts": [
        {"score": "T20", "ring": "triple", "sector": 20, "x": 0, "y": 103},
        {"score": "S5", "ring": "single", "sector": 5, "x": -40, "y": 130}]})]

    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=bodies[-1])

    ui_manual.route("**/status", _ok)
    ui_manual.route("**/poll*", _ok)
    ui_manual.reload(wait_until="domcontentloaded")
    slots = ui_manual.locator("#darts .slot-val")
    expect(slots.nth(0)).to_have_text("T20", timeout=10_000)
    expect(slots.nth(1)).to_have_text("S5")
    expect(ui_manual.locator("#prev-darts circle:not(.opp-pin-ripple)")).to_have_count(2)
    expect(ui_manual.locator("#dart-score")).to_have_text("65")

    bodies.append(_tap_mode({"seat": None, "darts": []}, rev=99))      # their pull: the board is empty again
    expect(slots.nth(0)).not_to_have_text("T20", timeout=10_000)
    expect(ui_manual.locator("#prev-darts circle")).to_have_count(0)
    expect(ui_manual.locator("#dart-score")).to_be_hidden()
