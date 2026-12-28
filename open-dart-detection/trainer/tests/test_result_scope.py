"""Per-seat scope on a signed result, and the caps document the outbox re-reads."""
from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest

from trainer import identity, rig_key, sign_run
from trainer.central_client import CentralClient, Submitter
from trainer.games.teams import throw_order
from trainer.games.x01 import X01
from trainer.outbox import Outbox
from trainer.result_scope import keep_scope, run_scope
from trainer.stats.store import StatsStore

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

RIG = "seat-n1"
GID = "r-" + "ab" * 12


class _Resp:
    def __init__(self, status: int) -> None:
        self.status_code = status

    def json(self) -> dict:
        return {}


class _HTTP(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.response = _Resp(status)


class Central:
    def __init__(self, caps: set[str] | None) -> None:
        self.caps = caps
        self.posts: list[tuple[str, dict]] = []
        self.answer: dict = {"ok": True}
        self.fail: Exception | None = None

    def has_capability(self, name: str) -> bool | None:
        if self.caps is None:
            return None
        return name in self.caps

    def _send(self, kind: str, body: dict) -> dict:
        self.posts.append((kind, body))
        if self.fail is not None:
            raise self.fail
        return dict(self.answer)

    def post_result(self, body: dict) -> dict:
        return self._send("result", body)

    def post_highscore(self, body: dict) -> dict:
        return self._send("highscore", body)

    def post_elo(self, body: dict) -> dict:
        return self._send("elo", body)

    def post_rig_key(self, body: dict) -> dict:
        return self._send("rig_key", body)


class Roster:
    def __init__(self) -> None:
        self.off: set[str] = set()
        self.groups: dict[str, list[dict]] = {}

    def global_answer(self, name: str) -> dict:
        return {"ok": name.strip().lower() not in self.off}

    def groups_of(self, player: str, npub: str) -> list[dict]:
        return list(self.groups.get(npub, []))


class Groups:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def list(self):
        return list(self.rows)


class Ctx:
    def __init__(self, out, stats) -> None:
        self.out_dir = str(out)
        self.stats = stats
        self.rig_id = RIG
        self.roster = Roster()
        self.groups = Groups()
        self.guests = None
        self.submitter = SimpleNamespace(
            client=SimpleNamespace(has_capability=lambda name: name == "delegation"))
        self.identity = identity
        self.ids: dict[str, dict] = {}
        self.passes: dict[str, bool] = {}
        self.lines: list[dict] = []
        self.st = SimpleNamespace(
            play_ids=self.ids, run_id=GID, clock_synced_run=GID,
            clock_synced_at_start=True, game_started_ts=time.time() - 10,
            config={}, player="ann", game=None)

    def elog(self, ev_type, **fields) -> None:
        self.lines.append({"type": ev_type, **fields})

    def upload_identity(self, name) -> dict:
        rec = self.ids.get(str(name).strip().lower())
        if not rec:
            return {"player_npub": ""}
        out = {"player_npub": rec["npub"], "player": rec.get("name") or name}
        if rec.get("pass") is not None:
            out["player_pass"] = rec["pass"]
        return out

    def played_on_a_pass(self, name) -> bool:
        return self.passes.get(str(name).strip().lower(), False)

    def play_ids_from_config(self, cfg) -> dict:
        ids = (cfg or {}).get("player_ids")
        return ids if isinstance(ids, dict) else {}

    def seat_groups(self, player=None, npub=None) -> list:
        rows = self.groups.list()
        if player and npub:
            rows = rows + self.roster.groups_of(player, npub)
        return rows

    def dart_groups(self, player=None, npub=None) -> list[str]:
        out: list[str] = []
        for row in self.seat_groups(player, npub):
            hashed = row.get("hash")
            if hashed and hashed not in out:
                out.append(hashed)
        return out


def _event(gid: str = GID) -> dict:
    return {"id": "a" * 64, "pubkey": "c" * 64, "created_at": 10, "kind": 1701,
            "tags": [["e", "b" * 64]], "content": json.dumps({"gid": gid}), "sig": "d" * 128}


def _board(tmp_path, caps):
    rig_key.load_or_create(str(tmp_path))
    stats = StatsStore(str(tmp_path))
    client = Central(caps)
    sub = Submitter(client, Outbox(str(tmp_path)), auto_flush=False, rig_id=RIG)
    sub.attach_stats(stats)
    lines: list[dict] = []
    sub.attach_elog(lambda kind, **kw: lines.append({"type": kind, **kw}))
    return stats, client, sub, lines


def _seats(scope) -> dict:
    assert scope is not None
    seats = scope["seats"]
    assert isinstance(seats, dict)
    return seats


class _Carrier:
    """A stats store whose signed version is the event this send is about."""

    def __init__(self, inner, gid: str = GID) -> None:
        self.inner = inner
        self.gid = gid

    def signed_events_for_gid(self, gid: str) -> list:
        return [_event(self.gid)] if gid == self.gid else []

    def __getattr__(self, name: str):
        return getattr(self.inner, name)


def _queue_result(stats, sub, scope, gid=GID) -> None:
    stats.put_result_scope(gid, scope)
    sub.attach_stats(_Carrier(stats, gid))
    sub.outbox.enqueue("run_result", {"gid": gid})


def test_loser_of_a_match_is_named(tmp_path):
    ctx = Ctx(tmp_path, None)
    ctx.ids = {"ann": {"npub": "npub1ann"}, "bob": {"npub": "npub1bob"}}
    scope = run_scope(ctx, ["ann", "bob"], {"players": ["ann", "bob"]})
    assert scope == {"seats": {"0": ["seen"], "1": ["seen"]}}


def test_three_seats_one_stats_off(tmp_path):
    ctx = Ctx(tmp_path, None)
    ctx.ids = {n: {"npub": "npub1" + n} for n in ("ann", "bob", "max")}
    scope = run_scope(ctx, ["ann", "bob", "max"],
                      {"players": ["ann", "bob", "max"], "stats_off": [False, True, False]})
    assert _seats(scope)["0"] == ["seen"]
    assert _seats(scope)["1"] == ["seen", "stats_off"]
    assert _seats(scope)["2"] == ["seen"]


def test_a_seat_with_global_off(tmp_path):
    ctx = Ctx(tmp_path, None)
    ctx.ids = {"ann": {"npub": "npub1ann"}, "bob": {"npub": "npub1bob"}}
    ctx.roster.off.add("bob")
    scope = run_scope(ctx, ["ann", "bob"], {})
    assert _seats(scope)["0"] == ["seen"]
    assert _seats(scope)["1"] == ["seen", "noglobal"]


def test_a_pass_seat_that_consented_and_one_that_did_not(tmp_path, monkeypatch):
    from trainer import clock
    from trainer.pipeline import core as pipe_core
    monkeypatch.setattr(clock, "clock_synced", lambda: True)
    monkeypatch.setattr(pipe_core, "clock_synced", lambda: True)
    key = rig_key.load_or_create(str(tmp_path))
    assert key is not None
    when = int(time.time()) - 30
    signer = identity.generate()[1]
    from trainer import guest_pass as gp
    tags = gp.build_tags("g-ann", signer.pubkey_xonly.hex(), RIG, when + 3600, "ann", "n1")
    consented = identity.sign_event(signer, {
        "kind": gp.KIND_PASS, "created_at": when,
        "content": "ocd-consent:v1:" + key.pubkey, "tags": tags})
    other = identity.generate()[1]
    tags_b = gp.build_tags("g-bob", other.pubkey_xonly.hex(), RIG, when + 3600, "bob", "n2")
    play_only = identity.sign_event(other, {
        "kind": gp.KIND_PASS, "created_at": when, "content": "", "tags": tags_b})
    ctx = Ctx(tmp_path, None)
    ctx.ids = {
        "ann": {"npub": signer.npub, "pass": consented, "grant_id": "g-ann"},
        "bob": {"npub": other.npub, "pass": play_only, "grant_id": "g-bob"},
    }
    ctx.passes = {"ann": True, "bob": True}
    ctx.guests = SimpleNamespace(event=lambda grant: consented if grant == "g-ann" else play_only)
    # consent_id reads the pass from upload_identity, which this ctx already returns.
    scope = run_scope(ctx, ["ann", "bob"], {})
    assert "noglobal" not in _seats(scope)["0"]
    assert "noglobal" in _seats(scope)["1"]


def test_teams_stats_off_on_a_non_first_seat(tmp_path):
    ctx = Ctx(tmp_path, None)
    wire = ["ann", "max", "bob", "cat"]
    order = throw_order([["ann", "max"], ["bob", "cat"]])
    assert order == ["ann", "bob", "max", "cat"]
    ctx.ids = {n: {"npub": "npub1" + n} for n in wire}
    # Wire order: Max is the second name and has stats off. Throw order puts Max at seat 2.
    scope = run_scope(ctx, order, {
        "players": wire, "teams": [["ann", "max"], ["bob", "cat"]],
        "stats_off": [False, True, False, False]})
    assert _seats(scope)["0"] == ["seen"]
    assert _seats(scope)["1"] == ["seen"]
    assert _seats(scope)["2"] == ["seen", "stats_off"]
    assert _seats(scope)["3"] == ["seen"]


def test_groups_are_per_seat(tmp_path):
    ctx = Ctx(tmp_path, None)
    ctx.ids = {"ann": {"npub": "npub1ann"}, "bob": {"npub": "npub1bob"}}
    ctx.groups.rows = [{"hash": "boardhash", "name": "house"}]
    ctx.roster.groups = {"npub1bob": [{"hash": "bobhash", "name": "bobs"}]}
    scope = run_scope(ctx, ["ann", "bob"], {})
    assert _seats(scope)["0"] == ["seen", "group:boardhash"]
    assert _seats(scope)["1"] == ["seen", "group:boardhash", "group:bobhash"]
    for tags in _seats(scope).values():
        assert all(not tag.startswith("board:") and not tag.startswith("variant:") for tag in tags)


def test_order_after_a_permutation(tmp_path):
    ctx = Ctx(tmp_path, None)
    ctx.ids = {"ann": {"npub": "npub1ann"}, "bob": {"npub": "npub1bob"}}
    ctx.roster.off.add("bob")
    scope = run_scope(ctx, ["bob", "ann"],
                      {"players": ["ann", "bob"], "stats_off": [False, True]})
    assert list(_seats(scope)) == ["0", "1"]
    assert _seats(scope)["0"] == ["seen", "stats_off", "noglobal"]
    assert _seats(scope)["1"] == ["seen"]


def test_two_seats_without_an_id_and_a_solo_player(tmp_path):
    ctx = Ctx(tmp_path, None)
    both = run_scope(ctx, ["ann", "bob"], {})
    assert _seats(both)["0"] == ["seen", "noglobal"]
    assert _seats(both)["1"] == ["seen", "noglobal"]
    solo = run_scope(ctx, ["player"], {})
    assert solo == {"seats": {"0": ["seen", "noglobal"]}}


def test_one_unreadable_seat_and_a_failed_run(tmp_path):
    ctx = Ctx(tmp_path, None)
    ctx.ids = {"ann": {"npub": "npub1ann"}}

    def upload(name):
        if str(name).strip().lower() == "bob":
            raise RuntimeError("bob")
        return Ctx.upload_identity(ctx, name)

    ctx.upload_identity = upload
    scope = run_scope(ctx, ["ann", "bob"], {})
    assert _seats(scope)["0"] == ["seen"]
    assert _seats(scope)["1"] == ["seen", "noglobal"]
    assert run_scope(ctx, [], {}) is None


def test_scope_is_stored_before_the_signing_thread(tmp_path, monkeypatch):
    stats = StatsStore(str(tmp_path))
    rig_key.load_or_create(str(tmp_path))
    ctx = Ctx(tmp_path, stats)
    ctx.ids = {"ada": {"npub": "npub1ada"}}
    ctx.st.player = "Ada"
    ctx.st.config = {"players": ["Ada"]}
    game = X01(40, True)
    game.apply_throw(__import__("trainer.games.base", fromlist=["Throw"]).Throw("D20", 20, "double"))
    stats.new_game(GID, "x01", {"start": 40, "double_out": True}, "Ada", RIG, time.time() - 5)
    stats.add_throw(GID, 0, 0, time.time(), "D20", 20, "double", 1.0, 1.0, None,
                    "auto", False, False, {})
    stats.finish_game(GID, time.time(), 1.0, "lower_better", {})
    held = []

    def block(ctx_, job):
        held.append(stats.result_scope(GID))

    monkeypatch.setattr(sign_run, "_submit", block)
    st = SimpleNamespace(run_id=GID, game=game, player="Ada", config={"players": ["Ada"]},
                         game_started_ts=time.time() - 5, clock_synced_run=GID,
                         clock_synced_at_start=True, sign_after=None, sign_after_run="",
                         held=None, play_ids=ctx.ids)
    ctx.st = st
    sign_run.sign_run(ctx, st, trigger="end")
    assert held and held[0] is not None
    assert _seats(held[0])["0"][0] == "seen"
    stats.close()


def test_restart_between_queue_and_send(tmp_path):
    stats, client, sub, _lines = _board(tmp_path, {"delegation", "result_scope"})
    scope = {"seats": {"0": ["seen"], "1": ["seen", "noglobal"]}}
    _queue_result(stats, sub, scope)
    stats.close()
    again = StatsStore(str(tmp_path))
    client2 = Central({"delegation", "result_scope"})
    sub2 = Submitter(client2, Outbox(str(tmp_path)), auto_flush=False, rig_id=RIG)
    sub2.attach_stats(_Carrier(again))
    assert sub2.flush() == 1
    body = client2.posts[0][1]
    assert body["result_scope"] == scope
    again.close()


def test_a_scope_change_after_the_game_does_not_change_what_is_sent(tmp_path):
    stats, client, sub, _lines = _board(tmp_path, {"delegation", "result_scope"})
    ctx = Ctx(tmp_path, stats)
    ctx.ids = {"ann": {"npub": "npub1ann"}}
    scope = run_scope(ctx, ["ann"], {})
    assert _seats(scope)["0"] == ["seen"]
    _queue_result(stats, sub, scope)
    ctx.roster.off.add("ann")
    assert sub.flush() == 1
    assert client.posts[0][1]["result_scope"]["seats"]["0"] == ["seen"]
    stats.close()


def test_a_correction_keeps_the_first_scope(tmp_path):
    stats = StatsStore(str(tmp_path))
    first = {"seats": {"0": ["seen"]}}
    later = {"seats": {"0": ["seen", "noglobal"]}}
    assert stats.put_result_scope(GID, first) is True
    assert stats.put_result_scope(GID, later) is False
    assert stats.result_scope(GID) == first
    stats.delete_result_scope(GID)
    assert stats.result_scope(GID) is None
    stats.close()


def test_old_central_gets_todays_body(tmp_path):
    stats, client, sub, _lines = _board(tmp_path, {"delegation"})
    _queue_result(stats, sub, {"seats": {"0": ["seen"]}})
    assert sub.flush() == 1
    assert set(client.posts[0][1]) == {"result_event"}
    stats.close()


def test_unknown_capability_keeps_the_job(tmp_path):
    stats, client, sub, _lines = _board(tmp_path, None)
    client.caps = {"delegation"}
    # delegation is known, result_scope is not: the ask itself fails for that name only
    # when the document cannot be read. A fake that answers None for every name is the
    # unknown case, and delegation already keeps the job. Ask result_scope alone:
    client.has_capability = lambda name: True if name == "delegation" else None
    _queue_result(stats, sub, {"seats": {"0": ["seen"]}})
    assert sub.flush() == 0
    assert client.posts == []
    stats.close()


def test_no_stored_scope_sends_no_field(tmp_path):
    stats, client, sub, _lines = _board(tmp_path, {"delegation", "result_scope"})
    sub.attach_stats(_Carrier(stats))
    sub.outbox.enqueue("run_result", {"gid": GID})
    assert sub.flush() == 1
    assert set(client.posts[0][1]) == {"result_event"}
    stats.close()


def test_highscore_and_elo_carry_the_scope(tmp_path):
    stats, client, sub, _lines = _board(tmp_path, {"delegation", "result_scope"})
    scope = {"seats": {"0": ["seen"], "1": ["seen", "stats_off"]}}
    stats.put_result_scope(GID, scope)
    sub.attach_stats(_Carrier(stats))
    sub.outbox.enqueue("highscore", {"player": "ann", "run_id": GID, "metric": 5})
    sub.outbox.enqueue("elo", {"winner": "ann", "loser": "bob", "run_id": GID})
    assert sub.flush() == 2
    sent = {kind: body for kind, body in client.posts}
    assert sent["highscore"]["result_scope"] == scope
    assert sent["elo"]["result_scope"] == scope
    stats.close()


def test_scope_failed_once_then_stored(tmp_path):
    stats, client, sub, _lines = _board(tmp_path, {"delegation", "result_scope"})
    _queue_result(stats, sub, {"seats": {"0": ["seen"]}})
    client.answer = {"ok": True, "scope": "failed"}
    assert sub.flush() == 1
    assert stats.scope_tries(GID) == 1
    pending = [sub.outbox.load(p) for p in sub.outbox.pending()]
    assert any(job.get("kind") == "run_result" for job in pending)
    client.answer = {"ok": True, "scope": "stored"}
    client.posts.clear()
    assert sub.flush(now=time.time() + 601) == 1
    assert client.posts[0][1]["result_scope"]["seats"]["0"] == ["seen"]
    stats.close()


def test_scope_failed_always_stops_after_five(tmp_path):
    stats, client, sub, lines = _board(tmp_path, {"delegation", "result_scope"})
    _queue_result(stats, sub, {"seats": {"0": ["seen"]}})
    client.answer = {"ok": True, "scope": "failed"}
    now = time.time()
    for step in range(5):
        assert sub.flush(now=now + step * 601) == 1
    assert stats.scope_tries(GID) == 5
    assert [row for row in lines if row.get("type") == "result_scope_failed"]
    assert [sub.outbox.load(p) for p in sub.outbox.pending()
            if sub.outbox.load(p).get("kind") == "run_result"] == []
    stats.close()


def test_caps_reread_after_six_hours_and_after_an_outage(tmp_path, monkeypatch):
    client = CentralClient("https://example.test/dataset", "tok")
    docs = [
        {"capabilities": ["delegation", "result_scope"], "frames": ["jpeg3"]},
        {"capabilities": ["delegation"], "frames": []},
        {"capabilities": ["delegation", "result_scope"], "frames": ["jpeg3"]},
    ]
    calls = {"n": 0}

    class Resp:
        status_code = 200

        def __init__(self, body):
            self._body = body

        def json(self):
            return self._body

        def raise_for_status(self):
            return None

    def get(*_a, **_k):
        body = docs[min(calls["n"], len(docs) - 1)]
        calls["n"] += 1
        return Resp(body)

    import httpx
    monkeypatch.setattr(httpx, "get", get)
    assert client.has_capability("result_scope") is True
    assert calls["n"] == 1
    assert client.has_capability("result_scope") is True
    assert calls["n"] == 1
    sub = Submitter(client, Outbox(str(tmp_path)), auto_flush=False, rig_id=RIG)
    sub._refresh_caps()
    assert calls["n"] == 1                                 # still fresh
    client._caps_asked -= client.CAPS_REFRESH_S
    sub._refresh_caps()
    assert calls["n"] == 2
    assert client.has_capability("result_scope") is False
    assert client.takes_jpeg3() is False
    sub._caps_outage = True
    sub._refresh_caps()
    assert calls["n"] == 2                                 # asked a moment ago: not twice in a row
    client._caps_asked -= client.CAPS_FIRST_S
    sub._refresh_caps()
    assert calls["n"] == 3 and sub._caps_outage is False
    assert client.has_capability("result_scope") is True


def test_the_outbox_asks_first_and_once_a_minute_while_central_is_away(tmp_path, monkeypatch):
    client = CentralClient("https://example.test/dataset", "tok")
    calls = []
    answer = [None]

    def get(*_a, **_k):
        calls.append(1)
        if answer[0] is None:
            raise OSError("offline")
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: answer[0])

    import httpx
    monkeypatch.setattr(httpx, "get", get)
    sub = Submitter(client, Outbox(str(tmp_path)), auto_flush=False, rig_id=RIG)
    sub.flush()
    sub.flush()
    assert len(calls) == 1 and client.known_capability("delegation") is None
    answer[0] = {"capabilities": ["delegation"]}
    client._caps_asked -= client.CAPS_FIRST_S
    sub.flush()
    assert len(calls) == 2 and client.known_capability("delegation") is True


def test_a_board_without_a_token_does_not_ask_for_caps(tmp_path, monkeypatch):
    import httpx
    monkeypatch.setattr(httpx, "get", lambda *_a, **_k: pytest.fail("asked central"))
    sub = Submitter(CentralClient("https://example.test/dataset", ""), Outbox(str(tmp_path)),
                    auto_flush=False, rig_id=RIG)
    sub.flush()


def test_a_failed_reread_keeps_the_old_document(monkeypatch):
    client = CentralClient("https://example.test/dataset", "tok")

    class Yes:
        status_code = 200

        def json(self):
            return {"capabilities": ["result_scope"]}

        def raise_for_status(self):
            return None

    import httpx
    monkeypatch.setattr(httpx, "get", lambda *_a, **_k: Yes())
    assert client.has_capability("result_scope") is True

    def boom(*_a, **_k):
        raise OSError("offline")

    monkeypatch.setattr(httpx, "get", boom)
    client.refresh_caps()
    assert client.has_capability("result_scope") is True
    assert client.has_capability("delegation") is False


def test_askers_do_not_reread_an_old_document(monkeypatch):
    client = CentralClient("https://example.test/dataset", "tok")
    calls = {"n": 0}

    class Yes:
        status_code = 200

        def json(self):
            return {"capabilities": ["delegation"], "records": ["removed_dart"],
                    "removed_reasons": ["undone"], "frames": ["jpeg3"]}

        def raise_for_status(self):
            return None

    def get(*_a, **_k):
        calls["n"] += 1
        return Yes()

    import httpx
    monkeypatch.setattr(httpx, "get", get)
    assert client.has_capability("delegation") is True
    client._caps_asked -= client.CAPS_REFRESH_S + 10
    assert client.has_capability("delegation") is True
    assert client.takes_jpeg3() is True
    assert client.takes_removed() is True
    assert client.takes_removed_reason("undone") is True
    assert calls["n"] == 1


def test_signing_handoff_does_not_call_central(tmp_path, monkeypatch):
    stats = StatsStore(str(tmp_path))
    rig_key.load_or_create(str(tmp_path))
    ctx = Ctx(tmp_path, stats)
    ctx.ids = {"ada": {"npub": "npub1ada"}}
    calls = []

    class Boom:
        def has_capability(self, name):
            calls.append(name)
            return True

        def post_result(self, body):
            calls.append("post")
            raise AssertionError("the game thread posted")

    ctx.submitter = SimpleNamespace(client=Boom())
    game = X01(40, True)
    from trainer.games.base import Throw
    game.apply_throw(Throw("D20", 20, "double"))
    stats.new_game(GID, "x01", {"start": 40}, "Ada", RIG, time.time() - 5)
    stats.add_throw(GID, 0, 0, time.time(), "D20", 20, "double", 1.0, 1.0, None,
                    "auto", False, False, {})
    stats.finish_game(GID, time.time(), 1.0, "lower_better", {})
    monkeypatch.setattr(sign_run, "_submit", lambda *_a, **_k: None)
    st = SimpleNamespace(run_id=GID, game=game, player="Ada", config={},
                         game_started_ts=time.time() - 5, clock_synced_run=GID,
                         clock_synced_at_start=True, sign_after=None, sign_after_run="",
                         held=None)
    ctx.st = st
    sign_run.sign_run(ctx, st, trigger="end")
    assert "post" not in calls
    assert stats.result_scope(GID) is not None
    stats.close()


def test_a_consenting_guest_never_makes_the_game_wait_for_central(monkeypatch):
    """Whether a pass player may be shown depends on what central can do. The game reads
    what the outbox already fetched: a central that hangs must not hold the board."""
    from trainer import m13_send
    client = CentralClient("https://example.test/dataset", "tok")
    import httpx
    monkeypatch.setattr(httpx, "get", lambda *_a, **_k: pytest.fail("the game thread asked central"))
    sub = SimpleNamespace(client=client)
    assert m13_send.delegation_on(sub) is False             # nothing known: today's marks
    client._caps = {"capabilities": ["delegation"]}
    assert m13_send.delegation_on(sub) is True


def test_keep_scope_does_not_raise(tmp_path):
    stats = StatsStore(str(tmp_path))
    ctx = Ctx(tmp_path, stats)
    keep_scope(ctx, stats, GID, ["ann"], {})
    assert stats.result_scope(GID) is not None

    class Broken:
        def result_scope(self, gid):
            return None

        def put_result_scope(self, gid, scope):
            raise RuntimeError("disk")

    keep_scope(ctx, Broken(), GID, ["ann"], {})
    stats.close()


class Restored(Central):
    """A central put back to an older version while the board still holds the newer answer."""

    def __init__(self, *, now: set[str], answers: bool = True) -> None:
        super().__init__({"delegation", "result_scope"})
        self.now = now
        self.answers = answers

    def refresh_caps(self) -> bool:
        if self.answers:
            self.caps = set(self.now)
        return self.answers

    def post_result(self, body: dict) -> dict:
        if "result_scope" in body:
            self.posts.append(("refused", body))
            raise _HTTP(400)
        return super().post_result(body)


def _aside(sub) -> list:
    return list((sub.outbox.dir / "orphaned").glob("*.json"))


def _results(sub) -> list:
    return [path for path in sub.outbox.pending() if sub.outbox.load(path)["kind"] == "run_result"]


def _restored(tmp_path, client):
    stats, _client, sub, _lines = _board(tmp_path, None)
    sub.client = client
    _queue_result(stats, sub, {"seats": {"0": ["seen"]}})
    return stats, sub


def test_an_older_central_still_gets_the_result(tmp_path):
    client = Restored(now={"delegation"})
    stats, sub = _restored(tmp_path, client)
    assert sub.flush() == 1
    assert [kind for kind, _body in client.posts] == ["refused", "result"]
    assert set(client.posts[-1][1]) == {"result_event"}
    assert _aside(sub) == [] and _results(sub) == []
    stats.close()


def test_a_refusal_stays_queued_while_central_cannot_say_what_it_takes(tmp_path):
    client = Restored(now={"delegation"}, answers=False)
    stats, sub = _restored(tmp_path, client)
    assert sub.flush() == 0
    assert _aside(sub) == [] and len(_results(sub)) == 1
    client.answers = True
    assert sub.flush(now=time.time() + 601) == 1
    stats.close()


def test_a_refusal_by_a_central_that_takes_the_field_is_set_aside(tmp_path):
    client = Restored(now={"delegation", "result_scope"})
    stats, sub = _restored(tmp_path, client)
    assert sub.flush() == 0
    assert len(_aside(sub)) == 1 and _results(sub) == []
    stats.close()


@pytest.mark.parametrize("kind", ["run_result", "highscore"])
def test_a_scope_central_could_not_take_yet_is_sent_once_it_can(tmp_path, kind):
    stats, client, sub, _lines = _board(tmp_path, {"delegation"})
    scope = {"seats": {"0": ["seen"], "1": ["seen", "noglobal"]}}
    stats.put_result_scope(GID, scope)
    sub.attach_stats(_Carrier(stats))
    payload = {"gid": GID} if kind == "run_result" else {"player": "ann", "run_id": GID, "metric": 5}
    sub.outbox.enqueue(kind, payload)
    assert sub.flush() == 1
    assert "result_scope" not in client.posts[-1][1]
    client.caps.add("result_scope")
    client.posts.clear()
    assert sub.flush() == 1
    assert [(name, body["result_scope"]) for name, body in client.posts] == [("result", scope)]
    client.posts.clear()
    assert sub.flush() == 0 and client.posts == []
    stats.close()


def test_outer_spaces_in_a_name_do_not_turn_its_stats_off(tmp_path):
    ctx = Ctx(tmp_path, None)
    ctx.ids = {"ann": {"npub": "npub1ann"}, "bob": {"npub": "npub1bob"}}
    assert _seats(run_scope(ctx, ["Ann"], {"players": [" Ann "]}))["0"] == ["seen"]
    off = run_scope(ctx, ["Bob", "Ann"], {"players": [" Ann ", "Bob"], "stats_off": [True, False]})
    assert _seats(off) == {"0": ["seen"], "1": ["seen", "stats_off"]}
