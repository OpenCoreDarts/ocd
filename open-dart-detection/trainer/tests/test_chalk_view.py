"""The status envelope's `chalk`: the x01 chalkboard, read from the board's own stats store."""
from __future__ import annotations

import math

import pytest

from calibration.board_geometry import score_parts


def _mm(score: str) -> dict:
    for r in (3, 10, 60, 103, 130, 166, 190):
        for deg in range(0, 360, 3):
            x, y = r * math.cos(math.radians(deg)), r * math.sin(math.radians(deg))
            if score_parts(x, y)[0] == score:
                return {"x": x, "y": y}
    raise AssertionError("no point scores %s" % score)


def _visit(cl, darts, pull=True):
    for d in darts:
        r = cl.post("/review/add", json={"contact_mm": _mm(d)})
        assert r.status_code == 200, r.text
    assert cl.post("/visit/commit").status_code == 200
    if pull:
        assert cl.post("/visit/new").status_code == 200


_MATCH = {"players": ["Alice", "Owen"], "legs_to_win": 2, "start": 301, "ranked": False,
          "starter_mode": "off", "leg_starter": 0}


def test_a_match_shows_each_pulled_visit_and_a_bust(mk_client):
    cl = mk_client(batch_review=True)
    assert cl.post("/game/new", json={"mode": "match501", "player": "Alice",
                                      "config": _MATCH}).status_code == 200
    _visit(cl, ["T20", "T20", "T20"])       # Alice 121
    _visit(cl, ["S20", "S20", "S20"])       # Owen 241
    _visit(cl, ["T20", "T20", "S1"])        # Alice: 61, then 1 left — bust
    chalk = cl.get("/status").json()["chalk"]
    assert chalk["leg"] == 1
    alice, owen = chalk["cols"]
    assert (alice["name"], alice["start"]) == ("Alice", 301)
    assert [r[:3] for r in alice["rows"]] == [[180, 121, 0], [0, 121, 1]]
    assert [r[:3] for r in owen["rows"]] == [[60, 241, 0]]


def test_the_chalk_says_the_out_rule_that_decides_the_finish_range(mk_client):
    """The board strikes the last score where a checkout exists, and which numbers
    have one depends on the out rule."""
    cl = mk_client(batch_review=True)
    for cfg, out in (({"start": 501}, "double"), ({"start": 501, "double_out": False}, "straight")):
        assert cl.post("/game/new", json={"mode": "x01", "player": "solo", "config": cfg}).status_code == 200
        assert cl.get("/status").json()["chalk"]["out"] == out


def test_the_visit_appears_when_the_darts_are_pulled(mk_client):
    cl = mk_client(batch_review=True)
    assert cl.post("/game/new", json={"mode": "x01", "player": "solo",
                                      "config": {"start": 501}}).status_code == 200
    _visit(cl, ["T20", "T20", "T20"], pull=False)
    assert cl.get("/status").json()["chalk"]["cols"][0]["rows"] == []
    assert cl.post("/visit/new").status_code == 200
    assert [r[:3] for r in cl.get("/status").json()["chalk"]["cols"][0]["rows"]] == [[180, 321, 0]]


def test_the_board_is_read_again_only_when_the_store_was_written(mk_client):
    """/poll asks every second; the throws are read when a dart was stored, not per poll."""
    cl = mk_client(batch_review=True)
    cl.post("/game/new", json={"mode": "x01", "player": "solo", "config": {"start": 501}})
    _visit(cl, ["S20", "S20", "S20"])
    stats = cl.app.state.ctx.stats
    reads = []
    real = stats.throws_for_runs
    stats.throws_for_runs = lambda *a, **k: (reads.append(1), real(*a, **k))[1]
    try:
        for _ in range(5):
            assert [r[:3] for r in cl.get("/status").json()["chalk"]["cols"][0]["rows"]] == [[60, 441, 0]]
    finally:
        stats.throws_for_runs = real
    assert len(reads) <= 1, "the stats store was read %d times for 5 polls" % len(reads)


def test_other_games_have_no_chalkboard(mk_client):
    cl = mk_client(batch_review=True)
    assert cl.get("/status").json()["chalk"] is None
    cl.post("/game/new", json={"mode": "count_up", "player": "solo",
                               "config": {"players": ["solo"], "rounds": 3}})
    assert cl.get("/status").json()["chalk"] is None


class _Port:
    """A match plugin as the board sees it. `chalk` is optional on a port."""

    def __init__(self, live=True, last_match=None):
        self._live, self._last = live, last_match

    def live(self):
        return self._live

    def allows_scoring(self):
        return True

    def public_status(self):
        return {"bound": True} if self._live else {"bound": False, "last_match": self._last}

    def __getattr__(self, name):                 # on_throw, on_visit_pull, … — not under test
        if name.startswith("on_") or name == "holds_darts":
            return lambda *a, **k: None
        raise AttributeError(name)


def _solo_with_a_visit(cl):
    cl.post("/game/new", json={"mode": "x01", "player": "solo", "config": {"start": 501}})
    _visit(cl, ["S20", "S20", "S20"])


def test_a_plugin_match_without_its_own_board_shows_none(mk_client):
    """An online match keeps only this board's darts locally — half a board is worse than none."""
    cl = mk_client(batch_review=True)
    _solo_with_a_visit(cl)
    assert cl.get("/status").json()["chalk"] is not None
    cl.app.state.ctx.match_port = _Port(live=True)
    assert cl.get("/status").json()["chalk"] is None
    # released, nothing finished on the board: the local game has its board back
    cl.app.state.ctx.match_port = _Port(live=False, last_match={"match_id": "m1"})
    assert cl.get("/status").json()["chalk"] is not None


class _ChalkPort(_Port):
    """A match plugin that keeps a chalk board of its own."""
    board: dict | None = None

    def __init__(self, live=True):
        super().__init__(live)
        self.asked = []

    def chalk(self, run_id):
        self.asked.append(run_id)
        return self.board


def test_a_plugin_answers_for_its_own_run_and_leaves_the_rest_local(mk_client):
    cl = mk_client(batch_review=True)
    _solo_with_a_visit(cl)
    board = {"leg": 1, "cols": [{"name": "A", "start": 501, "n": 0, "rows": []},
                                {"name": "B", "start": 501, "n": 1, "rows": [[60, 441, 0]]}]}
    port = _ChalkPort(live=True)
    port.board = board
    cl.app.state.ctx.match_port = port
    assert cl.get("/status").json()["chalk"] == board
    assert port.asked and port.asked[-1] == cl.app.state.ctx.st.run_id
    port.board = {}                              # mine, nothing to show
    assert cl.get("/status").json()["chalk"] is None
    port.board = None                            # not my run
    assert [r[:3] for r in cl.get("/status").json()["chalk"]["cols"][0]["rows"]] == [[60, 441, 0]]


@pytest.mark.parametrize("mode,more", [("x01", {}), ("match501", {"legs": 2, "ranked": False, "starter_mode": "off"})],
                         ids=["one game", "with legs"])
def test_a_pair_has_one_sheet_with_the_visits_of_both(mk_client, mode, more):
    """Two against two is two scores. The sheet showed the first partners' visits only, or the
    other pair's among them, so its numbers left did not add up."""
    cl = mk_client(batch_review=True)
    r = cl.post("/game/new", json={"mode": mode, "config": {
        "players": ["Ann", "Bob", "Cat", "Dan"], "teams": [["Ann", "Cat"], ["Bob", "Dan"]],
        "start": 501, **more}})
    assert r.status_code == 200, r.text
    for darts in (["T20"] * 3, ["S1"] * 3, ["T19"] * 3, ["S2"] * 3, ["S20"] * 3):
        _visit(cl, darts)
    cols = cl.get("/status").json()["chalk"]["cols"]
    assert [c["name"] for c in cols] == ["Ann + Cat", "Bob + Dan"]
    assert [[row[:2] for row in c["rows"]] for c in cols] == [
        [[180, 321], [171, 150], [60, 90]], [[3, 498], [6, 492]]]
    assert [c["darts"] for c in cols] == [9, 6]
