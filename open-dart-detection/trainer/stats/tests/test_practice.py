"""The Home practice tile and the session line on a result."""
import math

from calibration import board_model as bm
from trainer.stats import practice as P
from trainer.stats.session import session_for
from trainer.stats.store import StatsStore

NOW = 1_800_000_000.0
DAY = 86400.0


def _xy(number, r):
    a = math.radians(90.0 - 18.0 * bm.SECTOR_ORDER.index(number))
    return r * math.cos(a), r * math.sin(a)


def _throw(s, run, ts, score="S20", sector=20, ring="single", ctx=None, xy=(0.0, 130.0)):
    s.add_throw(run_id=run, round_idx=1, dart_in_visit=1, captured_ts=ts, score=score, sector=sector,
                ring=ring, x_mm=xy[0], y_mm=xy[1], proposed_mm={"x": xy[0], "y": xy[1]}, source="model",
                corrected=False, late_add=False, context=ctx or {})


def _game(s, run, mode, ts, player="ann", darts=3, config=None, finish=True, ctx=None):
    s.new_game(run, mode, config or {}, player, "rig", ts - 60)
    for i in range(darts):
        _throw(s, run, ts - darts + i, ctx=ctx)
    if finish:
        s.finish_game(run, ts, 10.0, "higher_better", {})


def _x01_d16(s, run, ts, hits, misses, player="ann"):
    s.new_game(run, "x01", {"start": 501, "double_out": True}, player, "rig", ts - 60)
    for i in range(hits + misses):
        hit = i < hits
        x, y = _xy(16, 166.0 if hit else 176.0)
        _throw(s, run, ts - 50 + i, score="D16" if hit else "MISS", sector=16 if hit else None,
               ring="double" if hit else "miss", xy=(x, y),
               ctx={"at_double": True, "double_target": "D16", "won": hit})
    s.finish_game(run, ts, 20.0, "lower_better", {})


def setup_function():
    P._cache.clear()
    P._diag_seen.clear()


def test_the_unnamed_and_a_new_player_get_no_tile(tmp_path):
    s = StatsStore(str(tmp_path))
    assert P.practice_block(s, "", now=NOW) is None
    assert P.practice_block(s, "ann", now=NOW) is None             # nothing finished yet
    _game(s, "g1", "count_up", NOW - DAY, player="anon")
    assert P.practice_block(s, "anon", now=NOW) is None            # the unnamed player


def test_last_7_days_is_rolling_and_counts_a_pass_the_board_game_once(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s, "old", "bobs_27", NOW - 8 * DAY)
    _game(s, "s1", "count_up", NOW - 6.9 * DAY)
    _game(s, "seat-n2-session-1-7-p0", "around_the_clock", NOW - DAY)
    _game(s, "seat-n2-session-1-7-p1", "around_the_clock", NOW - DAY, player="ann")
    _game(s, "sp", "bermuda", NOW - DAY)                            # Specialty: not counted
    block = P.practice_block(s, "ann", now=NOW)
    assert block is not None
    week = {w["label"]: w["n"] for w in block["last7"]}
    assert week == {"Scoring": 1, "Doubles": 0, "Around": 1, "Match": 0}


def test_an_untouched_group_is_said_in_order_doubles_scoring_match(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s, "s1", "count_up", NOW - DAY)
    block = P.practice_block(s, "ann", now=NOW)
    assert block is not None
    f = block["focus"]
    assert f["line"] == "No doubles drill in the last 7 days."
    assert f["drill"]["mode"] == "bobs_27"
    _game(s, "d1", "bobs_27", NOW - DAY + 10)
    block = P.practice_block(s, "ann", now=NOW)
    assert block is not None
    f = block["focus"]
    assert (f["line"], f["drill"]["mode"]) == ("No match game in the last 7 days.", "x01")
    s2 = StatsStore(str(tmp_path / "b"))
    _game(s2, "d1", "bobs_27", NOW - DAY)
    block = P.practice_block(s2, "ann", now=NOW)
    assert block is not None
    f = block["focus"]
    assert (f["line"], f["drill"]["mode"]) == ("No scoring drill in the last 7 days.", "count_up")


def test_all_groups_played_says_the_lowest_double_as_a_count(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s, "s1", "count_up", NOW - DAY)
    _game(s, "d1", "bobs_27", NOW - DAY)
    _x01_d16(s, "x1", NOW - 2 * DAY, 1, 21)
    block = P.practice_block(s, "ann", now=NOW)
    assert block is not None
    f = block["focus"]
    assert f["kind"] == "lowest"
    assert f["line"] == "Lowest double (last 2 games): D16 · 1 of 22"
    assert f["drill"]["label"] == "Practise D16"


def test_the_coach_line_comes_first_and_the_results_screen_line_is_reused(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s, "s1", "count_up", NOW - DAY)
    _x01_d16(s, "x1", NOW - 2 * DAY, 1, 21)
    line = {"text": "Treble 20: your darts sit 8 mm low, over 420 darts.",
            "drill": {"mode": "treble20", "label": "Practise treble 20", "config": {}}}
    P.remember_diagnosis(s, "x1", "ann", line)
    block = P.practice_block(s, "ann", now=NOW)
    assert block is not None
    f = block["focus"]
    assert f == {"kind": "coach", "line": line["text"], "drill": line["drill"]}
    # a dart written since: the remembered line is not trusted, the board reads it again
    _game(s, "s2", "count_up", NOW - 10)
    block = P.practice_block(s, "ann", now=NOW)
    assert block is not None
    assert block["focus"]["kind"] != "coach"


def test_the_cache_follows_the_board_data(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s, "s1", "count_up", NOW - DAY)
    _game(s, "d1", "bobs_27", NOW - DAY)
    _x01_d16(s, "x1", NOW - 2 * DAY, 1, 21)
    block = P.practice_block(s, "ann", now=NOW)
    assert block is not None
    assert block["focus"]["line"].endswith("D16 · 1 of 22")
    _x01_d16(s, "x2", NOW - DAY / 2, 5, 0)                          # a new game: recomputed
    block = P.practice_block(s, "ann", now=NOW)
    assert block is not None
    assert block["focus"]["line"].endswith("D16 · 6 of 27")


# --- the session line ----------------------------------------------------------------

def _dart_at(s, run, ts, player="ann"):
    _throw(s, run, ts, ctx={"thrower": player})


def test_the_session_line_shows_from_20_minutes_with_this_players_darts(tmp_path):
    s = StatsStore(str(tmp_path))
    s.new_game("m", "match501", {"players": ["ann", "bob"]}, "ann", "rig", NOW - 3000)
    for i in range(30):                                   # 25 min of darts, both players
        _dart_at(s, "m", NOW - 1500 + 50 * i, "ann" if i % 2 == 0 else "bob")
    s.new_game("early", "count_up", {}, "ann", "rig", NOW - 9000)
    _dart_at(s, "early", NOW - 5000)                      # 58 min before: another session
    mine = [t for t in s.throws("m") if t["context"]["thrower"] == "ann"]
    out = session_for(s, "ann", mine)
    assert out == {"minutes": 23, "darts": 15, "text": "session 23 min · 15 darts"}


def test_no_session_line_under_20_minutes_or_for_the_unnamed_player(tmp_path):
    s = StatsStore(str(tmp_path))
    s.new_game("g", "count_up", {}, "ann", "rig", NOW - 3000)
    for i in range(10):
        _dart_at(s, "g", NOW - 600 + 60 * i)
    assert session_for(s, "ann", s.throws("g")) is None
    s.new_game("h", "count_up", {}, "anon", "rig", NOW - 3000)
    for i in range(30):
        _dart_at(s, "h", NOW - 3000 + 100 * i, "anon")
    assert session_for(s, "anon", s.throws("h")) is None


def test_no_session_line_when_this_games_darts_are_not_on_the_board(tmp_path):
    """A recap whose darts this board does not hold (a journal-only online recap) must not count
    across the break back to an earlier session."""
    s = StatsStore(str(tmp_path))
    s.new_game("early", "count_up", {}, "ann", "rig", NOW - 9000)
    for i in range(40):
        _dart_at(s, "early", NOW - 9000 + 60 * i)          # 40 min, ended about 1 h 50 before
    elsewhere = [{"captured_ts": NOW, "context": {"thrower": "ann"}}]
    assert session_for(s, "ann", elsewhere) is None


def test_two_boards_never_share_a_cache(tmp_path):
    a, b = StatsStore(str(tmp_path / "a")), StatsStore(str(tmp_path / "b"))
    for s in (a, b):
        _game(s, "s1", "count_up", NOW - DAY)
    _game(b, "d1", "bobs_27", NOW - DAY)
    block_a = P.practice_block(a, "ann", now=NOW)
    block_b = P.practice_block(b, "ann", now=NOW)
    assert block_a is not None and block_b is not None
    assert block_a["focus"]["line"] == "No doubles drill in the last 7 days."
    assert block_b["focus"]["line"] == "No match game in the last 7 days."
    P.remember_diagnosis(a, "x1", "ann", {"text": "a's line"})
    assert (id(b), "x1", "ann") not in P._diag_seen


def test_the_lowest_double_reads_only_games_that_throw_at_doubles(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s, "s1", "count_up", NOW - DAY)
    _game(s, "d1", "bobs_27", NOW - DAY)
    _x01_d16(s, "x1", NOW - 2 * DAY, 1, 21)
    read = []
    real = s.throws
    def throws(run_id: str) -> list[dict]:
        read.append(run_id)
        return real(run_id)

    s.throws = throws
    P.practice_block(s, "ann", now=NOW)
    assert "s1" not in read and "x1" in read
