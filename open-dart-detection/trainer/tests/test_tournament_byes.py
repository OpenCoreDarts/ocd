"""Byes (`draw`): first-round byes only, to the top seeds — the draw
screen says "first listed = seed 1". Before 0.11.37 the byes were padded at the END of the draw,
so a whole empty half-bracket walked the last-listed entrant through (5 entrants: #5 into the
final without a match; 9: #9 straight to the final)."""
import json
import random

import pytest

from trainer.tournament.formats import DoubleElim, Result, SingleElim
from trainer.tests.test_tournament_runner import StubPipe, stub_ctx
from trainer.tournament.runner import TournamentRunner

SIZES = (5, 6, 7, 9, 12, 16)


def _seeds(n):
    return ["s%d" % i for i in range(1, n + 1)]


def _size(n):
    p = 1
    while p < n:
        p *= 2
    return p


def _play(fmt, seed):
    rng = random.Random(seed)
    while (s := fmt.next_match()) is not None:
        fmt.record_result(Result(s.slot_id, rng.choice((s.a, s.b)), (1, 0)))
    return fmt


@pytest.mark.parametrize("n", SIZES)
def test_single_elim_byes_are_first_round_and_go_to_the_top_seeds(n):
    f = SingleElim(_seeds(n), legs_to_win=1)
    byes = f.byes()
    assert all(sid.startswith("se-r1-") for sid, _ in byes), byes
    assert sorted(e for _, e in byes) == sorted(_seeds(n)[:_size(n) - n]), byes
    # every first-round pairing holds someone: no empty half-bracket to walk through
    r0 = f.rounds[0]
    assert all(r0[i] is not None or r0[i + 1] is not None for i in range(0, len(r0), 2)), r0


@pytest.mark.parametrize("n", SIZES)
def test_single_elim_nobody_skips_more_than_one_round(n):
    for seed in range(40):
        f = _play(SingleElim(_seeds(n), legs_to_win=1), seed)
        assert f.is_complete()
        per = {}
        for _sid, e in f.byes():
            per[e] = per.get(e, 0) + 1
        assert max(per.values(), default=0) <= 1, (seed, f.byes())
        # the final is a real match between two players who each won one
        assert "se-r%d-m0" % f.n_rounds in f.results


def test_single_elim_seeds_one_and_two_meet_only_in_the_final():
    f = SingleElim(_seeds(5), legs_to_win=1)
    _play(f, 0)                                      # random winners; check the layout only
    top, bottom = f.rounds[0][:4], f.rounds[0][4:]
    assert "s1" in top and "s2" in bottom


@pytest.mark.parametrize("n", SIZES)
def test_double_elim_winners_bracket_byes_are_round_one_to_the_top_seeds(n):
    d = DoubleElim(_seeds(n), legs_to_win=1)
    byes = d.byes()
    assert all(sid.startswith("wb-r1-") for sid, _ in byes), byes
    assert sorted(e for _, e in byes) == sorted(_seeds(n)[:_size(n) - n]), byes


@pytest.mark.parametrize("n", SIZES)
def test_double_elim_completes_and_nobody_gets_two_byes_in_one_bracket(n):
    """The losers' bracket of a non-power-of-two draw has structural byes; a player who had a
    winners'-bracket bye may also get one there — but never two in the same bracket."""
    for seed in range(40):
        d = _play(DoubleElim(_seeds(n), legs_to_win=1), seed)
        assert d.is_complete(), seed
        per = {}
        for sid, e in d.byes():
            k = (e, sid[:2])
            per[k] = per.get(k, 0) + 1
        assert max(per.values(), default=0) <= 1, (seed, d.byes())
        assert not any(sid.startswith("wb-r") and not sid.startswith("wb-r1-")
                       for sid, _ in d.byes()), d.byes()


def test_a_draw_before_the_fix_still_folds_to_its_own_bracket(tmp_path):
    """A journal drawn under the old layout (no `seeding` on its draw) must fold exactly as it
    was played — its slot ids name the old pairs. A changed layout would refuse its results."""
    r = TournamentRunner(stub_ctx(tmp_path), StubPipe())
    tid = r.create("old night", "single_elim", legs_to_win=1)["tournament_id"]
    ids = [r.add_entrant(tid, n)["entrant_id"] for n in ("ann", "bob", "cid", "dan", "eve")]
    # hand-written, as 0.11.36 journaled it: order, byes at the end, then the first match
    j = r._journal(tid)
    j.append_all([{"type": "draw", "order": ids},
                  {"type": "bye_awarded", "slot_id": "se-r1-m2", "entrant_id": ids[4]},
                  {"type": "match_started", "match_id": "%s/se-r1-m0" % tid, "slot_id": "se-r1-m0",
                   "run_id": "r1", "entrants": ids[:2], "players": ["ann", "bob"],
                   "ranked": False, "legs_to_win": 1, "set": 1},
                  {"type": "match_won", "match_id": "%s/se-r1-m0" % tid, "set": 1,
                   "winner_entrant": ids[0], "loser_entrant": ids[1], "legs": [1, 0]}])
    t = r.tournament(tid)
    assert t.engine.rounds[0] == ids + [None, None, None]
    assert t.engine.results["se-r1-m0"].winner == ids[0]
    assert r.list_tournaments()[0]["name"] == "old night"


def test_a_new_draw_names_its_layout_and_seats_byes_to_the_top_seeds(tmp_path):
    r = TournamentRunner(stub_ctx(tmp_path), StubPipe())
    tid = r.create("new night", "double_elim", legs_to_win=1)["tournament_id"]
    ids = [r.add_entrant(tid, n)["entrant_id"] for n in ("ann", "bob", "cid", "dan", "eve")]
    r.draw(tid, order=ids)
    draw = next(e for e in r._events(tid) if e["type"] == "draw")
    assert draw["seeding"] == "standard"
    byes = [e["entrant_id"] for e in r._events(tid) if e["type"] == "bye_awarded"]
    assert sorted(byes) == sorted(ids[:3])
    fresh = TournamentRunner(stub_ctx(tmp_path), StubPipe()).tournament(tid)
    assert json.dumps(fresh.engine.state()) == json.dumps(r.tournament(tid).engine.state())
