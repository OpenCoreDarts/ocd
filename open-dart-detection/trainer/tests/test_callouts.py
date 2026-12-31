"""A player's own callout: recorded on the tablet, kept on the board, said by the caller in party games."""
import base64
import io
import json
import socket
import ssl
import struct
import urllib.error
import urllib.parse
import urllib.request
import wave
from pathlib import Path
from typing import Any

import pytest

from trainer.caller import callouts as co
from trainer.games.multiplayer import MultiPlayer
from trainer.games.registry import make_game
from trainer.tests.test_caller import _caller, _preview, _scores, _start, _throw

FIVE = ["ann", "bob", "cat", "dan", "eve"]


def _wav(seconds=1.0, rate=24000, channels=1, width=2, level=6000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        n = int(seconds * rate) * channels
        one = struct.pack("<h", level) if width == 2 else b"\x80"
        w.writeframes(one * n)
    return out.getvalue()


# ── the store ───────────────────────────────────────────────────────────────────────────────

def test_a_recording_is_kept_under_the_player_however_the_name_is_written(tmp_path):
    store = co.Callouts(tmp_path)
    clip = store.save("Ann", _wav())
    assert store.stem("ann") == store.stem(" ANN ") == "callouts/" + clip
    assert store.stem("bob") is None and store.stem(None) is None
    assert store.listed() == [{"name": "Ann", "clip": clip}]
    # a restart reads it back
    assert co.Callouts(tmp_path).stem("ann") == "callouts/" + clip


def test_a_new_recording_replaces_the_old_one_and_its_file(tmp_path):
    store = co.Callouts(tmp_path)
    first = store.save("Ann", _wav(level=5000))
    second = store.save("ann", _wav(level=7000))
    assert first != second
    assert store.path(first) is None and store.path(second) is not None
    assert len(list((tmp_path / "callouts").glob("*.wav"))) == 1


def test_remove_deletes_the_sound_itself(tmp_path):
    store = co.Callouts(tmp_path)
    clip = store.save("Ann", _wav())
    assert store.remove("ann") is True and store.remove("ann") is False
    assert store.stem("Ann") is None and store.path(clip) is None
    assert list((tmp_path / "callouts").glob("*.wav")) == []


def test_two_players_with_the_same_sound_each_keep_it(tmp_path):
    store = co.Callouts(tmp_path)
    clip = store.save("Ann", _wav())
    assert store.save("Bob", _wav()) == clip
    store.remove("Ann")
    assert store.path(clip) is not None and store.stem("bob") == "callouts/" + clip


def test_a_renamed_player_keeps_the_recording(tmp_path):
    store = co.Callouts(tmp_path)
    clip = store.save("Ann", _wav())
    store.rename("ann", "Annika")
    assert store.stem("ann") is None and store.stem("annika") == "callouts/" + clip
    assert store.listed() == [{"name": "Annika", "clip": clip}]


@pytest.mark.parametrize("raw", [
    b"", b"not a sound", _wav(seconds=0.05), _wav(seconds=4), _wav(channels=2), _wav(width=1), _wav(rate=96000),
], ids=["empty", "junk", "too short", "too long", "stereo", "8 bit", "96 kHz"])
def test_anything_but_a_short_plain_recording_is_refused(tmp_path, raw):
    store = co.Callouts(tmp_path)
    with pytest.raises(ValueError):
        store.save("Ann", raw)
    assert store.listed() == []


def test_a_clip_name_never_leads_out_of_the_folder(tmp_path):
    store = co.Callouts(tmp_path)
    (tmp_path / "secret.wav").write_bytes(b"x")
    for bad in ("../secret", "..", "", "a/b", "index", "A" * 16, "0" * 15):
        assert store.path(bad) is None


def test_a_damaged_list_is_an_empty_list(tmp_path):
    folder = tmp_path / "callouts"
    folder.mkdir()
    for raw in ("{", "[]", '{"ann": 3}', '{"ann": {"name": "Ann", "clip": "../x"}}'):
        (folder / "index.json").write_text(raw)
        assert co.Callouts(tmp_path).listed() == []


# ── the caller ──────────────────────────────────────────────────────────────────────────────

def _party(tmp_path, own, mode="party501", players=FIVE, **scores):
    game: Any = (MultiPlayer("golf", players, {}) if mode == "golf"      # seated as the board seats it
                 else make_game(mode, {"players": players}))
    for name, score in scores.items():
        game.games[players.index(name)].score = score
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    caller.callout = lambda name: ("callouts/" + own[name]) if name in own else None
    _start(caller, mode, opener=players[0])
    return game, caller, calls


def test_in_a_party_game_a_players_turn_starts_with_their_own_callout(tmp_path):
    game, caller, calls = _party(tmp_path, {"bob": "b" * 16})
    game.new_visit()
    caller.open_visit(game.current_player, False)
    assert calls[-1]["clips"] == ["callouts/" + "b" * 16]
    assert (calls[-1]["reason"], calls[-1]["player"]) == ("turn", "bob")
    # the turn that follows the pull is the same turn: once
    n = len(calls)
    caller.on_turn("bob", False)
    assert len(calls) == n


def test_a_callout_stands_in_for_the_name_before_a_finish(tmp_path):
    game, caller, calls = _party(tmp_path, {"cat": "c" * 16}, cat=32)
    game.new_visit()
    game.new_visit()
    caller.open_visit(game.current_player, False)
    assert calls[-1]["clips"][0] == "callouts/" + "c" * 16
    assert "cat" not in calls[-1]["clips"] and calls[-1]["clips"][-1] == "c_32"


def test_the_opener_and_the_winner_hear_theirs(tmp_path):
    game, caller, calls = _party(tmp_path, {"ann": "a" * 16}, ann=40)
    caller.on_game_start("party501", {}, "ann")
    assert calls[-1]["clips"][-1] == "callouts/" + "a" * 16 and "ann" not in calls[-1]["clips"]
    pv = _preview(game, ["D20"], player="ann")
    caller.on_visit(pv, _scores(pv))
    assert calls[-1]["reason"] == "checkout"
    assert calls[-1]["clips"][-1] == "callouts/" + "a" * 16 and len(calls[-1]["clips"]) == 2


@pytest.mark.parametrize("mode", ["gotcha", "killer", "tictactoe", "golf", "pin_sniper", "beat_score", "scram"])
def test_every_party_game_plays_callouts_and_stays_quiet_without_one(tmp_path, mode):
    players = FIVE[:3] if mode == "killer" else FIVE[:2]
    _game, caller, calls = _party(tmp_path, {"bob": "b" * 16}, mode=mode, players=players)
    caller.open_visit("bob", False)
    assert [c["clips"] for c in calls] == [["callouts/" + "b" * 16]]
    caller.open_visit("ann", False)
    assert len(calls) == 1


def test_the_winner_is_the_games_winner_and_not_whoever_threw_last(tmp_path):
    _game, caller, calls = _party(tmp_path, {"ann": "a" * 16, "bob": "b" * 16}, mode="gotcha", players=["ann", "bob"])
    caller.on_visit({"preview_over": True, "player": "bob",
                     "preview_state": {"game": "gotcha", "winner": "ann"}}, [])
    assert "callouts/" + "a" * 16 in calls[-1]["clips"]
    assert "callouts/" + "b" * 16 not in calls[-1]["clips"]


def _last_round(tmp_path, left, mode="party501", **cfg):
    """Ann has finished with her first dart, bob is the last to throw; both have a recording."""
    game: Any = make_game(mode, {"players": ["ann", "bob"], "catch_up": True, **cfg})
    game.games[0].score, game.games[1].score = 40, left
    game.apply_throw(_throw("D20"))
    game.new_visit()
    own = {"ann": "a" * 16, "bob": "b" * 16}
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    caller.callout = lambda name: "callouts/" + own[name]
    _start(caller, mode, opener="ann")
    return game, caller, calls


ANN, BOB = "callouts/" + "a" * 16, "callouts/" + "b" * 16


@pytest.mark.parametrize("darts, clips", [
    (["S1", "S1", "S1"], ["3", ANN]),          # the last dart cannot finish: the score, then who won
    (["S20", "T20"], ["busted", ANN]),
    (["S20", "S1"], [ANN]),                    # over before the third dart: no total to say
    (["D20"], ["gameshot", ANN, BOB]),         # one dart each: both won
])
def test_the_last_player_hears_who_won(tmp_path, darts, clips):
    game, caller, calls = _last_round(tmp_path, 40)
    if darts == ["S20", "S1"]:
        game.games[1].score = 80               # 59 left with one dart
    pv = _preview(game, darts, player="bob")
    assert pv["preview_over"] is True
    caller.on_visit(pv, _scores(pv))
    assert [c.split("+")[0] for c in calls[-1]["clips"]] == clips


def test_the_winner_is_heard_when_a_pull_or_a_skip_ends_the_game(tmp_path):
    game, caller, calls = _last_round(tmp_path, 40)
    game.skip_turn()
    caller.win_without_a_dart()
    assert (calls[-1]["clips"], calls[-1]["reason"], calls[-1]["replaces"]) == ([ANN], "game_over", None)
    caller.callout = lambda name: None
    n = len(calls)
    caller.win_without_a_dart()
    assert len(calls) == n


def _places(tmp_path, catch_up):
    """Ann, bob and cat play for places; ann is on 40, everybody has a recording."""
    game: Any = make_game("party501", {"players": FIVE[:3], "places": True, "catch_up": catch_up})
    game.games[0].score = game.games[0].visit_start = 40
    own = dict(zip(FIVE[:3], (ANN, BOB, "callouts/" + "c" * 16)))
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    caller.callout = own.get
    _start(caller, "party501", opener="ann")
    return game, caller, calls


def _throws(game, caller, player, darts):
    pv = _preview(game, darts, player=player)
    caller.on_visit(pv, _scores(pv))
    for d in darts:
        game.apply_throw(_throw(d))


def test_the_win_is_heard_at_once_and_only_once_when_the_others_play_for_places(tmp_path):
    game, caller, calls = _places(tmp_path, catch_up=False)
    _throws(game, caller, "ann", ["D20"])
    assert [c.split("+")[0] for c in calls[-1]["clips"]] == ["gameshot", ANN]
    game.new_visit()
    caller.open_visit("bob", False)
    game.games[1].score = game.games[1].visit_start = 32
    _throws(game, caller, "bob", ["D16"])
    assert game.is_over is True
    assert [c.split("+")[0] for c in calls[-1]["clips"]] == ["gameshot"]


def test_a_win_that_a_pull_decides_is_heard_before_the_next_player_is_called(tmp_path):
    game, caller, calls = _places(tmp_path, catch_up=True)
    game.games[2].score = game.games[2].visit_start = 40
    _throws(game, caller, "ann", ["D20"])
    assert ANN not in calls[-1]["clips"]                # cat can still win
    game.new_visit()
    caller.open_visit("bob", False)
    game.new_visit()
    caller.open_visit("cat", False)
    _throws(game, caller, "cat", ["S1"])
    n = len(calls)
    game.new_visit()
    caller.win_without_a_dart()
    caller.win_without_a_dart()                         # said once
    assert [c["clips"] for c in calls[n:]] == [[ANN]]


def test_a_game_nobody_won_plays_no_callout(tmp_path):
    _game, caller, calls = _party(tmp_path, {"ann": "a" * 16, "bob": "b" * 16}, mode="scram", players=["ann", "bob"])
    caller.on_visit({"preview_over": True, "player": "bob",
                     "preview_state": {"game": "scram", "winner": None}}, [])
    assert calls and not any(c.startswith("callouts/") for c in calls[-1]["clips"])


def test_a_winning_team_hears_both(tmp_path):
    game, caller, calls = _party(tmp_path, {"ann": "a" * 16, "cat": "c" * 16}, mode="scram", players=["ann", "bob"])
    game.teams = [["ann", "cat"], ["bob", "dan"]]
    caller.on_visit({"preview_over": True, "player": "ann",
                     "preview_state": {"game": "scram", "winner": "ann + cat", "winner_team": 0}}, [])
    said = [c for c in calls[-1]["clips"] if c.startswith("callouts/")]
    assert said == ["callouts/" + "a" * 16, "callouts/" + "c" * 16]


def test_the_second_player_of_a_pair_hears_what_the_pair_requires(tmp_path, monkeypatch):
    """Four players share two scores. The third and the fourth got no call at all."""
    from trainer.caller import phrases
    from trainer.games.teams import TeamGame
    monkeypatch.setattr(phrases, "STEMS", phrases.STEMS | {"ann", "bob", "cat", "dan"})
    game = TeamGame.init_from("x01", {"teams": [["ann", "cat"], ["bob", "dan"]], "start": 170})
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    game.games[0].score, game.games[1].score = 40, 32
    caller.on_game_start("x01", {}, "ann")
    for name, left in (("cat", "40"), ("dan", "32")):
        caller.open_visit(name, False)
        assert calls[-1]["clips"][0] == name and calls[-1]["clips"][-1] == "c_" + left, calls[-1]


def test_outside_party_games_the_name_is_said_as_before(tmp_path, monkeypatch):
    from trainer.caller import phrases
    from trainer.games.x01 import X01
    monkeypatch.setattr(phrases, "STEMS", phrases.STEMS | {"owen"})
    game = X01(start=501)
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    caller.callout = lambda name: "callouts/" + "a" * 16
    caller.on_game_start("x01", {}, "owen")
    assert calls[-1]["clips"][-1] == "owen"


def test_a_caller_that_is_off_plays_no_callout(tmp_path):
    game, caller, calls = _party(tmp_path, {"bob": "b" * 16})
    caller.settings.update({"mode": "off"})
    game.new_visit()
    caller.open_visit("bob", False)
    assert calls == []


# ── the routes ──────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def cl(mk_client):
    client = mk_client()
    for name in ("Ann", "Bob"):
        client.post("/roster", json={"player": name})
    return client


def _save(cl, player, raw, **kw):
    return cl.post("/caller/callouts", json={"player": player, "wav": base64.b64encode(raw).decode()}, **kw)


def test_save_listen_and_delete(cl):
    r = _save(cl, "ann", _wav())
    assert r.status_code == 200
    rows = cl.get("/caller/callouts").json()["callouts"]
    assert [x["name"] for x in rows] == ["Ann"]
    got = cl.get("/caller/callouts/" + rows[0]["clip"])
    assert got.status_code == 200 and got.headers["content-type"] == "audio/wav"
    assert got.content[:4] == b"RIFF"
    assert cl.post("/caller/callouts/remove", json={"player": "Ann"}).json()["callouts"] == []
    assert cl.get("/caller/callouts/" + rows[0]["clip"]).status_code == 404


def test_a_bad_recording_and_an_unknown_player_are_refused(cl):
    assert _save(cl, "ann", b"junk").status_code == 422
    assert _save(cl, "nobody here", _wav()).status_code == 404
    assert cl.post("/caller/callouts", json={"player": "ann", "wav": "%%%"}).status_code == 422
    assert cl.get("/caller/callouts").json()["callouts"] == []


def test_only_the_boards_own_page_may_record_or_listen(cl):
    hosted = {"x-dt-source": "hosted"}
    clip = _save(cl, "ann", _wav()).json()["callouts"][0]["clip"]
    assert _save(cl, "ann", _wav(), headers=hosted).status_code == 403
    assert cl.get("/caller/callouts", headers=hosted).status_code == 403
    assert cl.get("/caller/callouts/" + clip, headers=hosted).status_code == 403
    assert cl.post("/caller/callouts/remove", json={"player": "Ann"}, headers=hosted).status_code == 403
    assert cl.post("/caller/callouts/recorder", json={}, headers=hosted).status_code == 403


def test_a_player_taken_off_the_board_takes_the_recording_along(cl):
    _save(cl, "ann", _wav())
    cl.post("/roster/remove", json={"player": "Ann"})
    assert cl.get("/caller/callouts").json()["callouts"] == []


def test_a_player_who_changes_their_name_keeps_it(cl):
    _save(cl, "ann", _wav())
    r = cl.post("/identity/rename", json={"player": "Ann", "new_name": "Annika"})
    assert r.status_code == 200, r.text
    assert [x["name"] for x in cl.get("/caller/callouts").json()["callouts"]] == ["Annika"]


def test_the_board_plays_it_when_that_players_turn_comes(cl):
    clip = _save(cl, "bob", _wav()).json()["callouts"][0]["clip"]
    assert cl.app.state.ctx.caller.callout("Bob") == "callouts/" + clip


# ── the recorder window ─────────────────────────────────────────────────────────────────────

def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def recorder(tmp_path):
    from trainer.recorder import Recorder
    rec = Recorder(tmp_path, port=_free_port(), host="127.0.0.1", idle_s=60)
    yield rec
    rec.close()


def _get(rec, path="/", method="GET", data=None):
    unchecked = ssl.create_default_context()
    unchecked.check_hostname = False
    unchecked.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request("https://127.0.0.1:%d%s" % (rec.port, path), method=method, data=data)
    return urllib.request.urlopen(req, context=unchecked, timeout=5)


def _hand_in(rec, name, raw, key=None):
    path = "/?" + urllib.parse.urlencode({"k": rec.key if key is None else key, "who": name})
    try:
        return _get(rec, path, method="POST", data=raw).status
    except urllib.error.HTTPError as e:
        return e.code


def test_the_recorder_is_shut_until_somebody_records(recorder):
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", recorder.port), timeout=1)
    assert recorder.open() == recorder.port
    page = _get(recorder)
    assert page.status == 200 and page.headers["content-type"].startswith("text/html")


def test_the_recorder_serves_one_page_and_nothing_else(recorder):
    recorder.open()
    for path in ("/status", "/caller/callouts", "/../players.json", "/index.html"):
        for method in ("GET", "POST"):
            with pytest.raises(urllib.error.HTTPError) as e:
                _get(recorder, path + "?k=" + recorder.key, method=method, data=b"x" if method == "POST" else None)
            assert e.value.code == 404


def test_the_recorders_page_can_send_the_sound_to_its_own_board_only(recorder):
    recorder.open()
    policy = _get(recorder).headers["content-security-policy"]
    assert "default-src 'none'" in policy and "frame-ancestors 'none'" in policy
    assert "connect-src 'self';" in policy


def test_a_sound_waits_until_the_boards_page_takes_it_once(recorder):
    recorder.open()
    assert _hand_in(recorder, "Ann & Bob", b"first") == 204
    assert _hand_in(recorder, "Ann & Bob", b"second") == 204
    assert recorder.waiting() == ["Ann & Bob"]
    assert recorder.take("Ann & Bob") == b"second" and recorder.take("Ann & Bob") is None
    assert recorder.waiting() == []


def test_only_a_window_this_board_asked_for_may_hand_in_a_sound(recorder):
    recorder.open()
    old = recorder.key
    assert _hand_in(recorder, "Ann", b"x", key="guess") == 403
    assert _hand_in(recorder, "Ann", b"x", key="") == 403
    recorder.close()
    recorder.open()
    assert recorder.key != old and _hand_in(recorder, "Ann", b"x", key=old) == 403
    assert recorder.waiting() == []


def test_a_sound_that_is_too_big_or_empty_or_one_too_many_is_refused(recorder):
    from trainer import recorder as r
    recorder.open()
    assert _hand_in(recorder, "Ann", b"") == 400
    assert _hand_in(recorder, "", b"x") == 400
    assert _hand_in(recorder, "Ann", b"x" * (r.MAX_SOUND + 1)) == 413
    assert [_hand_in(recorder, "p%d" % i, b"x") for i in range(r.MAX_WAITING + 1)] == [204] * r.MAX_WAITING + [429]


def test_a_sound_nobody_took_goes_when_the_door_shuts(recorder):
    recorder.open()
    _hand_in(recorder, "Ann", b"x")
    recorder.close()
    assert recorder.waiting() == []


def test_the_boards_page_hears_of_a_waiting_sound_and_takes_it(cl):
    recorder = cl.app.state.ctx.recorder
    recorder.port, recorder.host = _free_port(), "127.0.0.1"
    asked = cl.post("/caller/callouts/recorder", json={}).json()
    assert asked == {"port": recorder.port, "key": recorder.key}
    assert cl.get("/caller/callouts").json()["waiting"] == []
    _hand_in(recorder, "Ann", b"raw")
    assert cl.get("/caller/callouts").json()["waiting"] == ["Ann"]
    hosted = {"x-dt-source": "hosted"}
    assert cl.post("/caller/callouts/take", json={"player": "Ann"}, headers=hosted).status_code == 403
    got = cl.post("/caller/callouts/take", json={"player": "Ann"})
    assert base64.b64decode(got.json()["sound"]) == b"raw"
    assert cl.post("/caller/callouts/take", json={"player": "Ann"}).status_code == 404
    recorder.close()


def test_the_certificate_is_kept_so_the_browser_asks_once(tmp_path):
    from trainer.recorder import Recorder
    one, two = (Recorder(tmp_path, port=_free_port(), host="127.0.0.1") for _ in range(2))
    seen = []
    for rec in (one, two):
        rec.open()
        seen.append(ssl.get_server_certificate(("127.0.0.1", rec.port), timeout=5))
        rec.close()
    assert seen[0] == seen[1]
    assert (tmp_path / "recorder" / "tls.pem").stat().st_mode & 0o077 == 0


def test_a_certificate_close_to_its_end_is_made_new(tmp_path, monkeypatch):
    from trainer import recorder as r
    before = r.certificate(tmp_path).read_bytes()
    assert r.certificate(tmp_path).read_bytes() == before
    monkeypatch.setattr(r, "RENEW_DAYS", r.VALID_DAYS + 1)
    assert r.certificate(tmp_path).read_bytes() != before


def test_a_damaged_certificate_is_made_new(tmp_path):
    from trainer import recorder as r
    r.certificate(tmp_path).write_bytes(b"half a file")
    assert b"BEGIN CERTIFICATE" in r.certificate(tmp_path).read_bytes()


@pytest.mark.parametrize("said,port", [("", 8789), ("9001", 9001), ("0", 0), ("-1", 8789), ("x", 8789)])
def test_the_port_can_be_moved_or_switched_off(monkeypatch, said, port):
    from trainer import recorder as r
    monkeypatch.setenv("DT_RECORDER_PORT", said)
    assert r.port_from_env() == port
    if port == 0:
        with pytest.raises(OSError):
            r.Recorder("/nonexistent").open()


def test_the_recorder_closes_by_itself(tmp_path):
    import time
    from trainer.recorder import Recorder
    rec = Recorder(tmp_path, port=_free_port(), host="127.0.0.1", idle_s=0.3)
    rec.open()
    end = time.monotonic() + 8
    while rec.running() and time.monotonic() < end:
        time.sleep(0.05)
    assert not rec.running()
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", rec.port), timeout=1)
    assert rec.open() == rec.port                     # and opens again
    rec.close()


def test_somebody_who_never_finishes_the_handshake_holds_nobody_up(recorder):
    recorder.open()
    with socket.create_connection(("127.0.0.1", recorder.port), timeout=2):
        assert _get(recorder).status == 200


def test_a_taken_port_is_said_and_costs_nothing_else(cl, monkeypatch):
    with socket.socket() as taken:
        taken.bind(("0.0.0.0", 0))
        taken.listen(1)
        monkeypatch.setattr(cl.app.state.ctx.recorder, "port", taken.getsockname()[1])
        r = cl.post("/caller/callouts/recorder", json={})
        assert r.status_code == 503 and "recorder" in r.json()["detail"]
        assert cl.get("/caller/callouts").status_code == 200


# ── the board's own speaker ─────────────────────────────────────────────────────────────────

def test_the_speaker_fetches_a_callout_from_the_board_and_leaves_nothing_behind(tmp_path, monkeypatch):
    from trainer.caller import player
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    asked, heard = [], []

    def opener(url, timeout=None):
        asked.append(url)
        return io.BytesIO(_wav())

    monkeypatch.setattr(player.urllib.request, "urlopen", opener)
    player.play(["callouts/" + "a" * 16, "callouts/../../etc/passwd"], 0.5,
                run=lambda argv: heard.append(Path(argv[-1]).read_bytes()[:4]))
    assert heard == [b"RIFF"] and asked == [player.CALLOUTS_URL + "a" * 16]
    assert list(tmp_path.iterdir()) == []


def test_a_callout_the_speaker_cannot_fetch_is_skipped_and_the_rest_is_said(tmp_path, monkeypatch, capsys):
    from trainer.caller import player
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    monkeypatch.setenv("DT_VOICE_DIR", str(tmp_path))
    (tmp_path / "20.wav").write_bytes(_wav())

    def gone(url, timeout=None):
        raise OSError("no board")

    monkeypatch.setattr(player.urllib.request, "urlopen", gone)
    played = []
    player.play(["callouts/" + "a" * 16, "20"], 0.5, run=lambda argv: played.append(argv[-1]))
    assert played == [str(tmp_path / "20.wav")]


def test_the_index_is_plain_json_a_person_can_read(tmp_path):
    clip = co.Callouts(tmp_path).save("Ann", _wav())
    assert json.loads((tmp_path / "callouts" / "index.json").read_text()) == {"ann": {"name": "Ann", "clip": clip}}
