"""The game result's cost on a board with a long history (recap performance).

On the board (495 games, 30,367 throws) one x01 result took 2.3-2.5 s on the Pi: the
recap read every earlier game's throws one query per game, the game list eight times, and the
x01 career twice. These tests hold the fix:

  * GOLDEN — on a deterministic 400-game history (`recap_history.build_history`) the recap of
    each picked run is exactly the one recorded before the change (`data/recap_golden.json`);
  * COST — the SQL statements one recap runs do not grow with the number of earlier games, and
    no recap reads the whole history: each reads its own games (career, diagnosis, the drill's
    Targets) in batches. These are the hard gate;
  * ROWS — five recaps decode fewer throw rows than five reads of the whole history. The count
    does not depend on how busy the machine is.

The golden file is the recap's output, so a deliberate change to what a result shows changes it
too: regenerate with `RECAP_GOLDEN_WRITE=1 python3 -m pytest trainer/stats/tests/test_recap_cost.py`
(from open-dart-detection/) and review the diff like code.
"""
import json
import os
import sqlite3

import pytest

from trainer.stats import recap
from trainer.stats.tests.recap_history import build_history, recap_targets

GOLDEN = os.path.join(os.path.dirname(__file__), "data", "recap_golden.json")


@pytest.fixture(scope="module")
def history(tmp_path_factory):
    return build_history(str(tmp_path_factory.mktemp("h400")), 400)


@pytest.fixture(scope="module")
def recaps(history):
    return {r: recap.build_recap(history, r) for r in recap_targets(history)}


def _plain(body):
    return json.loads(json.dumps(body, sort_keys=True))


def test_the_history_exercises_every_part_of_the_recap(history, recaps):
    """A golden that only ever saw empty parts would prove nothing about them."""
    blocks = [blk for body in recaps.values() for blk in body["by_player"].values()]
    for part in ("diagnosis", "session", "targets", "strong", "pressure"):
        assert any(blk.get(part) for blk in blocks), part
    assert any((blk.get("pressure") or {}).get("forfeit") for blk in blocks)
    assert any(blk["model"]["usual"]["throws"] == 300 for blk in blocks)
    modes = {body["mode"] for body in recaps.values()}
    assert {"x01", "match501", "cricket", "bobs_27", "around_the_clock"} <= modes
    games = history.games(include_untracked=True)
    assert any(not g["tracked"] for g in games) and any(g["status"] == "abandoned" for g in games)
    assert any(g["run_id"].endswith("-p1") for g in games)
    assert sum(1 for g in games if g["status"] == "finished" and recap._is_x01(g["mode"])
               and "ann" in [g["player"], *(g["config"].get("players") or [])]) > \
        recap.DIAGNOSIS_GAMES


def test_the_recap_is_unchanged_on_a_long_history(recaps):
    got = {r: _plain(body) for r, body in recaps.items()}
    if os.environ.get("RECAP_GOLDEN_WRITE"):
        os.makedirs(os.path.dirname(GOLDEN), exist_ok=True)
        with open(GOLDEN, "w", encoding="utf-8", newline="\n") as f:
            json.dump(got, f, sort_keys=True, indent=1)
            f.write("\n")
    with open(GOLDEN, encoding="utf-8") as f:
        want = json.load(f)
    assert sorted(got) == sorted(want)
    for r in want:
        assert got[r] == want[r], r


# --- cost --------------------------------------------------------------------------------------

class _Meter:
    """Every SQL statement and every row one recap reads, on the store's own connection — so
    the readers recap reaches through other modules (session, targets, pressure) count too."""

    def __init__(self, store):
        self.store, self.statements, self.decoded = store, [], 0

    def __enter__(self):
        conn = self.store._conn
        conn.set_trace_callback(self.statements.append)

        def counted(cur, row):
            if any(d[0] == "context" for d in cur.description):
                self.decoded += 1            # a whole throws row, its context to be decoded
            return sqlite3.Row(cur, row)
        conn.row_factory = counted
        return self

    def __exit__(self, *exc):
        conn = self.store._conn
        conn.set_trace_callback(None)
        conn.row_factory = sqlite3.Row


def _newest(store, mode):
    for g in reversed(store.games()):
        if g["status"] == "finished" and g["mode"] == mode and "-p" not in g["run_id"]:
            return g["run_id"]
    raise AssertionError("no finished %s game" % mode)


def _cost(store, run_id):
    with _Meter(store) as m:
        recap.build_recap(store, run_id)
    return len(m.statements), m.decoded


@pytest.fixture(scope="module")
def short_history(tmp_path_factory):
    return build_history(str(tmp_path_factory.mktemp("h50")), 50, seed=1)


# The most statements a recap may run, however long the board's history. Today: the game list,
# the run's own darts, the darts index of the "usual" card; per player its newest darts, one
# batch of earlier games (career, diagnosis or Targets) and the session's time window.
MAX_STATEMENTS = 12
_COST_MODES = ["x01", "match501", "cricket", "bobs_27", "around_the_clock"]


@pytest.mark.parametrize("mode", _COST_MODES)
def test_a_recap_runs_the_same_few_statements_on_a_short_and_a_long_history(
        history, short_history, mode):
    short = _cost(short_history, _newest(short_history, mode))[0]
    long_ = _cost(history, _newest(history, mode))[0]
    assert short <= MAX_STATEMENTS and long_ <= MAX_STATEMENTS, (short, long_)


@pytest.mark.parametrize("mode", _COST_MODES)
def test_a_recap_reads_only_the_games_it_needs(history, mode):
    """What a recap decodes grows with the history (the diagnosis reads up to 200 games), but
    it never falls back to decoding every dart on the board (`_History._load_all`) and never
    reads the history over again: those passes are what made the result slow."""
    n_throws = history._conn.execute("SELECT COUNT(*) FROM throws").fetchone()[0]
    with _Meter(history) as m:
        recap.build_recap(history, _newest(history, mode))
    assert m.decoded <= n_throws, (m.decoded, n_throws)
    assert not [q for q in m.statements if "IN (SELECT run_id FROM games)" in q]


def test_the_usual_card_picks_the_same_darts_as_reading_every_game(tmp_path):
    """recap._player_card_newest against the reading it replaced, for every player, with a
    context SQLite's json_valid refuses (NaN) on a dart thrown by the player who does not own
    the shared run: it must not drop out of that player's card."""
    s = build_history(str(tmp_path), 30, seed=3)
    shared = next(g for g in reversed(s.games()) if g["mode"] in ("match501", "cricket")
                  and g["status"] == "finished")
    owner = recap.norm_player(shared["player"])
    other = next(p for p in shared["config"]["players"] if recap.norm_player(p) != owner)
    s.add_throw(run_id=shared["run_id"], round_idx=99, dart_in_visit=1,
                captured_ts=2_000_000_000.0, score="T20", sector=20, ring="triple", x_mm=0.0,
                y_mm=103.0, proposed_mm={"x": 0.0, "y": 103.0}, source="model", corrected=False,
                late_add=False, context={"thrower": other, "arb": {"radial_mm": float("nan")}})
    assert s._db.execute("SELECT json_valid(context) FROM throws ORDER BY id DESC LIMIT 1"
                         ).fetchone()[0] == 0
    for who in ("ann", "bob", "cat"):
        old = sorted(recap._card_rows(recap._player_throws_all(s, who)),
                     key=lambda t: t.get("captured_ts") or 0.0)[-recap.USUAL_N:]
        for store in (s, recap._History(s)):
            new = recap._player_card_newest(store, who, recap.USUAL_N)
            assert [t["id"] for t in new] == [t["id"] for t in old], who
    assert recap._player_card_newest(s, other, recap.USUAL_N)[-1]["round_idx"] == 99


def test_five_recaps_cost_less_than_five_reads_of_the_whole_history(history):
    """Five recaps must not decode the whole throw history once per recap."""
    n_throws = history._conn.execute("SELECT COUNT(*) FROM throws").fetchone()[0]
    runs = [_newest(history, m) for m in _COST_MODES]
    with _Meter(history) as m:
        for run_id in runs:
            recap.build_recap(history, run_id)
    assert m.decoded < 5 * n_throws, (m.decoded, n_throws)


# --- the result first, the diagnosis after  ------------------------------
# On the Pi an x01 result still took ~0.9 s after the fix above, nearly all of it the
# diagnosis (200 games' darts). The result screen now asks for the result without it
# (`diagnosis=False`: each block says `diagnosis_pending` where a line can come) and fetches
# `build_diagnosis` after. The two together are exactly the golden.

def _golden():
    with open(GOLDEN, encoding="utf-8") as f:
        return json.load(f)


def test_the_result_and_its_diagnosis_together_are_the_golden(history):
    for r, body in _golden().items():
        quick = _plain(recap.build_recap(history, r, diagnosis=False))
        later = _plain(recap.build_diagnosis(history, r))
        assert later["run_id"] == r
        assert sorted(later["by_player"]) == sorted(body["by_player"]), r
        for who, blk in body["by_player"].items():
            got = dict(quick["by_player"][who])
            pending = got.pop("diagnosis_pending")
            assert got["diagnosis"] is None, (r, who)
            got["diagnosis"] = later["by_player"][who]
            assert got == blk, (r, who)
            # a placeholder only where a line can come: a finished X01 game, a seat of this board
            if blk["diagnosis"] is not None:
                assert pending is True, (r, who)
            if not recap._is_x01(body["mode"]):
                assert pending is False, (r, who)
        quick.pop("by_player")
        assert quick == {k: v for k, v in body.items() if k != "by_player"}, r
    assert any(blk["diagnosis"] for body in _golden().values() for blk in body["by_player"].values())


# The most darts the quick result may decode. It reads its own game, each seat's usual card (the
# newest 300) and each seat's session window (that day's darts, read once per seat), so the count
# depends on WHICH game is newest, not on the history's length. Over every finished game of two
# histories (the finish rules before and after the one-dart-above-100 change, which
# reshuffled the synthetic games) the worst match501 result decoded 2,771 and 3,410, x01 1,438 and
# 1,433. The bound sits above that and far below the diagnosis's ~15,000.
MAX_QUICK_DECODED = 4000


@pytest.mark.parametrize("mode", ["x01", "match501"])
def test_the_result_alone_never_reads_the_diagnosis_history(history, mode, monkeypatch):
    """The hard gate: the quick result never reaches the diagnosis, and it decodes a few hundred
    to a few thousand darts (its own game, the usual card's newest 300, the session window), not
    the 200 games' 15,000 (measured on this history: 14,889 -> 428 for x01, 17,593 -> 1,864 for
    match501)."""
    from trainer.stats import diagnosis as dg

    def boom(*_a, **_k):
        raise AssertionError("the result computed the diagnosis")
    monkeypatch.setattr(dg, "diagnose", boom)
    run = _newest(history, mode)
    with _Meter(history) as m:
        body = recap.build_recap(history, run, diagnosis=False)
    assert m.decoded <= MAX_QUICK_DECODED, m.decoded
    assert len(m.statements) <= MAX_STATEMENTS
    assert any(blk["diagnosis_pending"] for blk in body["by_player"].values())


def test_the_result_alone_takes_a_fraction_of_the_whole(history):
    """The quick result must decode far fewer throw rows than the whole recap.
    The count does not depend on how busy the machine is."""
    run = _newest(history, "x01")
    with _Meter(history) as whole:
        recap.build_recap(history, run)
    with _Meter(history) as quick:
        recap.build_recap(history, run, diagnosis=False)
    assert quick.decoded < 0.6 * whole.decoded, (quick.decoded, whole.decoded)


def test_the_diagnosis_of_a_run_nobody_knows_is_empty(history):
    assert recap.build_diagnosis(history, "nope") == {"run_id": "nope", "by_player": {}, "runs": {}}
