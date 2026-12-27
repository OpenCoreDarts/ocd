"""Pi speaker player: what it will play, and that it never touches the game.

The loop is not started here. These call the pure functions directly — no sleep,
no real :8788.
"""
import ast
import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from trainer.caller.player import (EVENTS_URL, STATUS_URL, CallQueue, clip_path,
                                   drain, event_request, handle_chunk,
                                   next_last_event_id, observe, parse_sse, play,
                                   report, report_due, should_play)

ROOT = Path(__file__).resolve().parents[2]
PLAYER = ROOT / "trainer" / "caller" / "player.py"


def call(*, cid=1, clips=("20",), sinks=("pi",), volume=0.8, visit=1,
         replaces=None, run_id=None, ts=0.0, type="call"):
    return {
        "id": cid,
        "v": 1,
        "type": type,
        "ts": ts,
        "data": {
            "cid": cid,
            "clips": list(clips),
            "sinks": list(sinks),
            "volume": volume,
            "visit": visit,
            "replaces": replaces,
            "run_id": run_id,
        },
    }


@pytest.fixture
def voice(tmp_path, monkeypatch):
    d = tmp_path / "voice"
    d.mkdir()
    monkeypatch.setenv("DT_VOICE_DIR", str(d))
    return d


def _wavs(voice, *stems):
    for stem in stems:
        (voice / (stem + ".wav")).write_bytes(b"wav")


def _recorder():
    got = []

    def run(argv, **_kw):
        got.append(list(argv))
        return subprocess.CompletedProcess(list(argv), 0)

    return got, run


def _stems(got):
    return [Path(argv[-1]).stem for argv in got]


def test_should_play_drops_stale_seen_and_sinks_without_pi():
    fresh = set()
    assert should_play(call(ts=0.0), fresh, 3.0) is True
    assert fresh == set()
    assert should_play(call(ts=0.0, sinks=["tablet", "pi"]), set(), 3.0) is True
    assert should_play(call(ts=0.0), set(), 3.001) is False
    seen = {1}
    assert should_play(call(cid=1), seen, 0.0) is False
    assert seen == {1}
    assert should_play(call(sinks=["tablet"]), set(), 0.0) is False
    assert should_play(call(sinks=[]), set(), 0.0) is False
    missing = call()
    del missing["data"]["sinks"]
    assert should_play(missing, set(), 0.0) is False


def test_play_runs_pw_play_once_per_clip_with_volume_as_an_argv(voice):
    _wavs(voice, "t20", "20", "my clip")
    got, run = _recorder()
    play(["t20", "20"], 0.8, run=run)
    play(["my clip"], 1, run=run)
    root = str(voice)
    assert got == [
        ["pw-play", "--volume", "0.80", str(Path(root) / "t20.wav")],
        ["pw-play", "--volume", "0.80", str(Path(root) / "20.wav")],
        ["pw-play", "--volume", "1.00", str(Path(root) / "my clip.wav")],
    ]
    assert all(len(argv) == 4 for argv in got)


def test_a_missing_clip_is_logged_and_skipped(voice, capsys):
    _wavs(voice, "20")
    got, run = _recorder()
    play(["nope", "20"], 0.5, run=run)
    assert _stems(got) == ["20"]
    out = capsys.readouterr().out
    assert out.count("\n") == 1
    assert "nope.wav" in out


def test_pw_play_nonzero_is_logged_and_the_next_clip_still_runs(voice, capsys):
    _wavs(voice, "t20", "20")
    got = []

    def run(argv, **_kw):
        got.append(list(argv))
        code = 3 if argv[-1].endswith("t20.wav") else 0
        return subprocess.CompletedProcess(list(argv), code)

    play(["t20", "20"], 0.8, run=run)
    assert _stems(got) == ["t20", "20"]
    out = capsys.readouterr().out
    assert out.count("\n") == 1
    assert "3" in out


def test_clip_path_defaults_to_the_ljspeech_pack(monkeypatch):
    monkeypatch.delenv("DT_VOICE_DIR", raising=False)
    assert clip_path("t20") == "/usr/share/ocd-core/voices/ljspeech/t20.wav"


def test_a_replaced_queued_call_is_not_played(voice):
    _wavs(voice, "20", "t20")
    q, seen = CallQueue(), set()
    observe(call(cid=1, clips=["20"]), q, seen, 0)
    observe(call(cid=2, clips=["t20"], replaces=1), q, seen, 0)
    got, run = _recorder()
    drain(q, 0, run=run)
    assert _stems(got) == ["t20"]


def test_a_call_already_handed_to_play_is_not_unplayed(voice):
    _wavs(voice, "20", "t20")
    q, seen = CallQueue(), set()
    observe(call(cid=1, clips=["20"]), q, seen, 0)
    got, run = _recorder()
    drain(q, 0, run=run)
    observe(call(cid=2, clips=["t20"], replaces=1), q, seen, 0)
    drain(q, 0, run=run)
    assert _stems(got) == ["20", "t20"]


def test_empty_clips_clear_the_replaced_call_and_are_not_played(voice):
    _wavs(voice, "20", "t20")
    q, seen = CallQueue(), set()
    observe(call(cid=1, clips=["20"]), q, seen, 0)
    observe(call(cid=2, clips=[], replaces=1), q, seen, 0)
    got, run = _recorder()
    drain(q, 0, run=run)
    assert got == []
    observe(call(cid=3, clips=["t20"]), q, seen, 0)
    drain(q, 0, run=run)
    assert _stems(got) == ["t20"]


def test_a_newer_run_id_drops_the_previous_run_and_is_not_a_string_sort(voice):
    _wavs(voice, "20", "t20", "d20")
    q, seen = CallQueue(), set()
    observe(call(cid=1, run_id="run-b", clips=["20"]), q, seen, 0)
    observe(call(cid=2, run_id="run-a", clips=["t20"]), q, seen, 0)
    got, run = _recorder()
    drain(q, 0, run=run)
    assert _stems(got) == ["t20"]
    observe(call(cid=3, run_id="run-b", clips=["d20"]), q, seen, 0)
    drain(q, 0, run=run)
    assert _stems(got) == ["t20"]


def test_a_null_run_id_does_not_change_the_newest_run(voice):
    _wavs(voice, "20", "t20", "d20")
    q, seen = CallQueue(), set()
    observe(call(cid=1, run_id="g1", clips=["20"]), q, seen, 0)
    observe(call(cid=2, run_id=None, clips=["t20"]), q, seen, 0)
    observe(call(cid=3, run_id="g1", clips=["d20"]), q, seen, 0)
    got, run = _recorder()
    drain(q, 0, run=run)
    assert _stems(got) == ["20", "t20", "d20"]


def test_a_newer_run_drops_a_queued_call_whose_run_id_is_null(voice):
    _wavs(voice, "20", "t20")
    q, seen = CallQueue(), set()
    observe(call(cid=1, run_id=None, clips=["20"]), q, seen, 0)
    observe(call(cid=2, run_id="g1", clips=["t20"]), q, seen, 0)
    got, run = _recorder()
    drain(q, 0, run=run)
    assert _stems(got) == ["t20"]


def test_a_stale_replaces_does_not_drop_a_phrase_still_inside_the_window(voice):
    _wavs(voice, "20", "t20")
    q, seen = CallQueue(), set()
    observe(call(cid=1, ts=99.0, clips=["20"]), q, seen, 99.0)
    observe(call(cid=2, ts=0.0, clips=["t20"], replaces=1), q, seen, 100.0)
    got, run = _recorder()
    drain(q, 100.0, run=run)
    assert _stems(got) == ["20"]


def test_a_new_run_id_retires_the_previous_game_before_the_stale_return(voice):
    _wavs(voice, "20", "t20")
    q, seen = CallQueue(), set()
    observe(call(cid=1, ts=100.0, run_id="g1", clips=["20"]), q, seen, 100.0)
    observe(call(cid=2, ts=0.0, run_id="g2", clips=["t20"]), q, seen, 100.0)
    got, run = _recorder()
    drain(q, 100.0, run=run)
    assert got == []


def test_observe_records_a_cid_it_will_not_play(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("observe played")

    monkeypatch.setattr("trainer.caller.player.play", boom)
    q, seen = CallQueue(), set()
    observe(call(cid=4, sinks=["tablet"]), q, seen, 0)
    observe(call(cid=5, ts=0.0), q, seen, 4.0)
    assert seen == {4, 5}
    assert list(q) == []
    observe(call(cid=5, ts=10.0, clips=["t20"]), q, seen, 10.0)
    assert list(q) == []


def test_both_sinks_are_queued():
    q, seen = CallQueue(), set()
    observe(call(cid=1, sinks=["tablet", "pi"]), q, seen, 0)
    observe(call(cid=2, sinks=[]), q, seen, 0)
    assert [item["cid"] for item in q] == [1]
    assert seen == {1, 2}


def test_a_queued_call_that_waited_past_3s_is_not_played(voice):
    _wavs(voice, "20")
    q, seen = CallQueue(), set()
    observe(call(cid=1, ts=0.0, clips=["20"]), q, seen, 0.0)
    got, run = _recorder()
    drain(q, 3.0, run=run)
    assert _stems(got) == ["20"]
    observe(call(cid=2, ts=0.0, clips=["20"]), q, seen, 0.0)
    drain(q, 3.001, run=run)
    assert _stems(got) == ["20"]


def test_parse_sse_recognises_a_call_ignores_a_heartbeat_and_keeps_the_id():
    env = call(cid=1, clips=["t20", "20"], ts=1700000000.0, run_id="run-1")
    chunk = "id: 7-1\ndata: %s\n\n: hb\n\n" % json.dumps(env)
    assert parse_sse(chunk) == [env]
    assert parse_sse(": hb\n\n") == []
    assert next_last_event_id(chunk, None) == "7-1"
    assert next_last_event_id(": hb\n\n", "7-1") == "7-1"
    reset = "data: %s\n\n" % json.dumps(
        {"id": 0, "v": 1, "type": "bus_reset", "ts": 1.0, "data": {"reason": "epoch"}})
    assert parse_sse(reset) == []
    assert next_last_event_id(reset, "7-1") == "7-1"


def test_a_bus_reset_forgets_seen_cids_and_does_not_move_last_id():
    """The trainer's cids restart at 0. The reset has no id: line, on purpose."""
    q, seen = CallQueue(), set()
    observe(call(cid=1, clips=["20"], run_id="run-1"), q, seen, 0)
    assert [item["cid"] for item in q] == [1]
    reset = "data: %s\n\n" % json.dumps(
        {"id": 0, "v": 1, "type": "bus_reset", "ts": 1.0, "data": {"reason": "epoch"}})
    assert not any(line.startswith("id:") for line in reset.splitlines())
    last = handle_chunk(reset, q, seen, "9-4", 1.0)
    assert last == "9-4"
    assert list(q) == []
    assert seen == set()
    assert q.newest is None
    assert q.seen_runs == set()
    observe(call(cid=1, clips=["t20"], run_id="online-m1"), q, seen, 1.0)
    assert [item["cid"] for item in q] == [1]
    assert q[0]["run_id"] == "online-m1"


def test_a_bus_reset_applies_before_a_later_call_in_the_same_chunk():
    q, seen = CallQueue(), set()
    early = call(cid=2, clips=["20"], run_id="run-1", ts=0.0)
    reset = {"id": 0, "v": 1, "type": "bus_reset", "ts": 1.0, "data": {"reason": "epoch"}}
    later = call(cid=1, clips=["t20"], run_id="online-m1", ts=2.0)
    chunk = "data: %s\n\ndata: %s\n\ndata: %s\n\n" % (
        json.dumps(early), json.dumps(reset), json.dumps(later))
    last = handle_chunk(chunk, q, seen, "9-4", 2.0)
    assert last == "9-4"
    assert [item["cid"] for item in q] == [1]
    assert q[0]["clips"] == ["t20"]
    assert seen == {1}


def test_handle_chunk_queues_the_call_and_the_id_is_the_next_last_event_id():
    env = call(cid=1, clips=["20"])
    chunk = "id: 3-1\ndata: %s\n\n" % json.dumps(env, separators=(",", ":"))
    q, seen = CallQueue(), set()
    assert handle_chunk(chunk, q, seen, None, 0) == "3-1"
    assert [item["cid"] for item in q] == [1]
    assert handle_chunk(": hb\n\n", q, seen, "3-1", 0) == "3-1"


def test_the_speaker_urls_follow_dt_port(monkeypatch):
    import importlib
    import trainer.caller.player as player
    monkeypatch.setenv("DT_PORT", "8799")
    importlib.reload(player)
    try:
        assert player.EVENTS_URL == "http://127.0.0.1:8799/events"
        assert player.STATUS_URL == "http://127.0.0.1:8799/caller/pi-status"
    finally:
        monkeypatch.delenv("DT_PORT", raising=False)
        importlib.reload(player)


def test_the_first_request_sends_no_last_event_id_and_a_reconnect_does():
    assert EVENTS_URL == "http://127.0.0.1:8788/events"
    assert STATUS_URL == "http://127.0.0.1:8788/caller/pi-status"
    first = event_request(EVENTS_URL, None)
    assert first.get_header("Last-event-id") is None
    again = event_request(EVENTS_URL, "7-1")
    assert again.get_header("Last-event-id") == "7-1"
    assert report_due(None, 0) is True
    assert report_due(0, 59.9) is False
    assert report_due(0, 60) is True


def _serve(box):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("Content-Length", "0"))
            box["path"] = self.path
            box["type"] = self.headers.get("Content-Type")
            box["body"] = json.loads(self.rfile.read(n).decode())
            self.send_response(204)
            self.end_headers()

        def log_message(self, format, *args):
            return

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def test_report_posts_running_sink_and_null_error():
    box = {}
    httpd = _serve(box)
    port = httpd.server_address[1]
    assert port != 8788

    def run(argv, **_kw):
        assert argv == ["pactl", "get-default-sink"]
        return subprocess.CompletedProcess(argv, 0, stdout="alsa_output.speaker\n", stderr="")

    try:
        report("http://127.0.0.1:%d/caller/pi-status" % port, run=run)
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert box["path"] == "/caller/pi-status"
    assert box["type"].startswith("application/json")
    assert box["body"] == {"running": True, "sink": "alsa_output.speaker", "error": None}


def test_report_posts_an_error_when_pactl_fails_and_does_not_raise():
    box = {}
    httpd = _serve(box)
    port = httpd.server_address[1]

    def run(argv, **_kw):
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="no such entity\n")

    try:
        report("http://127.0.0.1:%d/caller/pi-status" % port, run=run)
        report("http://127.0.0.1:1/caller/pi-status", run=lambda *_a, **_k: subprocess.CompletedProcess(
            [], 0, stdout="sink\n", stderr=""))
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert box["body"] == {"running": True, "sink": None, "error": "no such entity"}


def test_player_imports_no_game_code_and_main_is_not_called_on_import():
    tree = ast.parse(PLAYER.read_text())
    mods = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods.extend(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.append(node.module.split(".")[0])
    allowed = {"json", "os", "subprocess", "tempfile", "time", "urllib"}
    assert set(mods) <= allowed, mods
    for node in tree.body:
        if isinstance(node, ast.If):
            continue
        for sub in ast.walk(node):
            called = isinstance(sub, ast.Call) and getattr(sub.func, "id", None) == "main"
            assert not called


# ── Soundpack v2: MP3 / OGG, players/, hyphenated voice keys ──────────────────────────────────

@pytest.fixture
def voices_root(tmp_path, monkeypatch):
    monkeypatch.delenv("DT_VOICE_DIR", raising=False)
    monkeypatch.setenv("DT_VOICES_DIR", str(tmp_path))
    v2 = tmp_path / "vd-british-mc-1"
    (v2 / "players").mkdir(parents=True)
    (v2 / "pack.json").write_text(json.dumps({"format": 2, "ext": "mp3"}))
    for s in ("t20", "both"):
        (v2 / (s + ".mp3")).write_bytes(b"mp3")
    (v2 / "both.wav").write_bytes(b"wav")
    (v2 / "old.ogg").write_bytes(b"ogg")
    (v2 / "players" / "sam.mp3").write_bytes(b"mp3")
    return tmp_path


def test_clip_path_finds_the_packs_own_audio_first(voices_root):
    v = "vd-british-mc-1"
    assert clip_path("t20", v) == str(voices_root / v / "t20.mp3")
    assert clip_path("both", v) == str(voices_root / v / "both.mp3")    # pack.json ext wins
    assert clip_path("old", v) == str(voices_root / v / "old.ogg")
    # missing: the pack's own extension, so the log names the file the pack should have
    assert clip_path("nope", v) == str(voices_root / v / "nope.mp3")


def test_clip_path_reads_a_player_name_from_players(voices_root):
    v = "vd-british-mc-1"
    assert clip_path("players/sam", v) == str(voices_root / v / "players" / "sam.mp3")


def test_clip_path_never_leaves_the_voice_folder(voices_root):
    for stem in ("players/../../x", "../t20", "players/a/b", ".hidden", "a\\b"):
        path = clip_path(stem, "vd-british-mc-1")
        assert path.startswith(str(voices_root / "vd-british-mc-1") + "/"), path
        assert "/../" not in path
    # a voice that is not a folder name is the default voice, never a path
    for bad in ("../etc", "a/b", "Bad", "-x", "x" * 49):
        assert clip_path("t20", bad) == str(voices_root / "ljspeech" / "t20.wav")


def test_a_v2_call_plays_mp3_and_player_clips(voices_root):
    got, run = _recorder()
    play(["players/sam", "t20"], 0.5, run=run, voice="vd-british-mc-1")
    assert [Path(a[-1]).name for a in got] == ["sam.mp3", "t20.mp3"]
