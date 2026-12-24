"""The chalkboard's rows, from stored throws (trainer/stats/chalk.py)."""
from __future__ import annotations

from trainer.stats.chalk import MAX_ROWS, columns


def _t(score, round_idx, *, run="g", **ctx):
    return {"run_id": run, "round_idx": round_idx, "score": score, "voided": 0, "context": ctx}


def _visit(darts, round_idx, visit_start=None, **kw):
    ctx = {} if visit_start is None else {"visit_start": visit_start}
    run = kw.pop("run", "g")
    return [_t(d, round_idx, run=run, **ctx, **kw) for d in darts]


def _r(col):
    """scored, left, bust of each row (the darts are tested on their own)."""
    return [r[:3] for r in col["rows"]]


def test_a_visit_is_one_row_of_scored_and_left():
    cols = columns(_visit(["T20", "T20", "T20"], 1, 501) + _visit(["S20", "S5", "S1"], 2, 321),
                   ["Alice"], 501)
    assert cols == [{"name": "Alice", "start": 501, "n": 2,
                     "rows": [[180, 321, 0, ["T20", "T20", "T20"]], [26, 295, 0, ["S20", "S5", "S1"]]],
                     "darts": 6, "avg": 103.0, "first9": 103.0, "dbl": [0, 0]}]


def test_a_bust_scores_nothing_and_leaves_the_number_where_it_was():
    """The darts before the busting one were stored as counted; the visit view zeroes them."""
    throws = _visit(["T20"], 1, 121) + [_t("T20", 1, visit_start=121, bust=True)] \
        + _visit(["S1"], 1, 121) + _visit(["S20", "S20", "S20"], 2, 121)
    assert _r(columns(throws, ["Alice"], 301)[0]) == [[0, 121, 1], [60, 61, 0]]


def test_the_visit_still_on_the_board_is_not_written_yet():
    throws = _visit(["T20", "T20", "T20"], 1, 501) + _visit(["S20"], 2, 321)
    assert _r(columns(throws, ["Alice"], 501, open_round=2)[0]) == [[180, 321, 0]]
    assert len(columns(throws, ["Alice"], 501)[0]["rows"]) == 2


def test_an_undone_dart_is_not_on_the_board():
    throws = _visit(["T20", "T20"], 1, 501)
    throws.append({**_t("T20", 1, visit_start=501), "voided": 1})
    assert _r(columns(throws, ["Alice"], 501)[0]) == [[120, 381, 0]]


def test_a_race_files_each_player_under_their_own_run():
    throws = _visit(["T20", "T20", "T20"], 1, 501, run="g-p0") \
        + _visit(["S1", "S1", "S1"], 2, 501, run="g-p1")
    a, b = columns(throws, ["Alice", "Owen"], 501)
    assert _r(a) == [[180, 321, 0]] and _r(b) == [[3, 498, 0]]


def test_earlier_legs_are_one_line_on_the_column_and_absent_when_there_are_none():
    """The board's wire keeps the running leg's rows. Earlier legs ride as a summary
    (leg, darts, at a double), and only when there is one — an empty key would change
    the column a one-leg game already sends."""
    from trainer.stats.chalk import view

    throws = (_visit(["T20", "T20", "T20"], 1, 501, thrower="Alice", leg=1)
              + _visit(["D16"], 2, 321, thrower="Alice", leg=1, at_double=True, won=True)
              + _visit(["S20", "S20", "S20"], 3, 501, thrower="Owen", leg=1)
              + _visit(["S20", "S20", "S20"], 4, 501, thrower="Alice", leg=2))

    class Sub:
        start = 501
        double_out = True

    class Game:
        base = "x01"
        legged = True
        is_over = False
        legs = [1, 0]
        players = ["Alice", "Owen"]
        games = [Sub(), Sub()]

    class Stats:
        def throws_for_runs(self, _ids):
            return throws

    chalk = view(Game(), Stats(), "g", 5)
    assert chalk is not None
    assert chalk["leg"] == 2
    alice, owen = chalk["cols"]
    assert alice["prior"] == [{"leg": 1, "darts": 4, "dbl": [1, 1], "won": True, "left": 0,
                               "avg": 159.0}]
    assert [r[3] for r in alice["rows"]] == [["S20", "S20", "S20"]]
    # Owen lost leg 1 with 441 left: the sheet must not read his 3 thrown darts as a finish
    assert owen["prior"] == [{"leg": 1, "darts": 3, "dbl": [0, 0], "won": False, "left": 441,
                              "avg": 60.0}]
    assert owen["rows"] == []

    class Solo:
        base = "x01"
        legged = False
        is_over = False
        players = ["Alice"]
        games = [Sub()]

    one = view(Solo(), Stats(), "g", 2)
    assert one is not None
    assert "prior" not in one["cols"][0]


def test_a_legged_match_shares_one_run_and_names_the_thrower():
    throws = _visit(["T20", "T20", "T20"], 1, 501, thrower="Alice", leg=1) \
        + _visit(["S1", "S1", "S1"], 2, 501, thrower="Owen", leg=1) \
        + _visit(["S20", "S20", "S20"], 3, 501, thrower="Owen", leg=2)
    a, b = columns(throws, ["Alice", "Owen"], 501, leg=1)
    assert _r(a) == [[180, 321, 0]] and _r(b) == [[3, 498, 0]]
    a, b = columns(throws, ["Alice", "Owen"], 501, leg=2)
    assert _r(a) == [] and a["start"] == 501
    assert _r(b) == [[60, 441, 0]]


def test_rows_without_the_visit_stamp_run_down_from_the_start():
    """Throws from before `visit_start` was stamped: the running number carries the column."""
    throws = _visit(["T20", "T20", "T20"], 1) + _visit(["S20", "S20", "S20"], 2)
    assert _r(columns(throws, ["Alice"], 501)[0]) == [[180, 321, 0], [60, 261, 0]]


def test_the_wire_keeps_the_newest_rows_and_says_how_many_there_were():
    throws, left = [], 501
    for i in range(MAX_ROWS + 3):
        throws += _visit(["S20", "S5", "S1"], i + 1, left)
        left -= 26
    col = columns(throws, ["Alice"], 501)[0]
    assert col["n"] == MAX_ROWS + 3 and len(col["rows"]) == MAX_ROWS
    assert col["rows"][-1][:3] == [26, left, 0]


def test_each_row_carries_its_darts_and_the_column_the_legs_numbers():
    """The tapped card's sheet: the darts of each visit, a bounce-out as BO, and
    the leg's darts, average, First 9 and darts at a double (hit, thrown)."""
    throws = _visit(["T20", "T20", "T20"], 1, 501) + _visit(["S20", "S5", "S1"], 2, 321) \
        + _visit(["S20", "S20", "S20"], 3, 295) + [{**_t("S1", 4, visit_start=235), "bounce": 1}] \
        + _visit(["D16"], 5, 32, at_double=True, won=False) + _visit(["D16"], 6, 32, at_double=True, won=True)
    col = columns(throws, ["Alice"], 501)[0]
    assert col["rows"][3][3] == ["BO"]
    assert col["darts"] == 12 and col["dbl"] == [1, 2]
    assert col["first9"] == round((180 + 26 + 60) / 9 * 3, 1)


def test_cricket_rows_say_the_darts_the_marks_and_the_points_of_each_round():
    """Cricket's sheet: a closing number reads ⊗ with the marks past it, the points are
    the stamped points before the next round minus those before this one (score variant)."""
    from trainer.stats.chalk import cricket_columns
    throws = [_t("T20", 1, thrower="Alice", points=0), _t("S20", 1, thrower="Alice", points=0),
              _t("MISS", 1, thrower="Alice", points=20),
              _t("S19", 2, thrower="Bob", points=0), _t("S19", 2, thrower="Bob", points=0),
              _t("MISS", 2, thrower="Bob", points=0),
              _t("S20", 3, thrower="Alice", points=20), _t("D18", 3, thrower="Alice", points=40),
              _t("25", 3, thrower="Alice", points=40)]
    a, b = cricket_columns(throws, ["Alice", "Bob"], now_points=[40, 0])
    assert a["rows"][0] == [["T20", "S20", "MISS"], "20 ⊗ +1", 20]
    assert a["rows"][1] == [["S20", "D18", "25"], "20 +1 · 18 ✕ · Bull /", 20]
    assert a["closed"] == [20] and a["mpr"] == 4.0 and a["darts"] == 6 and a["points"] == 40
    assert b["rows"][0] == [["S19", "S19", "MISS"], "19 ✕", 0]
    cut = cricket_columns(throws, ["Alice", "Bob"], variant="cutthroat", now_points=[0, 40])
    assert cut[0]["rows"][0][2] is None and cut[0]["points"] is None
