"""Pi speaker. Reads the trainer event stream and plays call clips with pw-play.

Stdlib only. It does not import the game, the routes, or the bridge, and a
failure logs one line and the loop continues. The default sink is never changed.
"""
import json
import os
import subprocess
import tempfile
import time
import urllib.request

def _port():
    raw = (os.environ.get("DT_PORT") or "8788").strip()
    return raw if raw.isdigit() else "8788"


EVENTS_URL = "http://127.0.0.1:%s/events" % _port()
STATUS_URL = "http://127.0.0.1:%s/caller/pi-status" % _port()
CALLOUTS_URL = "http://127.0.0.1:%s/caller/callouts/" % _port()
REPORT_S = 60.0
# The same rule as trainer.caller.voices.voice_dir, repeated here: this module imports nothing
# of the trainer (a test holds it to the standard library).
_VOICES_ROOT = "/usr/share/ocd-core/voices"
_DEFAULT_VOICE = "ljspeech"


class CallQueue(list):
    """Pi calls still waiting. `newest` is the last non-null run_id, not a sort."""

    def __init__(self):
        super().__init__()
        self.newest = None
        self.seen_runs = set()


def _stale(ts, now):
    return now - float(ts) > 3


def should_play(env, seen, now):
    """True when this envelope is a fresh, unseen call aimed at the Pi.

    Does not record the cid and does not play. Age exactly 3s is still fresh.
    """
    if not isinstance(env, dict):
        return False
    data = env.get("data")
    if not isinstance(data, dict):
        return False
    try:
        if _stale(env["ts"], now):
            return False
    except (KeyError, TypeError, ValueError):
        return False
    if data.get("cid") in seen:
        return False
    sinks = data.get("sinks")
    return isinstance(sinks, list) and "pi" in sinks


def observe(env, queue, seen, now):
    """Record the cid, then apply run_id / stale / replaces. Never plays.

    A new run_id retires the previous game's queued calls before the stale
    return, so a late event cannot clear a phrase still inside the window
    and also cannot keep the previous game queued. A cid is recorded even
    when it will not be played, so a later replay of it stays dropped.
    """
    if not isinstance(env, dict) or env.get("type") != "call":
        return
    data = env.get("data")
    if not isinstance(data, dict):
        return
    cid = data.get("cid")
    if cid is None or cid in seen:
        return
    seen.add(cid)

    run = data.get("run_id")
    if run is not None:
        if run != queue.newest:
            if run in queue.seen_runs:
                return
            queue.newest = run
            queue[:] = [item for item in queue if item["run_id"] == run]
        queue.seen_runs.add(run)

    try:
        ts = float(env["ts"])
    except (KeyError, TypeError, ValueError):
        return
    if _stale(ts, now):
        return

    replaces = data.get("replaces")
    if replaces is not None:
        queue[:] = [item for item in queue if item["cid"] != replaces]

    clips = data.get("clips")
    if not isinstance(clips, list) or len(clips) == 0:
        return
    sinks = data.get("sinks")
    if not isinstance(sinks, list) or "pi" not in sinks:
        return
    try:
        volume = float(data["volume"]) if data.get("volume") is not None else 0.8
    except (TypeError, ValueError, KeyError):
        print("[caller] bad volume", flush=True)
        return
    queue.append({
        "cid": cid,
        "clips": [str(c) for c in clips],
        "volume": volume,
        "voice": data.get("voice") if isinstance(data.get("voice"), str) else None,
        "ts": ts,
        "run_id": run,
    })


_KEY_CHARS = set("abcdefghijklmnopqrstuvwxyz0123456789-_")
_EXTS = ("mp3", "ogg", "wav")
_PLAYERS = "players/"
_CALLOUTS = "callouts/"


def _voice_key(voice):
    """A voice is a folder name — `[a-z0-9][a-z0-9_-]{0,47}`, the trainer's rule — never a path.
    Anything else (an older trainer's None, a stray value) is the default voice."""
    if (isinstance(voice, str) and 0 < len(voice) <= 48 and set(voice) <= _KEY_CHARS
            and voice[0] not in "-_"):
        return voice
    return _DEFAULT_VOICE


def _plain(name):
    """A clip name with no way out of its folder."""
    return bool(name) and "/" not in name and "\\" not in name and not name.startswith(".")


def _pack_ext(folder):
    """A v2 pack's audio extension (pack.json `ext`), or None for a v1 pack."""
    try:
        with open(os.path.join(folder, "pack.json"), encoding="utf-8") as f:
            ext = json.load(f).get("ext")
    except (OSError, ValueError, AttributeError):
        return None
    return ext if ext in _EXTS else None


def fetch_callout(name):
    """A player's own recording as a file of this user's, or None. The speaker runs as another user
    than the board and cannot read its folder, so it asks the board, each time: once the player
    deletes the recording, nothing of it is left here."""
    if len(name) != 16 or not set(name) <= set("0123456789abcdef"):
        return None
    try:
        with urllib.request.urlopen(CALLOUTS_URL + name, timeout=2) as resp:
            data = resp.read(1_000_000)
        fd, path = tempfile.mkstemp(suffix=".wav", dir=os.environ.get("XDG_RUNTIME_DIR") or None)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        return path
    except OSError as e:
        print("[caller] no callout: %s" % e, flush=True)
        return None


def clip_path(stem, voice=None):
    """A clip of the voice the call named. No voice named (an older trainer): the default one.
    `players/<stem>` is a player's name in a v2 pack's players/ folder. The pack's own audio
    (pack.json `ext`) is tried first, then .mp3, .ogg and .wav; a clip that is not there gets
    the first of those names (the miss is logged against it)."""
    key = _voice_key(voice)
    one = os.environ.get("DT_VOICE_DIR")
    folder = one if (one and key == _DEFAULT_VOICE) else os.path.join(
        os.environ.get("DT_VOICES_DIR", _VOICES_ROOT), key)
    name = str(stem)
    base = folder
    if name.startswith(_PLAYERS):
        name = name[len(_PLAYERS):]
        base = os.path.join(folder, "players")
    if not _plain(name):
        name = "_invalid_"
    first = _pack_ext(folder)
    order = ((first,) if first else ()) + tuple(e for e in _EXTS if e != first)
    for ext in order:
        path = os.path.join(base, "%s.%s" % (name, ext))
        if os.path.isfile(path):
            return path
    return os.path.join(base, "%s.%s" % (name, first or "wav"))


def play(clips, volume, run=subprocess.run, voice=None):
    """One pw-play per clip, in order. A missing file or a bad exit is skipped."""
    try:
        vol = f"{float(volume):.2f}"
    except (TypeError, ValueError):
        print("[caller] bad volume %r" % (volume,), flush=True)
        return
    for stem in map(str, clips):
        fetched = stem.startswith(_CALLOUTS)
        path = fetch_callout(stem[len(_CALLOUTS):]) if fetched else clip_path(stem, voice)
        if path is None or not os.path.isfile(path):
            print("[caller] missing clip %s" % (path or stem), flush=True)
            continue
        argv = ["pw-play", "--volume", vol, path]
        try:
            proc = run(argv)
        except Exception as e:
            print("[caller] pw-play failed: %s" % e, flush=True)
            continue
        finally:
            if fetched:
                os.unlink(path)
        code = getattr(proc, "returncode", 0)
        if code:
            print("[caller] pw-play exited %s" % code, flush=True)


def drain(queue, now, run=subprocess.run):
    """Play queued calls that are still fresh. The one handed to play is already
    popped, so a later replaces cannot un-play it. Nothing here is interrupted."""
    while queue:
        item = queue.pop(0)
        try:
            stale = _stale(item["ts"], now)
        except (KeyError, TypeError, ValueError):
            print("[caller] bad queued call", flush=True)
            continue
        if stale:
            continue
        try:
            play(item["clips"], item["volume"], run=run, voice=item.get("voice"))
        except Exception as e:
            print("[caller] play failed: %s" % e, flush=True)


def _one_line(text):
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    lines = (text or "").strip().splitlines()
    return lines[0][:200] if lines else ""


def _post(url, body):
    raw = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url, data=raw, method="POST",
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            resp.read()
    except Exception as e:
        print("[caller] report failed: %s" % e, flush=True)


def report(url, run=subprocess.run):
    """POST running/sink/error. pactl is only asked for the name; the sink is not changed."""
    sink = None
    error = None
    try:
        proc = run(["pactl", "get-default-sink"], capture_output=True, text=True)
        code = getattr(proc, "returncode", 1)
        if code is None:
            code = 1
        out = getattr(proc, "stdout", "") or ""
        err = getattr(proc, "stderr", "") or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        name = out[:-1] if out.endswith("\n") else out
        if code or name == "":
            sink = None
            error = _one_line(err) or ("no default sink" if not code else "pactl exited %s" % code)
        else:
            sink = name
            error = None
    except Exception as e:
        error = _one_line(str(e)) or "pactl failed"
    body = {"running": True, "sink": sink, "error": error}
    _post(url, body)


def _norm(chunk):
    return chunk.replace("\r\n", "\n").replace("\r", "\n")


def _value(line, name):
    rest = line[len(name):]
    if rest.startswith(" "):
        rest = rest[1:]
    return rest


def _events(chunk):
    """JSON events in the chunk, in order. A heartbeat is not an event."""
    found = []
    for block in _norm(chunk).split("\n\n"):
        data_lines = []
        for line in block.split("\n"):
            if not line or line.startswith(":"):
                continue
            if line.startswith("data:"):
                data_lines.append(_value(line, "data:"))
        if not data_lines:
            continue
        try:
            env = json.loads("\n".join(data_lines))
        except json.JSONDecodeError:
            print("[caller] bad sse json", flush=True)
            continue
        if isinstance(env, dict):
            found.append(env)
    return found


def parse_sse(chunk):
    """Call envelopes in one chunk. A heartbeat and a bus_reset yield nothing."""
    return [env for env in _events(chunk) if env.get("type") == "call"]


def _forget(queue, seen):
    """A new trainer process numbers cids and runs from scratch."""
    seen.clear()
    queue.clear()
    queue.newest = None
    queue.seen_runs.clear()


def next_last_event_id(chunk, current):
    """Last real `id:` line in the chunk, else the id the caller already had."""
    last = current
    for line in _norm(chunk).split("\n"):
        if line.startswith("id:"):
            value = _value(line, "id:")
            if value != "":
                last = value
    return last


def handle_chunk(chunk, queue, seen, last_id, now):
    # A bus_reset has no id: line. last_id stays until the next real event.
    # It must land before a later call in this chunk, or that call is dropped
    # as a cid the previous trainer process already published.
    last_id = next_last_event_id(chunk, last_id)
    for env in _events(chunk):
        if env.get("type") == "bus_reset":
            _forget(queue, seen)
            continue
        if env.get("type") != "call":
            continue
        try:
            observe(env, queue, seen, now)
        except Exception as e:
            print("[caller] observe failed: %s" % e, flush=True)
    return last_id


def report_due(last_report, now, interval=REPORT_S):
    if last_report is None:
        return True
    return now - last_report >= interval


def event_request(url, last_event_id):
    """First connect sends no Last-Event-ID. A reconnect sends the last real id."""
    req = urllib.request.Request(url)
    if last_event_id is not None:
        req.add_header("Last-Event-ID", last_event_id)
    return req


def _safe_report(url):
    try:
        report(url)
    except Exception as e:
        print("[caller] report failed: %s" % e, flush=True)


def _read_loop(resp, queue, seen, state, status_url):
    buf = ""
    while True:
        raw = resp.readline()
        if not raw:
            return
        buf += raw.decode("utf-8", "replace")
        if not buf.endswith("\n\n") and not buf.endswith("\r\n\r\n"):
            continue
        now = time.time()
        try:
            state["last_id"] = handle_chunk(buf, queue, seen, state["last_id"], now)
        except Exception as e:
            print("[caller] %s" % e, flush=True)
        buf = ""
        try:
            drain(queue, now)
        except Exception as e:
            print("[caller] play failed: %s" % e, flush=True)
        if report_due(state["last_report"], now):
            _safe_report(status_url)
            state["last_report"] = time.time()


def serve(events_url=EVENTS_URL, status_url=STATUS_URL, opener=urllib.request.urlopen):
    seen = set()
    queue = CallQueue()
    state = {"last_id": None, "last_report": None}
    while True:
        try:
            now = time.time()
            if report_due(state["last_report"], now):
                _safe_report(status_url)
                state["last_report"] = time.time()
            req = event_request(events_url, state["last_id"])
            with opener(req, timeout=70) as resp:
                _read_loop(resp, queue, seen, state, status_url)
        except Exception as e:
            print("[caller] %s" % e, flush=True)
        # A closed stream is not an exception. Wait before reconnecting so a
        # server that accepts and drops does not get a tight loop.
        time.sleep(1)


def main():
    serve()


if __name__ == "__main__":
    main()
