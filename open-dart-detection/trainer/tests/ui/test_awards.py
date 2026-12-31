"""The awards at the end of a tournament, on its page and on a phone that follows it."""
import json

import pytest
from playwright.sync_api import expect

from trainer.tests.test_tournament_recovery import _mm

ORDER = [("Ann", "Bob"), ("Ann", "Maximilian"), ("Dan", "Ann"), ("Bob", "Maximilian"), ("Bob", "Dan"), ("Maximilian", "Dan")]


@pytest.fixture
def finished(live_server, page):
    """A small round robin that Ann wins although Dan, last, beat them with a 160 checkout."""
    def post(path, **body):
        r = page.request.post(live_server + path, headers={"Content-Type": "application/json"}, data=json.dumps(body))
        assert r.ok, "%s: %s" % (path, r.text())
        return r.json()

    def visit(*darts):
        for d in darts:
            post("/throw", confirmed_mm=_mm(d))
        post("/visit/new")

    tid = post("/tournament/new", name="Friday", format="round_robin", legs_to_win=1, ranked=False, starter_mode="off",
               start=170, draw=True, entrants=[{"name": n} for n in ("Ann", "Bob", "Maximilian", "Dan")])["tournament_id"]
    for winner, loser in ORDER:
        t = page.request.get(live_server + "/tournament/" + tid).json()
        name = {i: e["name"] for i, e in t["entrants"].items()}
        slot = next(s for s in t["playable_slots"] if {name[s["a"]], name[s["b"]]} == {winner, loser})
        post("/tournament/%s/match/start" % tid, slot_id=slot["slot_id"])
        first, last = (("S10", "MISS", "MISS"), ("T20", "T20", "D20")) if winner == "Dan" else (("T20", "S20", "S20"), ("S10", "D10", "D20"))
        if name[slot["a"]] == loser:
            visit("MISS", "MISS", "MISS")
        visit(*first)
        visit("MISS", "MISS", "MISS")
        visit(*last)
    post("/game/abandon")                            # "New game" on the last result
    return tid


@pytest.mark.parametrize("size", [(390, 844), (1280, 800)], ids=lambda s: "%dx%d" % s)
@pytest.mark.parametrize("where", ["phone", "page"])
def test_the_awards_stand_under_the_winner(finished, live_server, page, where, size):
    page.set_viewport_size({"width": size[0], "height": size[1]})
    if where == "phone":
        page.goto(live_server + "/?viewer=1&follow=" + finished, wait_until="domcontentloaded")
        box = page.locator("#follow-table")
    else:
        page.goto(live_server, wait_until="domcontentloaded")
        page.click("#view-tournaments")
        page.get_by_text("Friday").first.click()
        box = page.locator("#t-standings")
    tiles = box.locator(".tp-awards > div")
    expect(tiles).to_have_count(3, timeout=10_000)
    said = [t.inner_text().split("\n") for t in tiles.all()]
    assert said == [["Highest checkout", "160", "Dan"], ["Biggest visit", "160", "Dan"],
                    ["Biggest surprise", "Dan", "beat Ann, the winner"]]
    assert box.evaluate("(b) => b.scrollWidth <= b.clientWidth")
    crown, first, row = (box.locator(s).first.bounding_box()["y"] for s in ("text=tournament winner", ".tp-awards", "text=Standings"))
    assert crown < first < row, "the winner first, then the awards, then the table"
