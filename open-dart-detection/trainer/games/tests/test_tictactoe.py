"""Tic-Tac-Toe — 3×3 grid of board numbers; S/D/T marks claim a square; 3-in-a-row wins."""
from trainer.games.base import Throw
from trainer.games.tictactoe import DEFAULT_GRID, TicTacToe, winning_lines
from trainer.games.registry import make_game, modes


def S(n): return Throw("S%d" % n, n, "single")
def D(n): return Throw("D%d" % n, n, "double")
def T(n): return Throw("T%d" % n, n, "triple")
MISS = Throw("MISS", 0, "miss")


def g(players=None, **kw):
    return make_game("tictactoe", {"players": players or ["Ann", "Bob"], **kw})


def test_registered():
    assert "tictactoe" in modes()
    assert TicTacToe.name == "tictactoe"


def test_default_grid_nine_unique():
    assert len(DEFAULT_GRID) == 9
    assert len(set(DEFAULT_GRID)) == 9
    assert all(1 <= n <= 20 for n in DEFAULT_GRID)


def test_player_bounds():
    assert len(g(["A", "B"]).players) == 2
    try:
        TicTacToe.init({"players": ["A"]})
        assert False
    except ValueError:
        pass
    # FFA 3–4 not supported — only 2 or teams
    try:
        TicTacToe.init({"players": ["A", "B", "C"]})
        assert False
    except ValueError:
        pass


def test_marks_single_double_triple():
    game = g()
    # DEFAULT_GRID[0] gets S=1
    n0 = game.grid[0]
    game.apply_throw(S(n0))
    assert game.marks[0][0] == 1
    game.apply_throw(D(n0))
    assert game.marks[0][0] == 3
    assert game.owner[0] == 0          # Ann claimed


def test_claim_and_three_in_a_row_wins():
    game = g()
    # Force Ann to claim first row (cells 0,1,2)
    for cell in (0, 1, 2):
        game.marks[0][cell] = 3
        game.owner[cell] = 0
    # Trigger win check via a miss that still evaluates
    game._check_win()
    assert game.is_over
    assert game._winner == 0


def test_draw_when_full_no_line():
    game = g()
    # Checkerboard that has no 3-in-a-row
    owners = [0, 1, 0, 1, 0, 1, 1, 0, 1]
    for i, o in enumerate(owners):
        game.owner[i] = o
        game.marks[o][i] = 3
    game._check_win()
    assert game.is_over
    assert game._winner is None
    assert game.state().get("draw") is True


def test_winning_lines_cover_rows_cols_diags():
    assert len(winning_lines()) == 8


def test_teams_shared_marks():
    teams = [["Ann", "Cat"], ["Bob", "Dan"]]
    game = TicTacToe.init({
        "players": ["Ann", "Bob", "Cat", "Dan"],
        "teams": teams,
    })
    assert game.teams == teams
    assert game.players == ["Ann", "Bob", "Cat", "Dan"]
    n0 = game.grid[0]
    game.apply_throw(T(n0))          # Ann closes for team 0
    assert game.owner[0] == 0
    assert game.marks[0][0] >= 3


def test_scoreboard_state():
    game = g()
    sb = game.scoreboard()
    assert "value" in sb
    st = game.state()
    assert st["game"] == "tictactoe"
    assert st["grid"] == list(DEFAULT_GRID)
    assert len(st["owner"]) == 9