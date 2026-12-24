"""The leaderboards on a tablet held upright (SM-T510 at 800 px wide): the time tabs read
"All-…" and "Mo…" beside the scope tabs (no text ever leaves its box)."""
from playwright.sync_api import expect


def test_no_tab_is_cut_off_on_a_portrait_tablet(ui):
    ui.set_viewport_size({"width": 800, "height": 1280})
    if ui.locator("#user-pane").is_visible():
        ui.click("#user-close")
    ui.click("#show-lb")
    expect(ui.locator("#lb-pane")).to_be_visible()
    for row in ("#lb-scope", "#lb-time"):
        cut = ui.evaluate("""sel => Array.from(document.querySelectorAll(sel + ' > button'))
            .filter(b => b.scrollWidth > b.clientWidth).map(b => b.textContent)""", row)
        assert cut == [], "%s cuts off %s" % (row, cut)
    assert ui.locator("#lb-time > button").count() == 4
