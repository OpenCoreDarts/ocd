"""The after-game board card counts a dart the board missed.

A card read 100 % after a dart "Detect now" missed was added by hand. The card now
says "right first time", counts that dart against the board, and never rounds 299 of 300 up to 100.
Standing rule: HTTP, DOM ids, user-visible text only — never app globals."""
from playwright.sync_api import expect

from trainer.tests.ui.test_summary import _finish_x01, _open_recap

# One card shape: the board placed 299 darts right, a person added one it never saw
_THIS_GAME = {"throws": 8, "accepted": 8, "corrected": 0, "acceptance": 1.0, "early": True,
              "moved": 0, "moved_field": 0, "second_look": None,
              "darts": 9, "right": 8, "missed": 1, "right_first_time": 8 / 9}
_USUAL = {"throws": 299, "accepted": 299, "corrected": 0, "acceptance": 1.0, "early": False,
          "moved": 0, "moved_field": 0, "second_look": None,
          "darts": 300, "right": 299, "missed": 1, "right_first_time": 299 / 300}


def _with_card(page, this_game, usual):
    def handle(route):
        resp = route.fetch()
        body = resp.json()
        for blk in (body.get("by_player") or {}).values():
            blk["model"] = {"version": "m1", "this_game": this_game, "usual": usual,
                            "your_acceptance": usual}
        route.fulfill(response=resp, json=body)
    page.route("**/stats/run/**", handle)


def test_a_dart_added_by_hand_keeps_the_card_off_100(ui):
    _finish_x01(ui)
    _with_card(ui, _THIS_GAME, _USUAL)
    _open_recap(ui)
    card = ui.locator("#summary-model")
    expect(card).to_be_visible()
    expect(card).to_contain_text("88.8888%")
    expect(card).to_contain_text("right first time · 9 darts")
    expect(card).to_contain_text("1 the board missed")
    expect(card).to_contain_text("99.6666%")
    expect(card).to_contain_text("right first time · your last 300 darts")
    assert "100%" not in card.inner_text()


def test_a_bounce_the_board_did_not_see_is_said_apart(ui):
    """A placed dart the player turned into a bounce-out is the
    board's detection miss, not a dart moved to another field."""
    tg = {**_THIS_GAME, "throws": 7, "accepted": 6, "corrected": 1, "moved": 1, "moved_field": 1,
          "bounce_missed": 1, "darts": 9, "right": 6, "missed": 1, "right_first_time": 6 / 9}
    _finish_x01(ui)
    _with_card(ui, tg, _USUAL)
    _open_recap(ui)
    card = ui.locator("#summary-model")
    expect(card).to_contain_text("corrected by you · 1 to another field · 1 the board missed · 1 bounce it did not see")
    expect(card).to_contain_text("66.6666%")


def test_an_older_board_still_shows_its_accepted_card(ui):
    """A board from before sends no right-first-time figures; the hosted page, which is
    newer, shows its card as it always did."""
    old_game = {k: v for k, v in _THIS_GAME.items() if k not in ("darts", "right", "missed", "right_first_time")}
    old_usual = {k: v for k, v in _USUAL.items() if k not in ("darts", "right", "missed", "right_first_time")}
    _finish_x01(ui)
    _with_card(ui, old_game, old_usual)
    _open_recap(ui)
    card = ui.locator("#summary-model")
    expect(card).to_contain_text("accepted · 8 darts")
    expect(card).to_contain_text("accepted · your last 299 darts")
    assert "the board missed" not in card.inner_text()
