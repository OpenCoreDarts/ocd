"""Boards that removed keys before the tombstone shipped recover the name <-> npub binding from their
own history: every dart records its thrower's npub at play time
(`thrower_npub` in the throw's context), so at start the board binds once, idempotently, and logs it:
a name whose darts carry exactly one npub and that has no binding -> bound; a name with several
npubs -> reported in the decision log, never guessed."""
import json

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.bindings import Bindings, recover_from_stats
from trainer.server import create_app
from trainer.stats.store import StatsStore
from trainer.tests.test_guest_roster import _Sub
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

A = "npub1" + "a" * 58
B = "npub1" + "b" * 58


def _dart(s, run, ts, ctx):
    s.add_throw(run, 1, 1, ts, "S20", 20, "single", 0.0, 100.0, None, "manual", False, False, ctx)


def _history(out, rows):
    """rows: (run_id, player, [(captured_ts, context), ...], config)"""
    s = StatsStore(str(out))
    for run, player, darts, cfg in rows:
        s.new_game(run, "count_up", cfg or {}, player, "seat-n1", darts[0][0] if darts else 1.0)
        for ts, ctx in darts:
            _dart(s, run, ts, ctx)
    return s


def _log(path):
    try:
        return [json.loads(line) for line in open(path).read().splitlines()]
    except OSError:
        return []


class _Log(list):
    def __call__(self, ev, **kw):
        self.append({"type": ev, **kw})


def test_a_name_with_one_npub_is_bound_once(tmp_path):
    s = _history(tmp_path, [("r1", "alex", [(10.0, {"thrower_npub": A}), (11.0, {})], None)])
    b, log = Bindings(str(tmp_path)), _Log()
    assert recover_from_stats(b, s, log) == 1
    assert b.npub_of("alex") == A and b.since("alex") == 10.0
    assert [e["type"] for e in log] == ["binding_recovered", "binding_recovery_done"]
    assert recover_from_stats(b, s, log) == 0                       # once: it is marked done
    assert b.done("recovered_v1")


def test_a_name_with_two_npubs_is_reported_never_guessed(tmp_path):
    s = _history(tmp_path, [("r1", "bob", [(10.0, {"thrower_npub": A})], None),
                            ("r2", "bob", [(20.0, {"thrower_npub": B})], None)])
    b, log = Bindings(str(tmp_path)), _Log()
    assert recover_from_stats(b, s, log) == 0
    assert b.npub_of("bob") is None
    amb = [e for e in log if e["type"] == "binding_recovery_ambiguous"]
    assert amb == [{"type": "binding_recovery_ambiguous", "name": "bob", "npubs": 2}]


def test_a_match_dart_belongs_to_its_thrower_not_the_games_player(tmp_path):
    s = _history(tmp_path, [("m1", "ann", [(10.0, {"thrower": "Ann", "thrower_npub": A}),
                                           (11.0, {"thrower": "Bob", "thrower_npub": B})], None)])
    b = Bindings(str(tmp_path))
    assert recover_from_stats(b, s, _Log()) == 2
    assert b.npub_of("ann") == A and b.npub_of("bob") == B


def test_the_games_recorded_npubs_count_too(tmp_path):
    s = _history(tmp_path, [("r1", "cid", [(10.0, {})], {"player_npubs": {"cid": A}})])
    b = Bindings(str(tmp_path))
    assert recover_from_stats(b, s, _Log()) == 1 and b.npub_of("cid") == A


def test_a_bound_name_is_left_as_it_is(tmp_path):
    s = _history(tmp_path, [("r1", "alex", [(10.0, {"thrower_npub": B})], None)])
    b, log = Bindings(str(tmp_path)), _Log()
    b.bind("alex", A, "key")
    assert recover_from_stats(b, s, log) == 0
    assert b.npub_of("alex") == A
    assert any(e["type"] == "binding_recovery_conflict" and e["name"] == "alex" for e in log)


def test_an_npub_already_bound_elsewhere_keeps_the_old_name_as_its_alias(tmp_path):
    """Darts of "tester" all carry A, and A is "alex" here now: "tester" is reserved as alex's old
    name (never handed to someone else with A's history), and it is said in the log."""
    s = _history(tmp_path, [("r1", "tester", [(10.0, {"thrower_npub": A})], None)])
    b, log = Bindings(str(tmp_path)), _Log()
    b.bind("alex", A, "key")
    assert recover_from_stats(b, s, log) == 1
    assert b.canonical("tester") == "alex"
    assert any(e["type"] == "binding_recovered" and e.get("alias_of") == "alex" for e in log)


def test_the_board_recovers_at_start_and_the_name_is_closed(tmp_path):
    """A board like the case: a key removed before this release, darts with its npub."""
    _history(tmp_path, [("r1", "alex", [(10.0, {"thrower_npub": A})], None)])
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=_Sub(),
                              telemetry_start=False, rig_id="seat-n1"))
    assert c.app.state.ctx.bindings.npub_of("alex") == A
    assert c.app.state.ctx.player_state("alex") == "closed"
    assert any(e["type"] == "binding_recovered" for e in _log(c.app.state.ctx.elog_path))
