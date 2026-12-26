"""Player names are free text from OTHER rigs (Group/Global leaderboards via central), so a
hostile name must render as text — it used to go into innerHTML raw (stored XSS on every tablet
that showed the board). The same holds for every other server-supplied string that reaches an
innerHTML sink: central's leaderboard metric, the group label, the calibration verdict text.
DOM ids and user-visible text only."""
import json

from playwright.sync_api import expect

HOSTILE = '<img src=x onerror="document.body.dataset.pwned=1">evil'


def _json(body, status=200):
    def fulfill(route):
        route.fulfill(status=status, content_type="application/json", body=json.dumps(body))
    return fulfill


def _assert_inert(ui):
    """Nothing the hostile string carries was parsed into an element, and nothing ran."""
    assert ui.locator('img[src="x"]').count() == 0
    assert ui.evaluate("document.body.dataset.pwned") is None


def test_a_hostile_leaderboard_name_renders_as_text(ui):
    ui.route("**/leaderboard?*", _json({
        "entries": [{"rank": 1, "player": HOSTILE, "metric": 60, "ts": 1761600000}],
    }))
    ui.click("#show-lb")
    expect(ui.locator("#lb-pane")).to_be_visible()
    row = ui.locator("#lb-list .lb-who").first
    expect(row).to_contain_text("<img src=x")            # shown literally, as text
    assert ui.locator("#lb-list img").count() == 0        # never parsed into an element
    _assert_inert(ui)


def test_a_hostile_leaderboard_metric_renders_as_text(ui):
    """lbMetric passes a non-number metric through untouched — and on Global it is another
    rig's value, relayed by central."""
    ui.route("**/leaderboard?*", _json({
        "entries": [{"rank": 1, "player": "someone", "metric": HOSTILE, "ts": 1761600000}],
    }))
    ui.click("#show-lb")
    expect(ui.locator("#lb-list .lb-row b").first).to_contain_text("<img src=x")
    _assert_inert(ui)


def test_a_hostile_group_label_renders_as_text(ui):
    """The group label is free text; it shows in Settings and on the leaderboard's Group tab."""
    ui.route("**/settings/groups", _json({"groups": [{"hash": "abcdef0123456789", "name": HOSTILE}]}))
    # the Group tab's picker reads its labels from /leaderboard/groups
    ui.route("**/leaderboard/groups*", _json({"groups": [
        {"hash": "abcdef0123456789", "name": HOSTILE, "board": True},
        {"hash": "0123456789abcdef", "name": HOSTILE + "2", "board": False}], "default": "abcdef0123456789"}))
    if ui.locator("#user-pane").is_visible():
        ui.click("#user-close")
    ui.click("#start-settings")
    expect(ui.locator("#settings-pane")).to_be_visible()
    expect(ui.locator("#grp-list")).to_contain_text("<img src=x")
    _assert_inert(ui)
    ui.click("#settings-close")
    ui.click("#show-lb")                                  # the Group tab carries the label
    ui.locator("#lb-scope > button").nth(1).click(position={"x": 12, "y": 12})   # not on its ⚙
    expect(ui.locator("#lb-groups")).to_contain_text("<img src=x")
    expect(ui.locator("#lb-scope")).to_contain_text("<img src=x")
    _assert_inert(ui)


def test_a_hostile_calibration_verdict_renders_as_text(ui):
    """The board's words for a camera and its picture's name go into the page's markup."""
    ui.route("**/calibrate", _json({"detail": {
        "cams": [{"cam": HOSTILE, "ok": False, "error": HOSTILE, "hint": HOSTILE, "overlays": [HOSTILE],
                  "wires": HOSTILE, "why": {"code": HOSTILE, "text": HOSTILE}}],
        "limits": {"max_reproj_mm": 12},
    }}, status=422))
    ui.click("#calib-start")                              # empty rig: the wizard, not the viewer
    expect(ui.locator("#calib-body")).to_contain_text("could not be calibrated", timeout=10_000)
    expect(ui.locator("#calib-body")).to_contain_text("<img src=x")
    _assert_inert(ui)


def test_a_hostile_board_not_empty_detail_renders_as_text(ui):
    ui.route("**/calibrate", _json({"detail": HOSTILE}, status=409))
    ui.click("#calib-start")
    expect(ui.locator("#calib-body")).to_contain_text("<img src=x", timeout=10_000)
    _assert_inert(ui)
