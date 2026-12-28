"""Caps-gated jobs, the result attached at send time, and who stays off Global."""
from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from trainer import identity, rig_key
from trainer.central_client import CentralClient, Submitter
from trainer.ocd_verify import check_event
from trainer.outbox import Outbox
from trainer.server import create_app
from trainer.stats.store import StatsStore
from trainer.tests.test_bounce import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

RIG = "seat-n1"
BASE = "https://ocdarts.com/dataset"
PID = "ab" * 32
GID = "run-9"


class _Resp:
    def __init__(self, status: int, reason: str) -> None:
        self.status_code = status
        self._reason = reason

    def json(self) -> dict:
        return {"detail": {"reason": self._reason}}


class _HTTP(Exception):
    def __init__(self, status: int, reason: str) -> None:
        super().__init__(reason)
        self.response = _Resp(status, reason)


class Central:
    """A central that answers from memory. ``caps`` None means the ask itself failed."""

    def __init__(self, caps: set[str] | None) -> None:
        self.base = BASE
        self.caps = caps
        self.posts: list[tuple[str, dict]] = []
        self.fail: tuple[int, str] | None = None

    def has_capability(self, name: str) -> bool | None:
        if self.caps is None:
            return None
        return name in self.caps

    def _send(self, kind: str, body: dict) -> dict:
        self.posts.append((kind, body))
        if self.fail is not None:
            raise _HTTP(*self.fail)
        return {"ok": True}

    def post_rig_key(self, body: dict) -> dict:
        return self._send("rig_key", body)

    def post_result(self, body: dict) -> dict:
        return self._send("result", body)

    def post_delegation_end(self, body: dict) -> dict:
        return self._send("end", body)

    def post_highscore(self, body: dict) -> dict:
        return self._send("highscore", body)

    def post_elo(self, body: dict) -> dict:
        return self._send("elo", body)


class Ledger:
    def __init__(self, gid: str = GID) -> None:
        self.gid = gid
        self.rows: list[dict] = []
        self.ended: float | None = None
        self.patched: list[tuple[str, dict]] = []
        self.stored_ends: set[str] = set()

    def signed_events_for_gid(self, gid: str) -> list[dict]:
        assert gid == self.gid
        return list(self.rows)

    def run_ended_ts(self, gid: str) -> float | None:
        assert gid == self.gid
        return self.ended

    def pass_has_end(self, pid: str) -> bool:
        return pid in self.stored_ends

    def patch_summary(self, run_id: str, patch: dict) -> None:
        self.patched.append((run_id, patch))


def _sub(tmp_path, caps: set[str] | None) -> tuple[Submitter, Central]:
    client = Central(caps)
    sub = Submitter(client, Outbox(str(tmp_path)), auto_flush=False, rig_id=RIG)
    return sub, client


def _key(tmp_path) -> str:
    key = rig_key.load_or_create(str(tmp_path))
    assert key is not None
    return key.pubkey


def _pending(sub: Submitter, kind: str) -> list[dict]:
    out = []
    for path in sub.outbox.pending():
        job = sub.outbox.load(path)
        if job.get("kind") == kind:
            out.append(job)
    return out


def _orphans(sub: Submitter) -> list[dict]:
    folder = Path(sub.outbox.dir) / "orphaned"
    if not folder.is_dir():
        return []
    return [json.loads(path.read_text()) for path in sorted(folder.glob("*.json"))]


def _event(eid: str, created: int, *, tu: bool = False, pid: str = PID) -> dict:
    tags: list[list[str]] = [["e", pid]]
    if tu:
        tags.append(["tu", "1"])
    return {"id": eid, "pubkey": "c" * 64, "created_at": created, "kind": 1701,
            "tags": tags, "content": "{}", "sig": "d" * 128}


def test_bind_url_drops_a_trailing_slash():
    from trainer.m13_send import bind_url
    assert bind_url(BASE + "/") == BASE + "/v1/rigs/key"
    assert bind_url(BASE) == BASE + "/v1/rigs/key"


@pytest.mark.parametrize("caps", [set(), None])
@pytest.mark.parametrize("kind", ["rig_key_bind", "run_result", "delegation_end"])
def test_a_central_without_the_capability_keeps_the_job(tmp_path, caps, kind):
    sub, client = _sub(tmp_path, caps)
    if kind == "rig_key_bind":
        _key(tmp_path)
    payload = {"gid": GID} if kind == "run_result" else {"end": {"id": "e" * 64}}
    if kind != "rig_key_bind":
        sub.outbox.enqueue(kind, payload)
    else:
        sub.outbox.enqueue(kind, {}, first=True)
    now = 1_700_000_000.0
    assert sub.flush(now=now) == 0
    assert client.posts == []
    kept = _pending(sub, kind)
    assert len(kept) == 1
    assert kept[0]["payload"]["defer_until"] == now + 600
    assert _orphans(sub) == []
    assert sub.flush(now=now + 1) == 0
    assert client.posts == []


@pytest.mark.parametrize("status", [404, 405, 410])
@pytest.mark.parametrize("kind", ["rig_key_bind", "run_result", "delegation_end"])
def test_a_missing_route_defers_the_job(tmp_path, status, kind):
    need = "rig_key" if kind == "rig_key_bind" else "delegation"
    sub, client = _sub(tmp_path, {need})
    sub.attach_stats(Ledger())
    if kind == "rig_key_bind":
        _key(tmp_path)
        sub.outbox.enqueue(kind, {}, first=True)
    elif kind == "run_result":
        ledger = Ledger()
        sub.attach_stats(ledger)
        ledger.rows = [_event("a" * 64, 10)]
        sub.outbox.enqueue(kind, {"gid": GID})
    else:
        sub.outbox.enqueue(kind, {"end": {"kind": 1703, "tags": [["e", PID]]}})
    client.fail = (status, "gone")
    now = 1_700_000_000.0
    assert sub.flush(now=now) == 0
    assert len(client.posts) == 1
    assert len(_pending(sub, kind)) == 1
    assert _orphans(sub) == []
    client.posts.clear()
    assert sub.flush(now=now + 1) == 0
    assert client.posts == []


def test_a_successful_job_leaves_the_outbox(tmp_path):
    sub, client = _sub(tmp_path, {"rig_key", "delegation"})
    pubkey = _key(tmp_path)
    ledger = Ledger()
    ledger.rows = [_event("a" * 64, 10)]
    sub.attach_stats(ledger)
    end = {"kind": 1703, "tags": [["e", PID]], "content": ""}
    sub.outbox.enqueue("delegation_end", {"end": end, "defer_until": 0})
    sub.outbox.enqueue("run_result", {"gid": GID})
    assert sub.flush() == 3
    assert _pending(sub, "rig_key_bind") == []
    assert _pending(sub, "run_result") == []
    assert _pending(sub, "delegation_end") == []
    kinds = [kind for kind, _body in client.posts]
    assert kinds == ["rig_key", "end", "result"]
    _bind, proof_body = client.posts[0]
    assert set(proof_body) == {"proof"}
    proof = proof_body["proof"]
    checked = check_event(proof)
    assert checked["kind"] == 27235
    assert checked["tags"] == [
        ["u", BASE + "/v1/rigs/key"], ["method", "POST"], ["rig", RIG]]
    assert checked["content"] == ""
    assert abs(int(proof["created_at"]) - time.time()) <= 300
    assert proof["pubkey"] == pubkey
    _end, end_body = client.posts[1]
    assert end_body == {"end": end}
    _result, result_body = client.posts[2]
    assert set(result_body) == {"result_event"}
    assert result_body["result_event"] == ledger.rows[0]
    from trainer.m13_send import read_confirmed
    assert read_confirmed(str(tmp_path)) == pubkey


def test_a_queued_retirement_is_sent_with_the_proof(tmp_path):
    sub, client = _sub(tmp_path, {"rig_key"})
    _key(tmp_path)
    retirement = {"id": "f" * 64, "kind": 1716, "content": ""}
    sub.outbox.enqueue("rig_key_bind", {"retirement": retirement}, first=True)
    assert sub.flush() == 1
    body = client.posts[0][1]
    assert set(body) == {"proof", "retirement"}
    assert body["retirement"] == retirement
    assert body["proof"]["tags"][0] == ["u", BASE + "/v1/rigs/key"]


def test_key_bound_is_kept_aside_and_the_player_is_not_told(tmp_path, capsys):
    sub, client = _sub(tmp_path, {"rig_key"})
    pubkey = _key(tmp_path)
    sub.outbox.enqueue("rig_key_bind", {}, first=True)
    client.fail = (409, "key_bound")
    assert sub.flush() == 0
    assert sub.rejected == ""
    aside = _orphans(sub)
    assert len(aside) == 1
    assert aside[0]["set_aside"]["reason"] == "key_bound"
    assert _pending(sub, "rig_key_bind") == []
    logged = capsys.readouterr().out
    assert "admin must rebind" in logged
    assert pubkey not in logged


def test_bad_tags_names_the_url_and_is_kept_aside(tmp_path, capsys):
    sub, client = _sub(tmp_path, {"rig_key"})
    _key(tmp_path)
    sub.outbox.enqueue("rig_key_bind", {}, first=True)
    client.fail = (400, "bad_tags")
    assert sub.flush() == 0
    aside = _orphans(sub)
    assert len(aside) == 1
    assert aside[0]["set_aside"]["reason"] == "bad_tags: %s/v1/rigs/key" % BASE
    assert BASE + "/v1/rigs/key" in capsys.readouterr().out


def test_outside_window_stays_queued(tmp_path):
    sub, client = _sub(tmp_path, {"rig_key"})
    _key(tmp_path)
    sub.outbox.enqueue("rig_key_bind", {}, first=True)
    client.fail = (400, "outside_window")
    assert sub.flush() == 0
    assert len(_pending(sub, "rig_key_bind")) == 1
    assert _orphans(sub) == []


def test_highscore_and_elo_send_the_current_version(tmp_path):
    sub, client = _sub(tmp_path, {"delegation"})
    _key(tmp_path)
    ledger = Ledger()
    root = _event("a" * 64, 10)
    amend = _event("c" * 64, 20)
    amend["kind"] = 1706
    ledger.rows = [root, amend]
    sub.attach_stats(ledger)
    sub.outbox.enqueue("highscore", {"player": "Ada", "run_id": GID + "-p0", "metric": 5})
    sub.outbox.enqueue("elo", {"winner": "Ada", "loser": "Bea", "run_id": GID})
    assert sub.flush() == 2
    sent = {kind: body for kind, body in client.posts}
    assert sent["highscore"]["result_event"] == amend
    assert sent["highscore"]["result_event"]["id"] != root["id"]
    assert sent["elo"]["result_event"] == amend
    assert "player_pass_id" not in sent["elo"]
    assert "_m1_ranked" not in sent["elo"]


def test_a_central_without_delegation_gets_todays_rows_and_no_event(tmp_path):
    """A signed run's highscore and elo go to a central without `delegation` as today: no
    result_event (the signed event never leaves the board for a central that did not opt in),
    the queued tags kept (a pass seat's noglobal), and no wait for the signature."""
    sub, client = _sub(tmp_path, {"rig_key"})
    _key(tmp_path)
    ledger = Ledger()
    ledger.ended = time.time()
    ledger.rows = [_event("a" * 64, 10)]
    sub.attach_stats(ledger)
    sub.outbox.enqueue("highscore", {"player": "Ada", "run_id": GID + "-p0", "metric": 5,
                                     "tags": ["noglobal"], "player_pass": {"id": PID}})
    sub.outbox.enqueue("elo", {"winner": "Ada", "loser": "Bea", "run_id": GID})
    sub.flush()
    sent = {kind: body for kind, body in client.posts}
    assert set(sent) >= {"highscore", "elo"}
    assert "result_event" not in sent["highscore"]
    assert "result_event" not in sent["elo"]
    assert sent["highscore"]["tags"] == ["noglobal"]
    assert _pending(sub, "highscore") == [] and _pending(sub, "elo") == []


def test_a_scored_job_waits_while_the_caps_cannot_be_asked(tmp_path):
    """Caps not answered (offline / 5xx): a board with a key keeps the job for the next flush."""
    sub, client = _sub(tmp_path, None)
    _key(tmp_path)
    ledger = Ledger()
    ledger.rows = [_event("a" * 64, 10)]
    sub.attach_stats(ledger)
    sub.outbox.enqueue("highscore", {"player": "Ada", "run_id": GID + "-p0", "metric": 5})
    sub.flush()
    assert client.posts == []
    assert len(_pending(sub, "highscore")) == 1


def test_a_created_at_tie_keeps_the_lower_event_id(tmp_path):
    sub, client = _sub(tmp_path, {"delegation"})
    _key(tmp_path)
    ledger = Ledger()
    low, high = "a" * 64, "b" * 64
    ledger.rows = [_event(low, 50), _event(high, 50)]
    sub.attach_stats(ledger)
    sub.outbox.enqueue("highscore", {"player": "Ada", "run_id": GID, "metric": 5})
    sub.flush()
    (body,) = [item[1] for item in client.posts if item[0] == "highscore"]
    assert body["result_event"]["id"] == low


def test_a_finished_run_waits_for_its_signature_then_sends_without(tmp_path):
    sub, client = _sub(tmp_path, {"delegation"})
    _key(tmp_path)
    ledger = Ledger()
    ledger.ended = 1_000_000.0
    sub.attach_stats(ledger)
    sub.outbox.enqueue("highscore", {
        "player": "Ada", "run_id": GID, "metric": 5, "tags": ["board:seat-n1"],
        "player_pass": {"id": PID, "content": "x"},
    })
    sub.outbox.enqueue("elo", {"winner": "Ada", "loser": "Bea", "run_id": GID, "_m1_ranked": True})
    assert sub.flush(now=ledger.ended + 10) == 0
    assert client.posts == []
    assert len(_pending(sub, "highscore")) == 1
    assert len(_pending(sub, "elo")) == 1
    ledger.rows = [_event("a" * 64, 30)]
    sub.flush(now=ledger.ended + 11)
    early = {kind: body for kind, body in client.posts}
    assert early["highscore"]["result_event"]["id"] == "a" * 64
    assert "noglobal" not in early["highscore"]["tags"]
    assert early["elo"]["result_event"]["id"] == "a" * 64
    assert "_m1_ranked" not in early["elo"]


def test_after_the_window_a_pass_highscore_is_sent_without_an_event(tmp_path):
    sub, client = _sub(tmp_path, {"delegation"})
    _key(tmp_path)
    ledger = Ledger()
    ledger.ended = 1_000_000.0
    sub.attach_stats(ledger)
    sub.outbox.enqueue("highscore", {
        "player": "Ada", "run_id": GID, "metric": 5, "tags": ["board:seat-n1"],
        "player_pass": {"id": PID},
    })
    sub.outbox.enqueue("elo", {"winner": "Ada", "loser": "Bea", "run_id": GID, "_m1_ranked": True})
    sub.flush(now=ledger.ended + 10)
    client.posts.clear()
    sub.flush(now=ledger.ended + 121)
    sent = {kind: body for kind, body in client.posts}
    assert "result_event" not in sent["highscore"]
    assert "noglobal" in sent["highscore"]["tags"]
    assert "_m1_ranked" not in sent["highscore"]
    assert "elo" not in sent
    assert ledger.patched == [(GID, {"elo_status": "local"})]
    assert _pending(sub, "elo") == []


def test_a_resident_elo_after_the_window_is_sent_without_an_event(tmp_path):
    sub, client = _sub(tmp_path, set())
    _key(tmp_path)
    ledger = Ledger()
    ledger.ended = 1_000_000.0
    sub.attach_stats(ledger)
    payload = {"winner": "Ann", "loser": "Bea", "run_id": GID}
    sub.outbox.enqueue("elo", payload)
    sub.flush(now=ledger.ended + 121)
    (body,) = [item[1] for item in client.posts if item[0] == "elo"]
    assert body == payload
    assert ledger.patched == []


def test_throws_name_the_pass_only_for_a_consenting_seat(tmp_path):
    from trainer.pipeline.score import DartFacts, throw_meta
    pubkey = _key(tmp_path)

    class Game:
        name = "count_up"

    st = SimpleNamespace(
        game=Game(), session_dir=SimpleNamespace(name="sess"), round_idx=1,
        player="Ada", model_version="mv", origin="ui", calibration_id="cal",
        game_started_ts=1_700_000_000.5,
    )
    label = {"score": "S20", "sector": 20, "ring": "single"}
    facts = DartFacts(
        tiv=1, label=label, confirmed={"x": 1.0, "y": 2.0}, proposed={"x": 1.0, "y": 2.0},
        source="model", player_id="Ada", run_id=GID, captured_ts=1.0,
    )
    bare = throw_meta(st, SimpleNamespace(app_version="t"), RIG, facts)
    assert bare["run_id"] == GID
    assert "player_pass_id" not in bare and "played_ts" not in bare

    def upload(content: str) -> dict:
        return {"player_npub": "", "player_pass": {"id": PID, "content": content}}

    consenting = SimpleNamespace(app_version="t", out_dir=str(tmp_path),
                                 upload_identity=lambda name: upload("ocd-consent:v1:" + pubkey))
    meta = throw_meta(st, consenting, RIG, facts)
    assert meta["run_id"] == GID
    assert meta["player_pass_id"] == PID
    assert meta["played_ts"] == 1_700_000_000
    play = SimpleNamespace(app_version="t", out_dir=str(tmp_path),
                           upload_identity=lambda name: upload(""))
    plain = throw_meta(st, play, RIG, facts)
    assert plain["run_id"] == GID
    assert "player_pass_id" not in plain and "played_ts" not in plain


def test_an_abandoned_consenting_run_queues_one_run_result(tmp_path):
    from trainer.sign_run import _logged
    sub, _client = _sub(tmp_path, set())
    evt: dict[str, object] = {
        "kind": 1701, "tags": [["e", PID]],
        "content": json.dumps({"gid": GID, "outcome": "abandoned"}),
    }
    ctx = SimpleNamespace(submitter=sub)
    _logged(ctx, evt, 4)
    _logged(ctx, evt, 4)
    assert len(_pending(sub, "run_result")) == 1
    assert _pending(sub, "run_result")[0]["payload"] == {"gid": GID}
    play: dict[str, object] = {
        "kind": 1701, "tags": [],
        "content": json.dumps({"gid": "other", "pl": [{"anon": True}]}),
    }
    _logged(ctx, play, 1)
    assert [job["payload"]["gid"] for job in _pending(sub, "run_result")] == [GID]
    sub.board_runs.add("scored")
    scored: dict[str, object] = {
        "kind": 1701, "tags": [["e", PID]],
        "content": json.dumps({"gid": "scored", "outcome": "abandoned"}),
    }
    _logged(ctx, scored, 1)
    assert [job["payload"]["gid"] for job in _pending(sub, "run_result")] == [GID]


def test_a_result_does_not_queue_a_second_pass_end(tmp_path):
    """A result sent to a delegation central notes the pass end already queued for it; that end
    goes once (the result is only attached for a central that advertises delegation)."""
    sub, client = _sub(tmp_path, {"delegation"})
    _key(tmp_path)
    ledger = Ledger()
    ledger.rows = [_event("a" * 64, 10)]
    sub.attach_stats(ledger)
    end = {"kind": 1703, "tags": [["e", PID]], "content": ""}
    sub.outbox.enqueue("highscore", {"player": "Ada", "run_id": GID, "metric": 1})
    sub.outbox.enqueue("delegation_end", {"end": end})
    sub.flush()
    assert PID in sub._ends_seen
    assert [kind for kind, _body in client.posts] == ["highscore", "end"]
    assert _pending(sub, "delegation_end") == []


def _mark_ctx(tmp_path, *, reliable: bool, cap: bool, consent: bool, on_pass: bool,
              npub: str = "npub1x", make_key: bool = True):
    from trainer import clock
    pubkey = _key(tmp_path) if make_key else ""
    content = ("ocd-consent:v1:" + pubkey) if consent and pubkey else ""
    st = SimpleNamespace(
        run_id="run-1", clock_synced_run="run-1", clock_synced_at_start=reliable,
        game_started_ts=1_000.0, config={}, player="Ada",
    )
    client = SimpleNamespace(has_capability=lambda name: cap and name == "delegation")
    ctx = SimpleNamespace(
        out_dir=str(tmp_path), st=st, submitter=SimpleNamespace(client=client, configured=True),
        upload_identity=lambda name: {"player_npub": npub, "player_pass": {"id": PID, "content": content}},
        player_is_guest=lambda name: on_pass,
        player_is_household=lambda name, started_ts=None: False,
        played_on_a_pass=lambda name: on_pass,
        rig_id=RIG, identity=None, elog=lambda *a, **k: None,
    )
    return ctx, clock


def test_marking_matrix(tmp_path, monkeypatch):
    from trainer.m13_send import elo_gate, off_global
    from trainer import clock
    monkeypatch.setattr(clock, "clock_synced", lambda: True)

    def marked(**kw) -> bool:
        ctx, _clock = _mark_ctx(tmp_path, **kw)
        return off_global(ctx, "Ada", npub="npub1x", roster_off=False, on_pass=kw["on_pass"])

    assert marked(reliable=True, cap=True, consent=True, on_pass=True) is False
    assert marked(reliable=True, cap=False, consent=True, on_pass=True) is True
    assert marked(reliable=True, cap=True, consent=False, on_pass=True) is True
    assert marked(reliable=False, cap=True, consent=True, on_pass=False) is True
    bare, _clock = _mark_ctx(tmp_path / "nokey", reliable=False, cap=True, consent=False,
                             on_pass=False, make_key=False)
    assert off_global(bare, "Ann", npub="npub1ann", roster_off=False, on_pass=False) is False

    def gate(**kw) -> str:
        ctx, _clock = _mark_ctx(tmp_path, **kw)
        return elo_gate(ctx, ["Ada", "Bea"], False, False)

    assert gate(reliable=True, cap=True, consent=True, on_pass=True) == "consent"
    assert gate(reliable=True, cap=False, consent=True, on_pass=True) == "local"
    assert gate(reliable=True, cap=True, consent=False, on_pass=True) == "local"
    assert gate(reliable=False, cap=True, consent=True, on_pass=False) == "local"
    resident, _clock = _mark_ctx(tmp_path / "resident", reliable=False, cap=False,
                                 consent=False, on_pass=False, make_key=False)
    assert elo_gate(resident, ["Ann", "Bea"], False, False) == "today"


def test_record_highscore_posts_ranked_for_a_consenting_pair(tmp_path, monkeypatch):
    from trainer import clock
    from trainer.pipeline.score import record_highscore
    monkeypatch.setattr(clock, "clock_synced", lambda: True)
    ctx, _clock = _mark_ctx(tmp_path, reliable=True, cap=True, consent=True, on_pass=True)
    ctx.post_board = lambda *_a, **_k: None
    posted: list[dict] = []

    class Sub:
        configured = True
        client = ctx.submitter.client

        def post_elo(self, payload: dict) -> None:
            posted.append(payload)

    ctx.submitter = Sub()
    ctx.stats_safe = lambda fn: fn()
    ctx.stats = SimpleNamespace(
        finish_game=lambda **_k: None, patch_summary=lambda *_a, **_k: None)
    ctx.st.game = SimpleNamespace(
        name="match501", is_opening_phase=False, ranked=True, result=("Ada", "Bea"),
        legs_to_win=2, legs=[1, 0], games=[SimpleNamespace(start=501)],
        per_player_stats=False, metric=1.0, metric_kind="legs", state=lambda: {})
    record_highscore(SimpleNamespace(st=ctx.st, ctx=ctx))
    assert posted and posted[0]["_m1_ranked"] is True
    assert posted[0]["run_id"] == "run-1"


def test_a_consenting_seat_is_unmarked_on_the_board_and_a_play_only_seat_is_not(
        tmp_path, monkeypatch):
    from trainer import clock
    from trainer.pipeline import core
    from trainer.tests.test_pass_ends import _guest
    from trainer.tests.test_play_time_uploads import _hs, _real, _sent
    monkeypatch.setattr(clock, "clock_synced", lambda: True)
    monkeypatch.setattr(core, "clock_synced", lambda: True)
    c, sub, client = _real(tmp_path)
    client.has_capability = lambda name: name == "delegation"
    _guest(c, consent=True, name="Ada", seed="ada")
    assert c.post("/game/new", json={"mode": "count_up", "player": "Ada", "config": {}}).status_code == 200
    c.app.state.ctx.post_board(_hs("Ada"))
    queued = [sub.outbox.load(p)["payload"] for p in sub.outbox.pending()
              if sub.outbox.load(p)["kind"] == "highscore"]
    assert len(queued) == 1
    assert "noglobal" not in queued[0]["tags"]
    assert queued[0]["player_pass_id"]
    assert type(queued[0]["played_ts"]) is int
    # No signed event for this run: the send puts the pass row back off Global.
    sub.flush()
    hs = _sent(client, "highscore")
    assert hs and "noglobal" in hs[-1]["tags"]
    assert hs[-1]["player_pass_id"] == queued[0]["player_pass_id"]
    assert "result_event" not in hs[-1]

    c2, sub2, client2 = _real(tmp_path / "play")
    client2.has_capability = lambda name: name == "delegation"
    _guest(c2, consent=False, name="Bea", seed="bea")
    assert c2.post("/game/new", json={"mode": "count_up", "player": "Bea", "config": {}}).status_code == 200
    c2.app.state.ctx.post_board(_hs("Bea"))
    sub2.flush()
    play = _sent(client2, "highscore")
    assert play and "noglobal" in play[-1]["tags"]
    assert "player_pass_id" not in play[-1]


def test_tu_marks_a_resident_only_when_the_board_holds_a_key(tmp_path, monkeypatch):
    from trainer import clock
    from trainer.pipeline import core
    from trainer.tests.test_play_time_uploads import _hs, _real, _sent
    monkeypatch.setattr(clock, "clock_synced", lambda: False)
    monkeypatch.setattr(core, "clock_synced", lambda: False)
    c, sub, client = _real(tmp_path)
    _key(tmp_path)
    c.post("/identity/new", json={"player": "Ann"})
    c.post("/game/new", json={"mode": "count_up", "player": "Ann", "config": {}})
    c.app.state.ctx.post_board(_hs("Ann"))
    sub.flush()
    (hs,) = _sent(client, "highscore")
    assert "noglobal" in hs["tags"]

    c2, sub2, client2 = _real(tmp_path / "nokey")
    c2.post("/identity/new", json={"player": "Ann"})
    c2.post("/game/new", json={"mode": "count_up", "player": "Ann", "config": {}})
    c2.app.state.ctx.post_board(_hs("Ann"))
    sub2.flush()
    (plain,) = _sent(client2, "highscore")
    assert "noglobal" not in plain["tags"]


def test_the_clock_line_follows_an_injected_probe(tmp_path, monkeypatch):
    from trainer.pipeline import events as ev
    from trainer.central_client import NullCentral
    monkeypatch.setattr(ev, "clock_synced", lambda: False)
    uploading = NullCentral()
    uploading.configured = True     # the line is only said by a board that uploads (test_clock_line_status)
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", telemetry_start=False,
                     submitter=uploading)
    client = TestClient(app)
    assert client.get("/status").json()["clock_synced"] is False
    monkeypatch.setattr(ev, "clock_synced", lambda: True)
    assert client.get("/status").json()["clock_synced"] is True
    here = Path(__file__).resolve().parent
    render = (here / ".." / "ui" / "src" / "app" / "render.ts").read_text(encoding="utf-8")
    line = (here / ".." / "ui" / "src" / "lib" / "clock_line.ts").read_text(encoding="utf-8")
    sentence = "Board clock not synced \u2014 games stay local until time syncs."
    assert sentence in line
    assert render.index("v.clock_synced===false") > render.index("v.central_unconnected")


def test_has_capability_remembers_a_no_and_not_a_failed_ask(monkeypatch):
    import httpx
    client = CentralClient("https://example.test/dataset/", "tok")
    assert client.base == "https://example.test/dataset"

    class Yes:
        status_code = 200

        def json(self):
            return {"capabilities": ["rig_key"]}

        def raise_for_status(self):
            return None

    monkeypatch.setattr(httpx, "get", lambda *_a, **_k: Yes())
    assert client.has_capability("rig_key") is True
    assert client.has_capability("delegation") is False

    class Missing:
        status_code = 404

        def raise_for_status(self):
            raise AssertionError("a 404 is not raised")

    fresh = CentralClient("https://example.test/dataset", "tok")
    monkeypatch.setattr(httpx, "get", lambda *_a, **_k: Missing())
    assert fresh.has_capability("delegation") is False

    def boom(*_a, **_k):
        raise OSError("offline")

    offline = CentralClient("https://example.test/dataset", "tok")
    monkeypatch.setattr(httpx, "get", boom)
    assert offline.has_capability("delegation") is None


def test_run_ended_ts_is_the_latest_finished_sibling(tmp_path):
    store = StatsStore(str(tmp_path))
    store.start_multi([(GID, "Ada"), (GID + "-p0", "Ada")], "count_up", {}, RIG, 10.0)
    store.finish_game(GID, 100.0, 1.0, "points", {})
    store.finish_game(GID + "-p0", 150.0, 2.0, "points", {})
    assert store.run_ended_ts(GID) == 150.0
    store.new_game("live", "count_up", {}, "Ada", RIG, 200.0)
    assert store.run_ended_ts("live") is None


def test_event_tu_reads_the_content_flag_and_the_tag():
    from trainer.m13_send import event_tu
    assert event_tu("nope") is False
    assert event_tu({"content": json.dumps({"tu": True}), "tags": []}) is True
    assert event_tu({"content": "{}", "tags": None}) is False
    assert event_tu({"content": "{}", "tags": [["tu", "1"]]}) is True
    assert event_tu({"content": json.dumps({"tu": False}), "tags": []}) is False


def test_a_non_anon_seat_with_a_pubkey_consents_and_a_bad_shape_does_not():
    from trainer.m13_send import consenting_result
    seat = {"tags": [], "content": json.dumps({"pl": [{"pk": "ab"}]})}
    assert consenting_result(seat) is True
    assert consenting_result({"tags": [], "content": json.dumps({"pl": [{"anon": True, "pk": "ab"}]})}) is False
    assert consenting_result({"tags": [], "content": json.dumps({"pl": [{"pk": ""}]})}) is False
    assert consenting_result(5) is False
    assert consenting_result({"tags": [], "content": "{"}) is False
    assert consenting_result({"tags": [], "content": {"pl": 5}}) is False


def test_still_expected_needs_a_key_a_known_run_and_an_end_time():
    from trainer.m13_send import still_expected

    class Quiet:
        def __init__(self, ended: float | None) -> None:
            self.ended = ended

        def signed_events_for_gid(self, gid: str) -> list:
            return []

        def run_ended_ts(self, gid: str) -> float | None:
            return self.ended

    now = 1_000_010.0
    waiting = Quiet(1_000_000.0)
    assert still_expected(waiting, GID, now, False) is False
    assert still_expected(waiting, "", now, True) is False
    assert still_expected(Quiet(None), GID, now, True) is False
    assert still_expected(waiting, GID, now, True) is True


def test_a_bool_end_time_is_not_an_end():
    from trainer.m13_send import still_expected

    class BoolEnd:
        def signed_events_for_gid(self, gid: str) -> list:
            return []

        def run_ended_ts(self, gid: str) -> bool:
            return True

    assert still_expected(BoolEnd(), GID, 50.0, True) is False


def test_a_pass_row_is_off_global_when_central_no_longer_lists_delegation():
    from trainer.m13_send import shape_upload
    row: dict[str, object] = {"run_id": "run-1", "tags": ["trainer"], "player_pass": {"kind": 31210}}
    assert shape_upload("highscore", row, None, 0.0, False) == (
        "post", {**row, "tags": ["trainer", "noglobal"]})
    resident: dict[str, object] = {"run_id": "run-1", "tags": ["trainer"]}
    assert shape_upload("highscore", resident, None, 0.0, False) == ("post", resident)


def test_shape_upload_strips_the_flag_without_a_key_and_posts_a_plain_row():
    from trainer.m13_send import shape_upload
    flagged: dict[str, object] = {"run_id": GID, "_m1_ranked": True, "winner": "Ada", "loser": "Bea"}
    assert shape_upload("elo", flagged, None, 0.0, False) == (
        "post", {"run_id": GID, "winner": "Ada", "loser": "Bea"})
    ledger = Ledger()
    ledger.ended = 1_000.0
    plain: dict[str, object] = {"run_id": GID, "player": "Ada", "metric": 5}
    action, body = shape_upload("highscore", plain, ledger, ledger.ended + 121, True)
    assert action == "post" and body is plain


def test_a_clock_unsynced_at_send_stays_marked_and_a_bool_start_does_not_count(
        tmp_path, monkeypatch):
    from trainer import clock
    from trainer.m13_send import off_global, time_reliable
    ctx, _clock = _mark_ctx(tmp_path, reliable=True, cap=True, consent=True, on_pass=True)
    monkeypatch.setattr(clock, "clock_synced", lambda: False)
    assert time_reliable(ctx) is False
    assert off_global(ctx, "Ada", npub="npub1x", roster_off=False, on_pass=True) is True
    monkeypatch.setattr(clock, "clock_synced", lambda: True)
    ctx.st.game_started_ts = True
    assert time_reliable(ctx) is False


def test_any_seat_off_or_a_detached_board_keeps_ranked_local(tmp_path, monkeypatch):
    from trainer import clock
    from trainer.m13_send import elo_gate
    monkeypatch.setattr(clock, "clock_synced", lambda: True)
    ctx, _clock = _mark_ctx(tmp_path, reliable=True, cap=True, consent=True, on_pass=True)
    assert elo_gate(ctx, ["Ada"], False, False) == "consent"
    assert elo_gate(ctx, ["Ada"], True, False) == "local"
    assert elo_gate(ctx, ["Ada"], False, True) == "local"


def test_a_pending_board_job_is_not_queued_again_as_a_run_result(tmp_path):
    from trainer.m13_send import queue_run_result
    sub, _client = _sub(tmp_path, set())
    sub.outbox.enqueue("highscore", {"player": "Ada", "run_id": GID + "-p0", "metric": 1})
    assert GID not in sub.board_runs
    evt = {"tags": [["e", PID]], "content": json.dumps({"gid": GID})}
    queue_run_result(SimpleNamespace(submitter=sub), evt)
    assert _pending(sub, "run_result") == []


def test_a_detached_board_and_a_result_with_no_gid_queue_nothing(tmp_path):
    from trainer.m13_send import queue_run_result
    sub, _client = _sub(tmp_path, set())
    evt = {"tags": [["e", PID]], "content": json.dumps({"gid": GID})}
    sub.configured = False
    queue_run_result(SimpleNamespace(submitter=sub), evt)
    assert _pending(sub, "run_result") == []
    sub.configured = True
    bare = {"tags": [["e", PID]], "content": json.dumps({"outcome": "abandoned"})}
    queue_run_result(SimpleNamespace(submitter=sub), bare)
    assert _pending(sub, "run_result") == []


def test_write_confirmed_ignores_a_short_pubkey(tmp_path):
    from trainer.m13_send import write_confirmed
    write_confirmed(str(tmp_path), "ab")
    assert not (tmp_path / ".rig-key-confirmed").exists()


def test_base_gid_rejects_an_empty_run_and_content_rejects_a_bad_object():
    from trainer.m13_send import base_gid, content_body, current_version, pass_ids, version_for
    assert base_gid("") is None
    assert base_gid(GID + "-p2") == GID
    assert content_body([1, 2]) is None
    assert content_body({1: "a"}) is None
    assert content_body('{"tu": true}') == {"tu": True}
    assert pass_ids("x") == []
    assert pass_ids({"tags": None}) == []
    assert pass_ids({"tags": [["e", PID], ["e", PID]]}) == [PID]
    assert current_version(None) is None

    class AnyGid:
        def signed_events_for_gid(self, gid: object) -> list:
            return [_event("a" * 64, 10)]

    assert version_for(AnyGid(), "") is None


def test_a_seat_with_no_household_check_is_not_on_a_pass():
    from trainer.m13_send import _on_pass
    ctx = SimpleNamespace(player_is_guest=lambda name: False)
    assert _on_pass(ctx, "Ada") is False


def test_consent_id_without_a_key_is_none_and_a_bool_played_time_is_dropped(tmp_path):
    from trainer.m13_send import _pass_event, consent_fields, consent_id
    bare = SimpleNamespace(
        out_dir=str(tmp_path),
        upload_identity=lambda name: {"player_pass": {"id": PID, "content": ""}},
    )
    assert consent_id(bare, "Ada") is None
    ctx, _clock = _mark_ctx(tmp_path / "k", reliable=True, cap=True, consent=True, on_pass=True)
    assert consent_fields(ctx, "Ada", True) == {}
    assert consent_fields(ctx, "Ada", 1_700_000_000.5)["played_ts"] == 1_700_000_000
    assert _pass_event(SimpleNamespace(upload_identity=lambda name: ["nope"]), "Ada") is None
    bad_key = SimpleNamespace(upload_identity=lambda name: {"player_pass": {1: "x", "id": PID}})
    assert _pass_event(bad_key, "Ada") is None


def test_note_board_run_ignores_a_bad_payload_and_a_missing_set(tmp_path):
    from trainer.m13_send import note_board_run
    sub, _client = _sub(tmp_path, set())
    note_board_run(sub, "nope")
    note_board_run(sub, {"run_id": ""})
    assert sub.board_runs == set()
    bare = SimpleNamespace()
    note_board_run(bare, {"run_id": GID})
    assert not hasattr(bare, "board_runs")
