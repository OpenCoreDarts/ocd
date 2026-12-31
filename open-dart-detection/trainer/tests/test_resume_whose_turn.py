"""A game put back after a restart: the pull is known, so the right player is up."""
import pytest
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.tests.conftest import StubMonitor, _blank_frames

S20 = {"x": 0.0, "y": 135.0}
PAIRS = {"players": ["ann", "bob", "cat", "dan"], "teams": [["ann", "cat"], ["bob", "dan"]]}
GAMES = [
    ("x01", {"players": ["ann", "bob", "cat"], "start": 501}),
    ("count_up", {"players": ["ann", "bob", "cat"]}),
    ("cricket", {"players": ["ann", "bob", "cat"]}),
    ("party501", {"players": ["ann", "bob", "cat"], "start": 501}),
    ("party501", {**PAIRS, "start": 501}),
]


class Board:
    """A board whose darts wait on the card until the pull; `again()` is the board after a restart."""

    def __init__(self, folder, review=True):
        self.folder, self.review = str(folder), review
        self.cl = TestClient(create_app(self.folder, capture_fn=_blank_frames, ts_fn=lambda: "1",
                                        monitor=StubMonitor(), batch_review=review))
        self.st = self.cl.app.state.ctx.st

    def ok(self, path, **body):
        r = self.cl.post(path, json=body)
        assert r.status_code == 200, r.text
        return r.json()

    def start(self, mode, cfg):
        return self.ok("/game/new", mode=mode, player=cfg["players"][0], config=cfg)

    def dart(self, n=1):
        for _ in range(n):
            if self.review:
                self.ok("/review/add", contact_mm=S20)
            else:
                self.ok("/throw", confirmed_mm=S20)

    def visit(self, n=3):
        self.dart(n)
        self.ok("/visit/new")

    def seen_pull(self):
        """The cameras see the pull: only such a one can be taken back."""
        self.cl.app.state.test_hooks["pipe"].do_takeout(_blank_frames(), "pull", {"empty_change": 0})

    def again(self):
        new = Board(self.folder, self.review)
        new.ok("/game/resume", run_id=self.st.run_id)
        return new

    @property
    def up(self):
        return self.st.game.players[self.st.game.cur]

    @property
    def rows(self):
        st, stats = self.st, self.cl.app.state.ctx.stats
        runs = [g["run_id"] for g in stats.active_games() if g["run_id"].startswith(st.run_id)]
        return [t["pulls"] for t in stats.throws_for_runs(runs)]


@pytest.fixture
def board(tmp_path):
    return Board(tmp_path)


@pytest.mark.parametrize("mode, cfg", GAMES)
@pytest.mark.parametrize("darts", [3, 2])
def test_the_next_player_is_up_after_a_restart(board, mode, cfg, darts):
    board.start(mode, cfg)
    board.visit(darts)
    assert board.up == "bob"
    new = board.again()
    assert (new.up, new.st.throw_in_visit) == ("bob", 0)
    assert new.st.game.state() == board.st.game.state()
    new.visit()
    board.visit()
    assert new.up == board.up != "bob" and new.st.game.state() == board.st.game.state()


def test_a_confirmed_visit_still_waits_for_its_pull(board):
    board.start("party501", GAMES[3][1])
    board.dart(3)
    board.ok("/visit/commit")
    assert board.up == "ann" and board.rows == [0, 0, 0]
    new = board.again()
    assert (new.up, new.st.throw_in_visit) == ("ann", 3), "the board shows the pull"
    new.ok("/visit/new")
    assert (new.up, new.st.throw_in_visit) == ("bob", 0)
    assert new.again().up == "bob"


def test_the_match_of_two_does_not_change_sides_twice(board):
    board.start("match501", {"players": ["ann", "bob"], "legs": 2})
    for darts, up in ((3, "bob"), (2, "ann"), (3, "bob")):
        board.visit(darts)
        assert board.up == board.again().up == up


def test_a_pull_taken_back_is_not_counted(board):
    board.start("x01", GAMES[0][1])
    board.dart(3)
    board.seen_pull()
    assert board.up == "bob"
    board.ok("/visit/resume")
    assert board.up == "ann" and board.rows == []
    board.ok("/visit/new")
    assert board.rows == [0, 0, 1] and board.again().up == "bob"


def test_a_pull_of_darts_booked_at_once_can_be_taken_back_too(tmp_path):
    board = Board(tmp_path, review=False)
    board.start("x01", GAMES[0][1])
    board.dart(3)
    board.seen_pull()
    assert board.rows == [0, 0, 1]
    board.ok("/visit/resume")
    assert board.rows == [0, 0, 0]
    new = board.again()
    assert (new.up, new.st.throw_in_visit) == ("ann", 3)


def test_a_pull_without_a_dart_passes_the_turn_after_a_restart_too(tmp_path):
    board = Board(tmp_path, review=False)
    board.start("party501", GAMES[3][1])
    board.visit()
    board.ok("/visit/new")                          # bob's board is reset: cat is up
    assert board.up == "cat" and board.again().up == "cat"
    board.ok("/game/skip")
    board.visit()                                   # ann
    assert board.again().st.game.state() == board.st.game.state()


def test_a_game_from_before_pulls_were_kept_opens_as_it_did(board):
    board.start("x01", GAMES[0][1])
    board.visit()
    board.visit()
    stats = board.cl.app.state.ctx.stats
    with stats._lock, stats._db:
        stats._db.execute("UPDATE throws SET pulls=NULL")
    assert board.again().up == "bob", "nothing says whether the last visit was pulled"
