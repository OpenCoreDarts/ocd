"""A cup journal survives two requests at once.

FastAPI runs the plain-def routes in a thread pool. Without one lock around fold → compute →
append, two writers could both fold the same state and both journal the same walkover pair —
and the second match_won for a slot that already has a result made every later fold raise:
every route of that cup answered 409, Void and Delete included."""
import threading

from trainer.tests.test_tournament_runner import StubPipe, stub_ctx
from trainer.tournament.runner import TournamentRunner


def _stuck_cup(r):
    """4 entrants (ann v dan, bob v cid); cid retired with the walkover NOT paid yet — the shape
    a cup had before 0.11.37, which the sweep heals."""
    tid = r.create("race", "single_elim", legs_to_win=1)["tournament_id"]
    ids = [r.add_entrant(tid, n)["entrant_id"] for n in ("ann", "bob", "cid", "dan")]
    r.draw(tid, order=ids)
    r._journal(tid).append({"type": "entrant_retired", "entrant_id": ids[2]})
    return tid, ids


def test_two_sweeps_at_once_journal_one_walkover(tmp_path, monkeypatch):
    r = TournamentRunner(stub_ctx(tmp_path), StubPipe())
    tid, ids = _stuck_cup(r)
    real = r._safe_append
    meet = threading.Barrier(2, timeout=0.5)

    def slow_append(t, events):
        # both writers reach here only if nothing serialises fold → append
        try:
            meet.wait()
        except threading.BrokenBarrierError:
            pass
        real(t, events)
    monkeypatch.setattr(r, "_safe_append", slow_append)
    th = [threading.Thread(target=r._sweep_walkovers, args=(tid,)) for _ in range(2)]
    for x in th:
        x.start()
    for x in th:
        x.join()
    won = [e for e in r._events(tid) if e["type"] == "match_won"]
    assert len(won) == 1, won
    assert r.tournament(tid).engine.results["se-r1-m1"].winner == ids[1]


def test_a_journal_with_a_duplicate_walkover_still_loads(tmp_path):
    """A cup already damaged that way folds: the second walkover for a slot is skipped."""
    r = TournamentRunner(stub_ctx(tmp_path), StubPipe())
    tid, ids = _stuck_cup(r)
    mid = "%s/se-r1-m1" % tid
    pair = [{"type": "match_started", "match_id": mid, "slot_id": "se-r1-m1", "run_id": None,
             "entrants": [ids[1], ids[2]], "ranked": False, "legs_to_win": 1, "set": 1,
             "walkover": True},
            {"type": "match_won", "match_id": mid, "set": 1, "winner_entrant": ids[1],
             "loser_entrant": ids[2], "legs": [0, 0], "walkover": True}]
    r._journal(tid).append_all(pair + pair)
    ctx = stub_ctx(tmp_path)
    logged = []
    ctx.elog = lambda kind, **kw: logged.append((kind, kw))
    fresh = TournamentRunner(ctx, StubPipe())
    t = fresh.tournament(tid)
    assert t.engine.results["se-r1-m1"].winner == ids[1]
    assert t.live_match is None
    assert fresh.list_tournaments()[0]["name"] == "race"
    assert fresh.state(tid)["next_match"]["slot_id"] == "se-r1-m0"
    # every fold sees the duplicate; the decision log hears of it once
    assert [k for k, _ in logged] == ["tournament_duplicate_walkover"], logged


class _SlowPipe(StubPipe):
    """start_game that waits until the test lets it go, like the pinned-model gate or a
    dirty-board capture. Puts its game on the board like the real one."""
    def __init__(self, st):
        super().__init__()
        self.st, self.abandoned = st, []
        self.entered, self.release = threading.Event(), threading.Event()

    def start_game(self, mode, player, config, elog_extra=None):
        self.entered.set()
        assert self.release.wait(5)
        return super().start_game(mode, player, config, elog_extra)

    def abandon_game(self, reason="abandon", run_ids=None):
        self.abandoned.append(reason)
        self.st.game = None
        return {"ok": True}


def _cup(r):
    tid = r.create("slow", "single_elim", legs_to_win=1)["tournament_id"]
    ids = [r.add_entrant(tid, n)["entrant_id"] for n in ("ann", "bob", "cid", "dan")]
    r.draw(tid, order=ids)
    return tid, ids


def _slow(tmp_path):
    ctx = stub_ctx(tmp_path)
    pipe = _SlowPipe(ctx.st)
    return TournamentRunner(ctx, pipe), pipe, ctx


def _start_in_thread(r, tid):
    out = {}

    def go():
        try:
            out["view"] = r.start_next_match(tid)
        except ValueError as e:
            out["err"] = str(e)
    th = threading.Thread(target=go)
    th.start()
    return th, out


def test_a_slow_board_start_does_not_hold_the_lock(tmp_path):
    """Review of 0.11.37: start_game ran under the scoring lock, so /status and /poll waited up to
    ~8 s and the page said "not talking to the board". While the board starts, reads go on and a
    second start or a resume is refused."""
    r, pipe, _ctx = _slow(tmp_path)
    tid, _ids = _cup(r)
    th, out = _start_in_thread(r, tid)
    assert pipe.entered.wait(5)
    got = threading.Event()

    def read():
        with r._lock:                # what /status and the decision loop take
            r.state(tid)
        got.set()
    reader = threading.Thread(target=read)
    reader.start()
    assert got.wait(5), "a read waited for the board's start"
    assert r.starting()
    for call in (lambda: r.start_next_match(tid), lambda: r.resume_match(tid)):
        try:
            call()
            raise AssertionError("went through while a match was being started")
        except ValueError as e:
            assert "being started" in str(e)
    pipe.release.set()
    th.join()
    reader.join()
    assert "view" in out, out
    assert r.live() is not None and not r.starting()
    assert r.tournament(tid).live_match["slot_id"] == "se-r1-m0"


def test_a_cup_deleted_while_the_board_starts_drops_the_new_game(tmp_path):
    r, pipe, _ctx = _slow(tmp_path)
    tid, _ids = _cup(r)
    th, out = _start_in_thread(r, tid)
    assert pipe.entered.wait(5)
    r.cancel(tid)
    pipe.release.set()
    th.join()
    assert "changed while the match was starting" in out.get("err", ""), out
    assert pipe.abandoned == ["tournament_start_superseded"]
    assert r.live() is None and not r.starting()
    assert not any(e["type"] == "match_started" for e in r._events(tid))


def test_a_board_taken_over_during_the_start_is_not_journaled_or_abandoned(tmp_path):
    """Another game took the board between start_game returning and the re-check: this start
    journals nothing and leaves that game alone."""
    r, pipe, ctx = _slow(tmp_path)
    tid, _ids = _cup(r)
    lock = r._lock

    class TakeOverOnRelock:
        """The first lock taken after start_game returned: the board changes hands first."""
        def __enter__(self):
            if pipe.release.is_set() and not ctx.st.run_id.startswith("someone"):
                ctx.st.run_id = "someone-else"
            return lock.__enter__()

        def __exit__(self, *a):
            return lock.__exit__(*a)
    r._lock = TakeOverOnRelock()
    th, out = _start_in_thread(r, tid)
    assert pipe.entered.wait(5)
    pipe.release.set()
    th.join()
    assert "changed while the match was starting" in out.get("err", ""), out
    assert pipe.abandoned == []
    assert ctx.st.run_id == "someone-else" and ctx.st.game is not None
    assert not any(e["type"] == "match_started" for e in r._events(tid))
