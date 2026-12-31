"""A 1701 built from the live game, signed, and amended. Plus the two
fail-closed backup fixes (an unsigned K is replaced; residents/ is in the daily backup)."""
import hashlib
import io
import json
import os
import secrets
import tarfile
from typing import cast

import pytest

from trainer import backup, board_residents, guest_pass as gp, identity, result_event, rig_key
from trainer.games.cricket import TARGETS, Cricket
from trainer.games.multiplayer import MultiPlayer
from trainer.games.registry import make_game
from trainer.games.teams import TeamGame
from trainer.games.x01 import X01
from trainer.ocd_verify import canonical_json, verify_amendment, verify_result
from trainer.stats.store import StatsStore

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

RIG = "seat-n1"
PLAYED = 1790000600
ENDED = 1790001500
PASS_AT = 1790000400
SIGN_AT = 1790001500
GID = "r-" + "ab" * 12
_SHAPE = {
    "cor", "dur", "ended_ts", "gid", "legs", "mode", "mp", "outcome", "passes",
    "pl", "played_ts", "rig", "rules", "v", "win",
}
_NINE = "0:T20,T20,T20|0:T20,T20,T20|0:T20,T19,D12"


def _mode(path) -> int:
    return os.stat(path).st_mode & 0o777


def _board(tmp_path, name="board"):
    out = tmp_path / name
    out.mkdir()
    store = StatsStore(str(out))
    return out, store


def _key(out):
    key = rig_key.load_or_create(str(out))
    assert key is not None
    return key


def _open(store, gid=GID):
    store.new_game(gid + "-p0", "x01", {"start": 301}, "Ada", RIG, float(PLAYED))


def _dart(i, score, thrower="Ada", leg=1, round_idx=0, **extra):
    row = {
        "id": i, "score": score, "ring": None, "bounce": 0, "voided": 0,
        "context": {"thrower": thrower, "leg": leg}, "round_idx": round_idx,
    }
    row.update(extra)
    return row


def _nine():
    scores = ["T20", "T20", "T20", "T20", "T20", "T20", "T20", "T19", "D12"]
    rows = [_dart(0, "T1", voided=1, round_idx=0)]
    for n, score in enumerate(scores, start=1):
        rows.append(_dart(n, score, round_idx=(n - 1) // 3))
    return rows


def _phone(signer, k, name, *, consent, created=PASS_AT):
    guest = identity.generate()[1].pubkey_xonly.hex()
    tags = gp.build_tags(
        secrets.token_hex(16), guest, RIG, created + 36000, name, secrets.token_hex(16))
    content = ("ocd-consent:v1:" + k) if consent else ""
    return identity.sign_event(signer, {
        "kind": gp.KIND_PASS, "created_at": created, "content": content, "tags": tags,
    })


def _sign(store, game, throws, seats, key, *, outcome="finished", played=PLAYED,
          ended=ENDED, start_sync=True, now_sync=True, created=SIGN_AT, gid=GID):
    return result_event.sign_or_amend(
        store, game, [{"run_id": gid + "-p0", "config": {"start": 301, "catch_up": False}}],
        throws, seats, rig_id=RIG, rig_key=key,
        played_ts=float(played), ended_ts=float(ended), outcome=outcome,
        clock_synced_at_start=start_sync, clock_synced_now=now_sync,
        created_at=created, received_ts=float(created))


def _body(evt):
    assert evt is not None and evt.get("kind") == 1701
    verify_result(evt, rig_id=RIG)
    raw = evt["content"]
    assert type(raw) is str
    parsed = json.loads(raw)
    assert canonical_json(parsed) == raw
    return parsed


def _content(built: dict[str, object]) -> dict[str, object]:
    raw = built["content"]
    if type(raw) is not dict:
        raise AssertionError("content")
    return cast(dict[str, object], raw)


def _tokens(legs):
    n = 0
    for leg in legs:
        for part in leg["t"].split("|"):
            n += len(part.split(":", 1)[1].split(","))
    return n


def _db(tmp_path, name="src-db") -> bytes:
    src = tmp_path / name
    src.mkdir()
    store = StatsStore(str(src))
    try:
        store.new_game("A", "501", {}, "ada", RIG, 1.0)
    finally:
        store.close()
    return (src / "stats.db").read_bytes()


def _tar(path, members):
    with tarfile.open(path, "w:") as tar:
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


def test_a_solo_nine_darter_matches_the_appendix_shape(tmp_path):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        player = identity.generate()[1]
        seat = _phone(player, key.pubkey, "Jöhn", consent=True)
        game = X01(501, True)
        _open(store)
        evt = _sign(store, game, _nine(), [seat], key)
        body = _body(evt)
        assert set(body) == _SHAPE
        assert "Jöhn" in evt["content"] and "\\u00f6" not in evt["content"]
        assert body["v"] == 1 and body["gid"] == GID and body["rig"] == RIG
        assert body["mode"] == "x01" and body["rules"] == "ocd-rules-1"
        assert body["mp"] == {"double_out": True, "start": 501}
        assert body["outcome"] == "finished"
        assert body["played_ts"] == PLAYED and body["ended_ts"] == ENDED
        assert type(body["played_ts"]) is int and type(body["ended_ts"]) is int
        assert body["dur"] == 900 and body["cor"] == 0 and body["win"] == 0
        assert body["legs"] == [{"s": 0, "t": _NINE}]
        assert body["pl"] == [{
            "seat": 0, "pk": seat["pubkey"], "name": "Jöhn", "pass": seat["id"],
        }]
        assert body["passes"] == [seat]
        assert evt["tags"] == [
            ["v", "1"], ["run", GID], ["m", "x01"],
            ["p", seat["pubkey"]], ["e", seat["id"]],
        ]
        assert "tu" not in body and ["tu", "1"] not in evt["tags"]
        stored = store.signed_events_for_gid(GID)
        assert [e["id"] for e in stored] == [evt["id"]]
        rows = [r for r in store.games() if r["run_id"] == GID + "-p0"]
        assert rows[0]["source_event_id"] == evt["id"]
        assert rows[0]["config"]["start"] == 301
    finally:
        store.close()


def test_match501_decider_does_not_alternate_and_is_ranked(tmp_path):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        game = MultiPlayer(
            "x01", ["Ada", "Bea"], {"start": 40, "double_out": True},
            legs_to_win=2, elo=True, name="match501", ranked=True)
        throws = [
            _dart(1, "D20", "Ada", leg=1, round_idx=0),
            _dart(2, "D20", "Bea", leg=2, round_idx=1),
            _dart(3, "D20", "Bea", leg=3, round_idx=2),
        ]
        _open(store)
        evt = _sign(store, game, throws, [None, None], key)
        body = _body(evt)
        assert body["mode"] == "match501" and body["rules"] == "ocd-rules-1"
        assert body["mp"] == {"double_out": True, "legs_to_win": 2, "start": 40}
        assert "catch_up" not in body["mp"]
        assert [leg["s"] for leg in body["legs"]] == [0, 1, 1]
        assert body["legs"][2]["t"].startswith("1:")
        assert body["win"] == 1 and body["cor"] == 0
        assert ["rk", "1"] in evt["tags"] and ["tu", "1"] not in evt["tags"]
        assert evt["id"] in [e["id"] for e in store.signed_events_for_gid(GID)]
    finally:
        store.close()


def test_cricket_pins_the_live_variant_and_the_live_targets(tmp_path):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        close = ["T20", "T19", "T18", "T17", "T16", "T15", "50", "25"]
        solo = []
        for n, score in enumerate(close):
            solo.append(_dart(n + 1, score, round_idx=n // 3))
        _open(store)
        score = Cricket(players=["Ada"], variant="score", targets_mode="standard")
        evt = _sign(store, score, solo, [None], key)
        body = _body(evt)
        assert body["mode"] == "cricket" and body["rules"] == "ocd-rules-1"
        assert body["mp"] == {"targets_mode": "standard", "variant": "score"}
        assert "targets" not in body["mp"]
        assert body["legs"] == [{
            "s": 0, "t": "0:T20,T19,T18|0:T17,T16,T15|0:50,25",
        }]
        assert body["win"] == 0
        assert list(score.targets) == list(TARGETS)

        noscore = make_game("cricket_noscore", {"players": ["Ada"]})
        assert noscore.name == "cricket" and getattr(noscore, "variant", None) == "noscore"
        gid2 = "r-" + "cd" * 12
        _open(store, gid2)
        evt2 = _sign(store, noscore, solo, [None], key, gid=gid2)
        body2 = _body(evt2)
        assert body2["mode"] == "cricket" and body2["mp"]["variant"] == "noscore"
        assert body2["rules"] == "ocd-rules-1" and body2["win"] == 0

        cut = []
        plan = [
            (0, "Ada", ["T20", "T19", "T18"]),
            (1, "Bea", ["MISS", "MISS", "MISS"]),
            (2, "Ada", ["T17", "T16", "T15"]),
            (3, "Bea", ["MISS", "MISS", "MISS"]),
            (4, "Ada", ["50", "25"]),
        ]
        n = 1
        for rnd, who, scores in plan:
            for score in scores:
                cut.append(_dart(n, score, who, round_idx=rnd))
                n += 1
        throat = Cricket(players=["Ada", "Bea"], variant="cutthroat")
        gid3 = "r-" + "ef" * 12
        _open(store, gid3)
        evt3 = _sign(store, throat, cut, [None, None], key, gid=gid3)
        body3 = _body(evt3)
        assert body3["mp"]["variant"] == "cutthroat"
        assert body3["legs"] == [{
            "s": 0,
            "t": "0:T20,T19,T18|1:0,0,0|0:T17,T16,T15|1:0,0,0|0:50,25",
        }]
        assert body3["win"] == 0 and body3["rules"] == "ocd-rules-1"

        targets = [3, 7, 11, 14, 8, 2, "Bull"]
        rand = Cricket(
            players=["Ada"], variant="score", targets_mode="random", targets=targets)
        assert rand.targets == targets
        rnd_throws = []
        seq = ["T3", "T7", "T11", "T14", "T8", "T2", "50", "25"]
        for i, score in enumerate(seq):
            rnd_throws.append(_dart(i + 1, score, round_idx=i // 3))
        gid4 = "r-" + "12" * 12
        _open(store, gid4)
        evt4 = _sign(store, rand, rnd_throws, [None], key, gid=gid4)
        body4 = _body(evt4)
        assert body4["mp"]["targets"] == targets
        assert body4["mp"]["targets"] == list(rand.targets)
        assert body4["mp"]["targets_mode"] == "random"
        assert body4["rules"] == "ocd-rules-1" and body4["win"] == 0
        assert "seed" not in body4["mp"]
    finally:
        store.close()


def test_mp_comes_from_the_live_game_not_the_saved_config(tmp_path):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        game = MultiPlayer(
            "x01", ["Ada", "Bea"], {"start": 40, "double_out": True})
        assert game.catch_up is True
        throws = [
            _dart(1, "D20", "Ada", round_idx=0),
            _dart(2, "MISS", "Bea", round_idx=1),
            _dart(3, "MISS", "Bea", round_idx=1),
            _dart(4, "MISS", "Bea", round_idx=1),
        ]
        _open(store)
        evt = _sign(store, game, throws, [None, None], key)
        body = _body(evt)
        assert body["mp"] == {"catch_up": True, "double_out": True, "start": 40}
        assert body["rules"] == "ocd-rules-1" and body["win"] == 0
        assert body["legs"] == [{"s": 0, "t": "0:D20|1:0,0,0"}]
        saved = [r for r in store.games() if r["run_id"] == GID + "-p0"][0]
        assert "catch_up" not in saved["config"] and saved["config"]["start"] == 301
    finally:
        store.close()


def test_a_team_game_is_unpinned_and_drops_private_keys(tmp_path):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        game = TeamGame("x01", [["A", "C"], ["B", "D"]], {
            "start": 501, "double_out": True,
            "player_npubs": ["aa" * 32, "bb" * 32, "cc" * 32, "dd" * 32],
            "stats_off": [True, False, False, False],
        }, name="x01")
        throws = [
            _dart(1, "T20", "A", round_idx=0),
            _dart(2, "T20", "B", round_idx=1),
        ]
        _open(store)
        evt = _sign(store, game, throws, [None, None, None, None], key)
        body = _body(evt)
        assert body["rules"] == "ocd-unpinned-0" and body["win"] is None
        assert body["mode"] == "x01"
        assert body["mp"]["start"] == 501 and body["mp"]["double_out"] is True
        # nobody signed, so nobody is named: the sides are seats, as in `pl`
        assert body["mp"]["teams"] == [["Player 1", "Player 3"], ["Player 2", "Player 4"]]
        assert "player_npubs" not in body["mp"] and "stats_off" not in body["mp"]
        assert body["legs"] and _tokens(body["legs"]) == 2
    finally:
        store.close()


def test_anon_seats_sit_beside_a_consenting_one(tmp_path):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        player = identity.generate()[1]
        consent = _phone(player, key.pubkey, "Ada", consent=True)
        play = _phone(identity.generate()[1], key.pubkey, "Bea", consent=False)
        assert play["content"] == ""
        game = MultiPlayer(
            "x01", ["Ada", "Bea", "Cid"], {"start": 501, "double_out": True})
        throws = [_dart(1, "T20", "Ada", bounce=1, round_idx=0)]
        _open(store)
        evt = _sign(store, game, throws, [consent, play, None], key, outcome="abandoned")
        body = _body(evt)
        assert body["outcome"] == "abandoned" and body["win"] is None
        assert body["pl"][0] == {
            "seat": 0, "pk": consent["pubkey"], "name": "Ada", "pass": consent["id"],
        }
        assert body["pl"][1] == {"seat": 1, "anon": True}
        assert body["pl"][2] == {"seat": 2, "anon": True}
        assert body["passes"] == [consent]
        assert body["legs"] == [{"s": 0, "t": "0:0"}]
        ps = [tag for tag in evt["tags"] if tag[0] == "p"]
        es = [tag for tag in evt["tags"] if tag[0] == "e"]
        assert ps == [["p", consent["pubkey"]]] and es == [["e", consent["id"]]]
    finally:
        store.close()


def test_a_resident_seat_uses_the_pass_name_tag(tmp_path):
    out, store = _board(tmp_path)
    try:
        player = identity.generate()[1]
        identity.save(str(out), "Jöhn", player)
        key = _key(out)
        assert board_residents.ensure(
            str(out), RIG, PASS_AT, name_of=lambda _n, _s: "Jöhn") == [player.npub]
        path = out / "residents" / board_residents.resident_name(player.npub)
        rec = json.loads(path.read_text(encoding="utf-8"))
        game = X01(501, True)
        _open(store)
        evt = _sign(store, game, _nine(), [rec], key)
        body = _body(evt)
        assert body["pl"] == [{
            "seat": 0, "pk": rec["event"]["pubkey"], "name": "Jöhn",
            "pass": rec["event"]["id"],
        }]
        assert body["pl"][0]["pk"] != key.pubkey
        assert body["passes"] == [rec["event"]]
        assert body["win"] == 0 and body["rules"] == "ocd-rules-1"
    finally:
        store.close()


def test_a_dart_after_game_over_is_dropped(tmp_path):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        throws = _nine() + [_dart(20, "T20", round_idx=4)]
        _open(store)
        evt = _sign(store, X01(501, True), throws, [None], key)
        body = _body(evt)
        assert body["legs"] == [{"s": 0, "t": _NINE}]
        assert _tokens(body["legs"]) == 9
        assert body["win"] == 0 and body["cor"] == 0
    finally:
        store.close()


def test_a_corrected_manual_or_late_dart_is_marked(tmp_path):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        throws = _nine()
        throws[1]["corrected"] = 1
        throws[2]["late_add"] = 1
        throws[3]["source"] = "manual"
        _open(store)
        evt = _sign(store, X01(501, True), throws, [None], key)
        body = _body(evt)
        assert body["legs"][0]["t"].startswith("0:T20!,T20!,T20!")
        assert body["cor"] == 3 and body["win"] == 0
        assert body["rules"] == "ocd-rules-1"
    finally:
        store.close()


def test_tu_is_present_only_when_a_clock_is_not_synced(tmp_path):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        game = X01(501, True)
        throws = _nine()

        def built(**kw):
            return result_event.build_result(
                game, [{"run_id": GID}], throws, [None], rig_id=RIG, k=key.pubkey,
                played_ts=kw.get("played", PLAYED), ended_ts=kw.get("ended", ENDED),
                outcome="finished",
                clock_synced_at_start=kw.get("start", True),
                clock_synced_now=kw.get("now", True))

        clean = built()
        assert "tu" not in clean["content"] and ["tu", "1"] not in clean["tags"]
        for kw in ({"start": False}, {"now": False}, {"now": "yes"},
                   {"played": ENDED, "ended": PLAYED}):
            marked = built(**kw)
            assert marked["content"]["tu"] is True and ["tu", "1"] in marked["tags"]
        assert built(played=ENDED, ended=PLAYED)["content"]["dur"] == 0
        _open(store)
        evt = _sign(store, game, throws, [None], key, start_sync=False)
        body = _body(evt)
        assert body["tu"] is True and ["tu", "1"] in evt["tags"]
    finally:
        store.close()


def test_a_pinned_self_check_failure_downgrades_and_a_bad_token_signs_nothing(tmp_path, capsys):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        game = MultiPlayer("x01", ["Ada", "Bea"], {"start": 40, "double_out": True})
        throws = [
            _dart(1, "D20", "Ada", round_idx=0),
            _dart(2, "MISS", "Bea", round_idx=1),
            _dart(3, "MISS", "Bea", round_idx=1),
            _dart(4, "MISS", "Bea", round_idx=1),
        ]
        real = result_event.build_result

        def wrong_win(game: object, run_rows: object, throws: object, seats: object, *,
                      rig_id: str, k: str, played_ts: object, ended_ts: object,
                      outcome: object, clock_synced_at_start: object,
                      clock_synced_now: object) -> dict[str, object]:
            built = real(
                game, run_rows, throws, seats, rig_id=rig_id, k=k,
                played_ts=played_ts, ended_ts=ended_ts, outcome=outcome,
                clock_synced_at_start=clock_synced_at_start,
                clock_synced_now=clock_synced_now)
            body = _content(built)
            body["win"] = 1
            return built

        capsys.readouterr()
        _open(store)
        setattr(result_event, "build_result", wrong_win)
        try:
            evt = _sign(store, game, throws, [None, None], key)
        finally:
            setattr(result_event, "build_result", real)
        body = _body(evt)
        assert body["rules"] == "ocd-unpinned-0" and body["win"] == 1
        logged = capsys.readouterr().out
        assert "sign_downgraded" in logged and "replay_mismatch" in logged
        assert evt["id"] in [e["id"] for e in store.signed_events_for_gid(GID)]

        def bad_token(game: object, run_rows: object, throws: object, seats: object, *,
                      rig_id: str, k: str, played_ts: object, ended_ts: object,
                      outcome: object, clock_synced_at_start: object,
                      clock_synced_now: object) -> dict[str, object]:
            built = real(
                game, run_rows, throws, seats, rig_id=rig_id, k=k,
                played_ts=played_ts, ended_ts=ended_ts, outcome=outcome,
                clock_synced_at_start=clock_synced_at_start,
                clock_synced_now=clock_synced_now)
            body = _content(built)
            body["legs"] = [{"s": 0, "t": "0:Z9"}]
            body["cor"] = 0
            return built

        gid2 = "r-" + "99" * 12
        _open(store, gid2)
        setattr(result_event, "build_result", bad_token)
        try:
            refused = _sign(store, game, throws, [None, None], key, gid=gid2)
        finally:
            setattr(result_event, "build_result", real)
        assert refused is None
        assert store.signed_events_for_gid(gid2) == []
        logged = capsys.readouterr().out
        assert "sign_downgraded" in logged and "sign_refused" in logged
        assert "bad_legs" in logged
    finally:
        store.close()


def test_a_non_integral_timestamp_signs_nothing(tmp_path, capsys):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        _open(store)
        capsys.readouterr()
        evt = result_event.sign_or_amend(
            store, X01(501, True), [{"run_id": GID + "-p0"}], _nine(), [None],
            rig_id=RIG, rig_key=key, played_ts=1.5, ended_ts=ENDED, outcome="finished",
            clock_synced_at_start=True, clock_synced_now=True,
            created_at=SIGN_AT, received_ts=float(SIGN_AT))
        assert evt is None
        assert store.signed_events_for_gid(GID) == []
        assert "sign_refused" in capsys.readouterr().out
    finally:
        store.close()


def test_an_amendment_allows_a_correction_and_refuses_a_frozen_field(tmp_path, capsys):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        throws = _nine()
        _open(store)
        first = _sign(store, X01(501, True), throws, [None], key)
        root = _body(first)
        throws[1]["corrected"] = 1
        amended = _sign(store, X01(501, True), throws, [None], key, created=SIGN_AT + 10)
        assert amended is not None and amended["kind"] == 1706
        verify_amendment(amended, first, rig_id=RIG)
        changed = json.loads(amended["content"])
        assert changed["legs"][0]["t"].startswith("0:T20!")
        assert changed["cor"] == 1 and changed["win"] == root["win"]
        assert changed["mp"] == root["mp"] and changed["gid"] == root["gid"]
        assert ["corrects", first["id"]] in amended["tags"]
        events = store.signed_events_for_gid(GID)
        assert [e["kind"] for e in events] == [1701, 1706]
        assert store.root_result(key.pubkey, GID)["id"] == first["id"]
        rows = [r for r in store.games() if r["run_id"] == GID + "-p0"]
        assert rows[0]["source_event_id"] == first["id"]

        frozen = json.loads(first["content"])
        frozen["mp"] = {"double_out": True, "start": 301}
        capsys.readouterr()
        assert result_event.amend_result(first, frozen, key, SIGN_AT + 20) is None
        assert [e["kind"] for e in store.signed_events_for_gid(GID)] == [1701, 1706]
        logged = capsys.readouterr().out
        assert "sign_refused" in logged and "bad_event" in logged
    finally:
        store.close()


def test_the_same_content_signs_nothing_new_and_an_ineligible_change_is_not_a_second_root(tmp_path, capsys):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        throws = _nine()
        _open(store)
        first = _sign(store, X01(501, True), throws, [None], key)
        assert first is not None
        again = _sign(store, X01(501, True), throws, [None], key)
        assert again is None
        assert [e["kind"] for e in store.signed_events_for_gid(GID)] == [1701]
        assert [r for r in store.games() if r["run_id"] == GID + "-p0"][0]["source_event_id"] == first["id"]

        throws[1]["corrected"] = 1
        capsys.readouterr()
        late = _sign(
            store, X01(501, True), throws, [None], key, created=SIGN_AT + 86401)
        assert late is None
        assert [e["kind"] for e in store.signed_events_for_gid(GID)] == [1701]
        assert store.root_result(key.pubkey, GID)["id"] == first["id"]
        logged = capsys.readouterr().out
        assert "sign_invariant" in logged and "no_second_root" in logged
    finally:
        store.close()


def test_the_same_corrected_content_does_not_sign_a_second_amendment(tmp_path):
    """A later trigger with the current darts is not another 1706.

    Comparing with the root only, End game after a correction differs from the
    root and signs the same 1706 again. The window still starts at the root.
    """
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        throws = _nine()
        _open(store)
        first = _sign(store, X01(501, True), throws, [None], key)
        assert first is not None
        throws[1]["corrected"] = 1
        amended = _sign(store, X01(501, True), throws, [None], key, created=SIGN_AT + 10)
        assert amended is not None and amended["kind"] == 1706
        assert ["corrects", first["id"]] in amended["tags"]
        again = _sign(store, X01(501, True), throws, [None], key, created=SIGN_AT + 20)
        assert again is None
        assert [e["kind"] for e in store.signed_events_for_gid(GID)] == [1701, 1706]
        assert store.root_result(key.pubkey, GID)["id"] == first["id"]
        rows = [r for r in store.games() if r["run_id"] == GID + "-p0"]
        assert rows[0]["source_event_id"] == first["id"]
        throws[2]["corrected"] = 1
        third = _sign(store, X01(501, True), throws, [None], key, created=SIGN_AT + 30)
        assert third is not None and third["kind"] == 1706
        assert ["corrects", first["id"]] in third["tags"]
        assert [e["kind"] for e in store.signed_events_for_gid(GID)] == [1701, 1706, 1706]
    finally:
        store.close()


def test_a_tu_result_can_be_amended_on_the_board_clock_past_24h(tmp_path):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        throws = _nine()
        _open(store)
        first = _sign(store, X01(501, True), throws, [None], key, start_sync=False)
        body = _body(first)
        assert body["tu"] is True
        throws[1]["corrected"] = 1
        later = SIGN_AT + 86400 * 400
        amended = _sign(
            store, X01(501, True), throws, [None], key, start_sync=False, created=later)
        assert amended is not None and amended["kind"] == 1706
        verify_amendment(amended, first, rig_id=RIG)
        assert store.root_result(key.pubkey, GID)["id"] == first["id"]
        assert [e["kind"] for e in store.signed_events_for_gid(GID)] == [1701, 1706]
    finally:
        store.close()


def test_a_different_key_is_installed_whether_or_not_it_has_signed(tmp_path, capsys):
    out, store = _board(tmp_path)
    here = _key(out)
    kept = (out / ".rig-key").read_bytes()
    side = tmp_path / "side"
    side.mkdir()
    other = _key(side)
    assert other.pubkey != here.pubkey
    incoming = (side / ".rig-key").read_bytes()
    dest = tmp_path / "backups"
    dest.mkdir()
    name = "trainer-backup-20261214-000001-keys.tar"
    manifest = json.dumps({
        "created_ts": "2026-12-14T00:00:00Z", "games": 1, "throws": 0, "version": 1,
        "rig_id": RIG, "keys": "plain", "key_files": 1,
    }).encode()
    _tar(dest / name, [
        ("stats.db", _db(tmp_path)),
        ("manifest.json", manifest),
        ("keys/rig.nsec", incoming),
    ])
    capsys.readouterr()
    try:
        got = backup.import_archive(
            str(out), str(dest), name, store, rig_id=RIG, rig_id_auto=False)
    finally:
        store.close()
    logged = capsys.readouterr().out
    assert got["keys"]["rig_key"] == "installed"
    assert (out / ".rig-key").read_bytes() == incoming
    aside = list(out.glob("replaced-*"))
    assert len(aside) == 1
    old = aside[0] / ".rig-key"
    assert old.read_bytes() == kept and _mode(old) == 0o600
    assert kept.decode() not in logged and incoming.decode() not in logged

    out2, store2 = _board(tmp_path, "signed")
    signed = _key(out2)
    evt = signed.sign(1703, [["e", "ab" * 32], ["venue", RIG]], "", 1_700_000_000)
    assert store2.add_signed_event(evt, received_ts=1.0) is True
    held = (out2 / ".rig-key").read_bytes()
    side2 = tmp_path / "side2"
    side2.mkdir()
    assert _key(side2).pubkey != signed.pubkey
    other_bytes = (side2 / ".rig-key").read_bytes()
    dest2 = tmp_path / "backups2"
    dest2.mkdir()
    _tar(dest2 / name, [
        ("stats.db", _db(tmp_path, "src-db-2")),
        ("manifest.json", manifest),
        ("keys/rig.nsec", other_bytes),
    ])
    capsys.readouterr()
    try:
        got2 = backup.import_archive(
            str(out2), str(dest2), name, store2, rig_id=RIG, rig_id_auto=False)
    finally:
        store2.close()
    logged2 = capsys.readouterr().out
    assert got2["keys"]["rig_key"] == "installed"
    assert (out2 / ".rig-key").read_bytes() == other_bytes
    aside2 = list(out2.glob("replaced-*"))
    assert len(aside2) == 1 and (aside2[0] / ".rig-key").read_bytes() == held
    assert "kept" not in logged2
    assert held.decode() not in logged2 and other_bytes.decode() not in logged2


def test_residents_are_in_the_daily_backup_and_a_bad_record_is_left_out(tmp_path, capsys):
    out, store = _board(tmp_path)
    try:
        player = identity.generate()[1]
        identity.save(str(out), "Ada", player)
        key = _key(out)
        assert board_residents.ensure(
            str(out), RIG, PASS_AT, name_of=lambda _n, _s: "Ada") == [player.npub]
        good_name = board_residents.resident_name(player.npub)
        good = (out / "residents" / good_name).read_bytes()
        bad_npub = "npub1" + "q" * 58
        bad_fn = hashlib.sha256(bad_npub.encode("utf-8")).hexdigest() + ".json"
        (out / "residents" / bad_fn).write_text(json.dumps({
            "npub": bad_npub, "name": "Bad", "event": {"kind": 31210},
            "nsec": "nsec1" + "q" * 58,
        }), encoding="utf-8")
        dest = tmp_path / "daily"
        dest.mkdir()
        capsys.readouterr()
        info = backup.export_archive(str(out), str(dest))
        assert info["residents_left_out"] == 1
        logged = capsys.readouterr().out
        assert "nsec1" + "q" * 58 not in logged
        with tarfile.open(dest / info["name"], "r:") as tar:
            names = tar.getnames()
            assert "residents/" + good_name in names
            assert "residents/" + bad_fn not in names
            packed_file = tar.extractfile("residents/" + good_name)
            assert packed_file is not None
            packed = packed_file.read()
        assert packed == good and b"nsec" not in packed

        (out / "residents" / good_name).unlink()
        brought = backup.import_archive(
            str(out), str(dest), info["name"], store, rig_id=RIG)
        assert "residents" in brought["replaced"]
        assert (out / "residents" / good_name).read_bytes() == good
        gp.check_board_resident(
            json.loads(good)["event"], rig_pk=key.pubkey, rig_id=RIG)

        other = tmp_path / "other"
        other.mkdir()
        stranger = identity.generate()[1]
        identity.save(str(other), "Bea", stranger)
        assert rig_key.load_or_create(str(other)) is not None
        assert board_residents.ensure(
            str(other), "seat-n2", PASS_AT, name_of=lambda _n, _s: "Bea") == [stranger.npub]
        foreign_name = board_residents.resident_name(stranger.npub)
        foreign = (other / "residents" / foreign_name).read_bytes()
        local = (out / "residents" / good_name).read_bytes()
        bad_tar = dest / "trainer-backup-20261214-000009.tar"
        _tar(bad_tar, [
            ("stats.db", _db(tmp_path)),
            ("manifest.json", json.dumps({
                "created_ts": "2026-12-14T00:00:00Z", "games": 1, "throws": 0, "version": 1,
            }).encode()),
            ("residents/" + foreign_name, foreign),
        ])
        refused = backup.import_archive(
            str(out), str(dest), bad_tar.name, store, rig_id=RIG)
        assert refused["left_out"]["residents"] == 1
        assert "residents" not in refused["replaced"]
        assert (out / "residents" / good_name).read_bytes() == local
        assert not (out / "residents" / foreign_name).exists()
    finally:
        store.close()


def _gid(tag):
    return "r-" + tag * 12


def _arm(store, game, throws, seats, key, gid, *, outcome="abandoned", played=PLAYED,
         ended=ENDED, created=SIGN_AT, received=None, start_sync=True, now_sync=True,
         rows=None):
    return result_event.sign_or_amend(
        store, game, rows if rows is not None else [{"run_id": gid + "-p0"}],
        throws, seats, rig_id=RIG, rig_key=key,
        played_ts=played, ended_ts=ended, outcome=outcome,
        clock_synced_at_start=start_sync, clock_synced_now=now_sync,
        created_at=created, received_ts=float(created) if received is None else received)


def _logged(capsys):
    return capsys.readouterr().out


def test_mixed_starts_pin_as_a_list_and_a_bad_start_is_left_out(tmp_path, capsys):
    """One int per seat stays pinned. A non-int start is unpinned and not signed."""
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        mixed = MultiPlayer(
            "x01", ["Ada", "Bea"], {"start": [301, 501], "double_out": True})
        gid = _gid("a1")
        _open(store, gid)
        capsys.readouterr()
        evt = _arm(store, mixed, [_dart(1, "T20", "Ada")], [None, None], key, gid)
        body = _body(evt)
        assert body["rules"] == "ocd-rules-1"
        assert body["mp"]["start"] == [301, 501]
        assert body["mp"]["double_out"] is True

        leaked = MultiPlayer(
            "x01", ["Ada", "Bea"], {"start": 501, "double_out": True})
        leaked.games[1].start = "501"
        gid2 = _gid("a2")
        _open(store, gid2)
        evt2 = _arm(store, leaked, [_dart(1, "T20", "Ada")], [None, None], key, gid2)
        body2 = _body(evt2)
        assert body2["rules"] == "ocd-unpinned-0"
        assert "start" not in body2["mp"] and "double_out" not in body2["mp"]

        solo = X01(501, True)
        setattr(solo, "start", "40")
        gid3 = _gid("a3")
        _open(store, gid3)
        evt3 = _arm(store, solo, [_dart(1, "T20")], [None], key, gid3)
        body3 = _body(evt3)
        assert body3["rules"] == "ocd-unpinned-0" and "start" not in body3["mp"]

        blank = X01(501, True)
        setattr(blank, "start", None)
        setattr(blank, "double_out", None)
        gid4 = _gid("a4")
        _open(store, gid4)
        evt4 = _arm(store, blank, [_dart(1, "T20")], [None], key, gid4)
        body4 = _body(evt4)
        assert body4["rules"] == "ocd-unpinned-0"
        assert "start" not in body4["mp"] and "double_out" not in body4["mp"]
        assert '"code": "error"' not in _logged(capsys)
    finally:
        store.close()


def test_cricket_hidden_pins_targets_and_a_bad_pin_is_unpinned(tmp_path):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        targets = [3, 7, 11, 14, 8, 2, "Bull"]
        hidden = Cricket(
            players=["Ada"], variant="score", targets_mode="hidden", targets=targets)
        seq = ["T3", "T7", "T11", "T14", "T8", "T2", "50", "25"]
        throws = [_dart(i + 1, score, round_idx=i // 3) for i, score in enumerate(seq)]
        gid = _gid("b1")
        _open(store, gid)
        evt = _arm(
            store, hidden, throws, [None], key, gid, outcome="finished")
        body = _body(evt)
        assert body["rules"] == "ocd-rules-1" and body["win"] == 0
        assert body["mp"]["targets_mode"] == "hidden"
        assert body["mp"]["targets"] == targets
        assert "variant" in body["mp"]

        typed = Cricket(
            players=["Ada"], variant="score", targets_mode="random", targets=targets)
        setattr(typed, "variant", 1)
        gid2 = _gid("b2")
        _open(store, gid2)
        evt2 = _arm(store, typed, [_dart(1, "T20")], [None], key, gid2)
        body2 = _body(evt2)
        assert body2["rules"] == "ocd-unpinned-0" and "variant" not in body2["mp"]

        unlisted = Cricket(players=["Ada"], variant="score", targets_mode="hidden")
        setattr(unlisted, "targets", None)
        gid3 = _gid("b3")
        _open(store, gid3)
        evt3 = _arm(store, unlisted, [_dart(1, "T20")], [None], key, gid3)
        body3 = _body(evt3)
        assert body3["rules"] == "ocd-unpinned-0" and "targets" not in body3["mp"]

        nested = Cricket(
            players=["Ada"], variant="score", targets_mode="random", targets=targets)
        nested.targets = [3, 7, 11, 14, 8, None, "Bull"]
        gid4 = _gid("b4")
        _open(store, gid4)
        evt4 = _arm(store, nested, [_dart(1, "T20")], [None], key, gid4)
        body4 = _body(evt4)
        assert body4["rules"] == "ocd-unpinned-0" and "targets" not in body4["mp"]

        wrong = Cricket(players=["Ada"], variant="score", targets_mode="standard")
        wrong.targets = [1, 2, 3, 4, 5, 6, "Bull"]
        gid5 = _gid("b5")
        _open(store, gid5)
        evt5 = _arm(store, wrong, [_dart(1, "T20")], [None], key, gid5)
        body5 = _body(evt5)
        assert body5["rules"] == "ocd-unpinned-0"
        assert body5["mp"]["targets"] == [1, 2, 3, 4, 5, 6, "Bull"]
        assert body5["mp"]["targets_mode"] == "standard"
    finally:
        store.close()


def test_an_unknown_token_is_refused_and_a_refused_result_is_not_stored(tmp_path, capsys):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        gid = _gid("c1")
        _open(store, gid)
        capsys.readouterr()
        evt = _arm(
            store, X01(501, True), [_dart(1, "Z9")], [None], key, gid, outcome="finished")
        assert evt is None
        assert store.signed_events_for_gid(gid) == []
        logged = _logged(capsys)
        assert "sign_refused" in logged and "bad_legs" in logged
        assert '"code": "error"' not in logged
    finally:
        store.close()


def test_an_abandoned_game_with_no_darts_signs_cor_zero(tmp_path, capsys):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        gid = _gid("c2")
        _open(store, gid)
        capsys.readouterr()
        evt = _arm(store, X01(501, True), [], [None], key, gid)
        body = _body(evt)
        assert body["legs"] == [] and body["cor"] == 0
        assert body["outcome"] == "abandoned" and body["rules"] == "ocd-rules-1"
        assert '"code": "error"' not in _logged(capsys)
    finally:
        store.close()


def test_thrower_index_name_and_a_missing_context(tmp_path, capsys):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        game = MultiPlayer(
            "x01", ["Ada", "Bea"], {"start": 501, "double_out": True})
        gid = _gid("d1")
        _open(store, gid)
        capsys.readouterr()
        by_index = _arm(
            store, game, [_dart(1, "T20", thrower=1)], [None, None], key, gid)
        assert _body(by_index)["legs"][0]["t"].startswith("1:")

        gid2 = _gid("d2")
        _open(store, gid2)
        by_name = _arm(
            store, game, [_dart(1, "T20", "Bea")], [None, None], key, gid2)
        assert _body(by_name)["legs"][0]["t"].startswith("1:")

        gid3 = _gid("d3")
        _open(store, gid3)
        far = _arm(
            store, game, [_dart(1, "T20", thrower=5)], [None, None], key, gid3)
        assert _body(far)["legs"][0]["t"].startswith("0:")

        gid4 = _gid("d4")
        _open(store, gid4)
        flag = _arm(
            store, game, [_dart(1, "T20", thrower=True)], [None, None], key, gid4)
        assert _body(flag)["legs"][0]["t"].startswith("0:")

        gid5 = _gid("d5")
        _open(store, gid5)
        bare = {
            "id": 1, "score": "T20", "ring": None, "bounce": 0, "voided": 0, "round_idx": 0,
        }
        missing = _arm(store, X01(501, True), [bare], [None], key, gid5)
        assert _body(missing)["legs"] == [{"s": 0, "t": "0:T20"}]
        assert '"code": "error"' not in _logged(capsys)
    finally:
        store.close()


def test_consent_for_another_key_and_a_malformed_pass_are_anon(tmp_path):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        other = "ab" * 32
        assert other != key.pubkey
        foreign = _phone(identity.generate()[1], other, "Ada", consent=True)
        broken = {
            "kind": gp.KIND_PASS, "id": "nope", "pubkey": "zz",
            "created_at": PASS_AT, "content": "ocd-consent:v1:" + key.pubkey,
            "tags": "nope", "sig": "nope",
        }
        game = MultiPlayer(
            "x01", ["Ada", "Bea"], {"start": 501, "double_out": True})
        gid = _gid("e1")
        _open(store, gid)
        evt = _arm(
            store, game, [_dart(1, "T20", "Ada")], [foreign, broken], key, gid)
        body = _body(evt)
        assert body["pl"] == [
            {"seat": 0, "anon": True}, {"seat": 1, "anon": True},
        ]
        assert body["passes"] == []
    finally:
        store.close()


def test_a_party_501_of_three_pairs_lists_its_pairs_and_every_thrower(tmp_path):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        game = make_game("party501", {"teams": [["A", "D"], ["B", "E"], ["C", "F"]],
                                      "start": 301, "places": True})
        throws = [_dart(i + 1, "T20", who, round_idx=i) for i, who in enumerate("ABCD")]
        _open(store)
        body = _body(_sign(store, game, throws, [None] * 6, key))
        assert body["rules"] == "ocd-unpinned-0" and body["mode"] == "party501"
        assert body["mp"] == {"start": 301, "double_out": True, "double_in": False,
                              "catch_up": False, "places": True,
                              "teams": [["Player 1", "Player 4"], ["Player 2", "Player 5"],
                                        ["Player 3", "Player 6"]]}
        assert [p["seat"] for p in body["pl"]] == list(range(6)) and _tokens(body["legs"]) == 4
    finally:
        store.close()


def test_a_non_list_of_names_does_not_make_a_solo_game_a_team(tmp_path):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        game = X01(501, True)
        setattr(game, "teams", ["Ada"])
        gid = _gid("e2")
        _open(store, gid)
        evt = _arm(store, game, [_dart(1, "T20")], [None], key, gid)
        body = _body(evt)
        assert body["rules"] == "ocd-rules-1" and "teams" not in body["mp"]
    finally:
        store.close()


def test_no_run_row_is_bad_event_and_not_an_error(tmp_path, capsys):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        capsys.readouterr()
        evt = _arm(
            store, X01(501, True), [_dart(1, "T20")], [None], key, _gid("e3"), rows=[])
        assert evt is None
        logged = _logged(capsys)
        assert "bad_event" in logged and '"code": "error"' not in logged

        capsys.readouterr()
        evt2 = _arm(
            store, X01(501, True), [_dart(1, "T20")], [None], key, _gid("e4"),
            rows=[{"run_id": 5}])
        assert evt2 is None
        logged2 = _logged(capsys)
        assert "bad_event" in logged2 and '"code": "error"' not in logged2
    finally:
        store.close()


def test_a_bool_or_nan_time_signs_nothing(tmp_path, capsys):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        gid = _gid("f1")
        _open(store, gid)
        capsys.readouterr()
        evt = _arm(
            store, X01(501, True), [_dart(1, "T20")], [None], key, gid, played=True)
        assert evt is None and store.signed_events_for_gid(gid) == []
        assert "sign_refused" in _logged(capsys)

        gid2 = _gid("f2")
        _open(store, gid2)
        capsys.readouterr()
        evt2 = _arm(
            store, X01(501, True), [_dart(1, "T20")], [None], key, gid2,
            played=float("nan"))
        assert evt2 is None and store.signed_events_for_gid(gid2) == []
        assert "sign_refused" in _logged(capsys)
    finally:
        store.close()


def test_an_integer_receipt_still_signs(tmp_path, capsys):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        gid = _gid("f3")
        _open(store, gid)
        capsys.readouterr()
        evt = _arm(
            store, X01(501, True), _nine(), [None], key, gid,
            outcome="finished", received=SIGN_AT)
        body = _body(evt)
        assert body["rules"] == "ocd-rules-1" and body["outcome"] == "finished"
        assert '"code": "error"' not in _logged(capsys)
    finally:
        store.close()


def test_a_bool_original_created_at_is_an_error(tmp_path, capsys):
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        gid = _gid("f4")
        _open(store, gid)
        first = _arm(
            store, X01(501, True), _nine(), [None], key, gid, outcome="finished")
        assert first is not None
        orig = dict(first)
        orig["created_at"] = True
        changed = json.loads(first["content"])
        changed["dur"] = int(changed["dur"]) + 1
        capsys.readouterr()
        assert result_event.amend_result(orig, changed, key, SIGN_AT + 10) is None
        logged = _logged(capsys)
        assert '"code": "error"' in logged and "bad_event" not in logged
    finally:
        store.close()


def test_every_frozen_field_and_tu_is_refused(tmp_path, capsys):
    """Same answer as verify_amendment → _frozen_result: sign_refused code bad_event."""
    out, store = _board(tmp_path)
    try:
        key = _key(out)
        gid = _gid("f5")
        _open(store, gid)
        first = _arm(
            store, X01(501, True), _nine(), [None], key, gid, outcome="finished")
        assert first is not None
        raw = first["content"]
        changes = {
            "v": 2,
            "gid": _gid("f6"),
            "rig": "seat-n2",
            "mode": "cricket",
            "rules": "ocd-unpinned-0",
            "mp": {"double_out": True, "start": 301},
            "played_ts": PLAYED + 1,
            "pl": [{"seat": 0, "anon": True}, {"seat": 1, "anon": True}],
            "passes": [{"kind": 31210}],
        }
        for field, value in changes.items():
            body = json.loads(raw)
            body[field] = value
            capsys.readouterr()
            assert result_event.amend_result(first, body, key, SIGN_AT + 10) is None
            logged = _logged(capsys)
            assert "sign_refused" in logged and "bad_event" in logged, field

        added = json.loads(raw)
        added["tu"] = True
        capsys.readouterr()
        assert result_event.amend_result(first, added, key, SIGN_AT + 10) is None
        assert "bad_event" in _logged(capsys)

        gid2 = _gid("f7")
        _open(store, gid2)
        tu = _arm(
            store, X01(501, True), _nine(), [None], key, gid2,
            outcome="finished", start_sync=False)
        assert tu is not None and json.loads(tu["content"])["tu"] is True
        tu_raw = tu["content"]
        removed = json.loads(tu_raw)
        del removed["tu"]
        flipped = json.loads(tu_raw)
        flipped["tu"] = False
        for body in (removed, flipped):
            capsys.readouterr()
            assert result_event.amend_result(tu, body, key, SIGN_AT + 10) is None
            assert "bad_event" in _logged(capsys)
    finally:
        store.close()


def test_same_content_rejects_a_non_string_and_a_non_object():
    assert result_event._same_content({"content": {"v": 1}}, {"v": 1}) is False
    assert result_event._same_content({"content": "1.5"}, {"v": 1}) is False
    assert result_event._same_content({"content": "[]"}, {"v": 1}) is False
    assert result_event._same_content({"content": "null"}, {"v": 1}) is False
