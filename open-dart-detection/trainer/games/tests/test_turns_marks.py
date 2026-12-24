"""The shared game primitives: marks (trainer.games.marks) and seat rotation (trainer.games.turns)."""
from trainer.games.base import GameEvent, Throw
from trainer.games.marks import MARKS_TO_CLOSE, marks_from_throw
from trainer.games.turns import SeatRotation


def test_marks_from_throw_counts_rings_and_the_bull():
    targets = [20, 19, "Bull"]
    assert marks_from_throw(Throw("S20", 20, "single"), targets) == (20, 1, 20)
    assert marks_from_throw(Throw("D19", 19, "double"), targets) == (19, 2, 38)
    assert marks_from_throw(Throw("T20", 20, "triple"), targets) == (20, 3, 60)
    assert marks_from_throw(Throw("25", 7, "25"), targets) == ("Bull", 1, 25)
    assert marks_from_throw(Throw("BULL", 7, "bull"), targets) == ("Bull", 2, 50)
    assert MARKS_TO_CLOSE == 3


def test_marks_from_throw_ignores_misses_other_numbers_and_an_unplayed_bull():
    assert marks_from_throw(Throw("MISS", 20, "miss"), [20]) == (None, 0, 0)   # the wedge is no mark
    assert marks_from_throw(Throw("T5", 5, "triple"), [20, 19]) == (None, 0, 0)
    assert marks_from_throw(Throw("BULL", 3, "bull"), [20, 19]) == (None, 0, 0)  # Tic-Tac-Toe's grid


class _Table(SeatRotation):
    def __init__(self, n=3, skip=None):
        self.players = ["p%d" % i for i in range(n)]
        self.cur, self.dart_in_visit, self._last_thrower, self._over = 0, 0, None, False
        self.ended = 0
        self.skip = skip

    def _next_seat(self, i):
        j = (i + 1) % len(self.players)
        return (j + 1) % len(self.players) if j == self.skip else j

    def _on_visit_end(self):
        self.ended += 1

    def dart(self):
        self._last_thrower = self.cur
        self.dart_in_visit += 1
        return self._maybe_rotate([])


def test_a_full_visit_passes_the_turn_once_and_the_pull_after_it_is_a_no_op():
    g = _Table()
    assert g.dart() == [] and g.dart() == []
    evs = g.dart()
    assert evs == [GameEvent("round_complete", {"next_player": "p1"})]
    assert g.cur == 1 and g.dart_in_visit == 0 and g.ended == 1
    assert g.display_current == 0                  # the display holds on the thrower until the pull
    g.new_visit()
    assert g.cur == 1 and g.ended == 1             # no second rotation
    assert g.display_current == 1 and g.display_current_player == "p1"


def test_a_pull_after_one_dart_ends_the_visit_and_commit_visit_end_keeps_the_display():
    g = _Table()
    g.dart()
    g.commit_visit_end()
    assert g.cur == 1 and g.ended == 1 and g.display_current == 0
    g.dart()
    g.new_visit()
    assert g.cur == 2 and g.display_current == 2


def test_next_seat_hook_and_a_finished_game_does_not_rotate():
    g = _Table(skip=1)
    g.dart()
    g.new_visit()
    assert g.cur == 2
    g._over = True
    g.dart_in_visit = 2
    g.new_visit()
    assert g.cur == 2 and g.current_player is None and g.display_current_player is None
