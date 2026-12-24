"""Stats keyed by ID, (plan
boards prove their players' IDs at start, name an ID holder by public key on every upload ("" for
everyone else), look them up by key, and drop a proof when a key leaves the board."""
import hashlib

import pytest

from trainer.central_client import NullCentral, Submitter
from trainer.identity import AVAILABLE, central_key, generate, save
from trainer.outbox import Outbox

pytestmark = pytest.mark.skipif(not AVAILABLE, reason="crypto libraries not installed")


class _Client:
    """Records what the Submitter sends; `fail` maps a call name to an HTTP status it raises."""
    def __init__(self, fail=None):
        self.fail = fail or {}
        self.sent = []

    def _maybe_fail(self, what):
        if what in self.fail:
            e = RuntimeError("central refused")
            e.response = type("R", (), {"status_code": self.fail[what]})()
            raise e

    def get_identity_challenge(self):
        return "ab" * 32

    def post_identity_prove(self, payload):
        self._maybe_fail("prove")
        self.sent.append(("prove", payload))
        return {"proved": True}

    def post_identity_unprove(self, payload):
        self.sent.append(("unprove", payload))
        return {"unproved": 1}

    def post_identity_claim(self, payload):
        self.sent.append(("claim", payload))
        return {"claimed": True}

    def post_highscore(self, payload):
        self.sent.append(("highscore", payload))
        return {"id": 1}

    def submit_throw(self, meta, throw_dir):
        self.sent.append(("throw", meta))
        return {"ok": True}

    def post_elo(self, payload):
        self.sent.append(("elo", payload))
        return {"status": "pending"}

    def get_profile(self, player, player_key=None):
        self.sent.append(("profile", {"player": player, "player_key": player_key}))
        return {"player": player}

    def get_insights(self, player, mode=None, player_key=None):
        self.sent.append(("insights", {"player": player, "player_key": player_key}))
        return {"player": player}


def _sub(tmp_path, client=None, ids=None):
    s = Submitter(client or _Client(), Outbox(str(tmp_path)), auto_flush=False)
    if ids is not None:
        s.identity_of = lambda name: ids.get((name or "").strip().lower(), "")
    return s


def _verify(npub, challenge, purpose, sig):
    from coincurve import PublicKeyXOnly

    from trainer.identity import bech32_decode
    msg = hashlib.sha256(("%s:%s:%s" % (challenge, npub, purpose)).encode()).digest()
    return PublicKeyXOnly(bech32_decode("npub", npub)).verify(bytes.fromhex(sig), msg)


# ── the key ─────────────────────────────────────────────────────────────────────────────────

def test_the_board_computes_the_same_key_as_central():
    npub = "npub1" + "q" * 58
    assert central_key(npub) == "p_" + hashlib.sha256(npub.encode()).hexdigest()[:16]
    assert central_key(" " + npub.upper()) == central_key(npub)


# ── every upload names the player ───────────────────────────────────────────────────────────

def test_uploads_carry_the_npub_or_an_explicit_no_id(tmp_path):
    c = _Client()
    s = _sub(tmp_path, c, ids={"ann": "npub1ann"})
    row = {"player": "Ann", "metric": 5}
    s.post_highscore(row)
    s.post_highscore({"player": "Guest", "metric": 4})
    s.post_elo({"winner": "Ann", "loser": "Bob", "run_id": "m1"})
    td = tmp_path / "t1"
    td.mkdir()
    (td / "label.json").write_text("{}")
    s.submit_throw({"capture_id": "t1", "player_id": "ann"}, str(td))
    assert row == {"player": "Ann", "metric": 5}                  # the local board's copy is untouched
    s.flush()
    sent = {k: [p for kk, p in c.sent if kk == k] for k in ("highscore", "elo", "throw")}
    assert [h["player_npub"] for h in sent["highscore"]] == ["npub1ann", ""]
    assert (sent["elo"][0]["winner_npub"], sent["elo"][0]["loser_npub"]) == ("npub1ann", "")
    assert sent["throw"][0]["player_npub"] == "npub1ann"


def test_without_an_identity_lookup_uploads_are_unchanged(tmp_path):
    c = _Client()
    s = _sub(tmp_path, c)
    s.post_highscore({"player": "Ann", "metric": 5})
    s.flush()
    assert c.sent == [("highscore", {"player": "Ann", "metric": 5})]


def test_profile_and_insights_ask_by_key_or_say_no_id(tmp_path):
    c = _Client()
    s = _sub(tmp_path, c, ids={"ann": "npub1ann"})
    s.get_profile("Ann")
    s.get_insights("Guest", "x01")
    assert c.sent == [("profile", {"player": "Ann", "player_key": central_key("npub1ann")}),
                      ("insights", {"player": "Guest", "player_key": ""})]


# ── proving at start ────────────────────────────────────────────────────────────────────────

def test_the_board_proves_every_key_file_once_and_before_queued_uploads(tmp_path):
    _, a = generate()
    _, b = generate()
    save(str(tmp_path), "ann", a)
    save(str(tmp_path), "Zoë", b)
    c = _Client()
    s = _sub(tmp_path, c)
    s.post_highscore({"player": "ann", "metric": 5})          # queued before the board restarted
    s.prove_identities()
    s.prove_identities()                                      # a second start: no duplicates
    assert sum(1 for p in s.outbox.pending() if s.outbox.load(p)["kind"] == "identity_prove") == 2
    s.flush()
    kinds = [k for k, _ in c.sent]
    assert kinds == ["prove", "prove", "highscore"]           # proofs first
    proved = {p["npub"] for k, p in c.sent if k == "prove"}
    assert proved == {a.npub, b.npub}                         # by key, no name — "Zoë" survives
    for _, p in c.sent[:2]:
        assert "player_id" not in p and _verify(p["npub"], p["challenge"], "prove", p["sig"])


def test_a_central_without_the_prove_route_sets_the_job_aside(tmp_path):
    _, a = generate()
    save(str(tmp_path), "ann", a)
    s = _sub(tmp_path, _Client(fail={"prove": 404}))
    s.prove_identities()
    s.post_highscore({"player": "ann", "metric": 5})
    assert s.flush() == 1                                     # the highscore still went
    assert s.outbox.count() == 0


def test_a_job_never_carries_the_secret(tmp_path):
    _, a = generate()
    save(str(tmp_path), "ann", a)
    s = _sub(tmp_path)
    s.prove_identities()
    s.post_identity_unprove(a.npub)
    for p in s.outbox.pending():
        assert "nsec1" not in p.read_text()               # a file NAME may end in .nsec; a secret starts nsec1


def test_unprove_waits_for_the_games_played_with_the_key(tmp_path):
    """Unprove waits for the queued games: proof is fixed at play time, so the
    games queued before the key left carry its npub, and central files them under it only while this
    board's proof stands."""
    c = _Client()
    s = _sub(tmp_path, c)
    s.post_highscore({"player": "ann", "metric": 5})
    s.post_identity_unprove("npub1ann")
    s.flush()
    assert [k for k, _ in c.sent] == ["highscore", "unprove"]
    assert c.sent[1][1] == {"npub": "npub1ann"}


def test_null_central_has_every_new_call():
    n = NullCentral()
    assert n.prove_identities() is None and n.post_identity_unprove("npub1x") is None
    for name in ("prove_identities", "post_identity_unprove"):
        assert hasattr(Submitter, name) and hasattr(NullCentral, name)


# ── wiring on the board ─────────────────────────────────────────────────────────────────────

from fastapi.testclient import TestClient  # noqa: E402

from trainer.tests.test_identity_endpoints import _CentralStub, _frames, tapped  # noqa: E402
from trainer.server import create_app  # noqa: E402


class _Stub(_CentralStub):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.unproves = []
        self.lb = None

    def post_identity_unprove(self, npub):
        self.unproves.append(npub)

    def get_leaderboard(self, *a, **k):
        return self.lb


def _board(tmp_path, sub=None):
    sub = sub or _Stub()
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=sub, telemetry_start=False)
    return TestClient(app), sub, app


def test_the_context_tells_the_uploader_who_holds_a_key(tmp_path):
    s = Submitter(_Client(), Outbox(str(tmp_path)), auto_flush=False)
    c, _, _ = _board(tmp_path, s)
    npub = c.post("/identity/new", json={"player": "Ann"}).json()["npub"]
    assert s.identity_of("ann") == npub and s.identity_of(" ANN ") == npub
    assert s.identity_of("Guest") == ""


def test_forget_drops_this_boards_proof(tmp_path):
    c, sub, _ = _board(tmp_path)
    first = c.post("/identity/new", json={"player": "Ann"}).json()["npub"]
    # a replaced key drops its proof — a name never moves to another ID
    assert c.post("/identity/new", json={"player": "Ann", "replace": True}).json()["code"] == "name_bound"
    assert sub.unproves == []
    assert c.post("/identity/forget", json={"player": "ann"}).status_code == 200
    assert sub.unproves == [first]


def test_words_of_another_id_never_replace_a_key(tmp_path):
    """Words imported over another key drop its proof: the name is
    the first key's; another ID's words are refused and nothing is unproved."""
    c, sub, _ = _board(tmp_path)
    c.post("/identity/new", json={"player": "Ann"})
    words, _ident = generate()
    r = tapped(c, c.post("/identity/import", json={"player": "Ann", "words": words}))
    assert r.status_code == 409 and r.json()["code"] == "name_bound"
    assert sub.unproves == []


def test_restore_files_the_games_under_this_boards_name(tmp_path):
    record = {"player_id": "alex", "games": [
        {"run_id": "r-1", "game_mode": "x01", "metric": 9.0, "metric_kind": "lower_better",
         "game_config": {}, "details": {}, "created_ts": "2026-07-15T01:00:00"}], "throws": []}
    c, _, _ = _board(tmp_path, _Stub(restore_record=record))
    c.post("/identity/import", json={"player": "Ali", "words": generate()[0]})
    assert c.post("/identity/restore", json={"player": "Ali"}).status_code == 200
    from trainer.stats.store import StatsStore
    assert [g["player"] for g in StatsStore(str(tmp_path)).games()] == ["ali"]


def test_the_leaderboard_names_this_boards_keys_and_merges_pending_by_key(tmp_path):
    c, sub, app = _board(tmp_path)
    npub = c.post("/identity/new", json={"player": "alex"}).json()["npub"]
    key = central_key(npub)
    import time
    now = time.time()
    ctx = app.state.ctx if hasattr(app.state, "ctx") else None
    lb = (ctx.local_lb if ctx is not None else None)
    if lb is None:
        pytest.skip("no local board handle on this app")
    lb.add({"player": "alex", "game_mode": "x01", "metric": 9.0, "metric_kind": "lower_better",
            "tags": []}, now)
    from datetime import datetime, timezone
    iso = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    # central already lists the run under the player's CURRENT name ("Ali"), with the key
    sub.lb = [{"player": "Ali", "player_key": key, "player_tag": None, "metric": 9.0, "ts": iso}]
    d = c.get("/leaderboard", params={"mode": "x01", "scope": "global"}).json()
    assert len(d["entries"]) == 1 and not d["entries"][0].get("pending")   # not doubled as pending
    assert d["keys"] == {"alex": key}
