"""The tablet plays a published call. The shared `ui` fixture does not expose the
event bus, so this file starts its own uvicorn the same way live_server does.

Observation is the audio stub and the DOM only — no app global, no source grep.
`window.__callerPlayed` / `__callerSse` are created by the init script.
"""
import struct
import time

import pytest

from trainer.server import create_app
from trainer.tests.conftest import StubMonitor, _blank_frames, _serve

_INIT = """
window.__callerPlayed = [];
window.__callerSse = 0;
(() => {
  const Real = window.EventSource;
  function Wrapped(url, opts) {
    const es = new Real(url, opts);
    let user = null;
    Object.defineProperty(es, "onmessage", {
      configurable: true,
      enumerable: true,
      get() { return user; },
      set(fn) {
        user = fn;
        es.addEventListener("message", (ev) => {
          try { if (fn) fn.call(es, ev); }
          finally { window.__callerSse += 1; }
        });
      },
    });
    return es;
  }
  Wrapped.prototype = Real.prototype;
  Wrapped.CONNECTING = Real.CONNECTING;
  Wrapped.OPEN = Real.OPEN;
  Wrapped.CLOSED = Real.CLOSED;
  window.EventSource = Wrapped;
})();
// These tests cover the ELEMENT path (the fallback): no Web Audio in this page.
delete window.AudioContext;
delete window.webkitAudioContext;
HTMLAudioElement.prototype.play = function () {
  // The unlock prime calls play() with no src. That is not a clip.
  if (!this.src) return Promise.resolve();
  window.__callerPlayed.push(this.src);
  const el = this;
  queueMicrotask(() => el.dispatchEvent(new Event("ended")));
  return Promise.resolve();
};
"""

_STEMS = ("t20", "20", "d20", "t19")


def _wav(tag: int = 0x80) -> bytes:
    data = bytes([tag])
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + len(data), b"WAVE", b"fmt ", 16,
        1, 1, 8000, 8000, 1, 8, b"data", len(data))
    return header + data


def _phrase(**over):
    body = {
        "cid": 1,
        "clips": ["t20", "20"],
        "sinks": ["tablet"],
        "volume": 0.8,
        "reason": "dart",
        "player": "a",
        "visit": 1,
        "replaces": None,
        "run_id": "run-1",
    }
    body.update(over)
    return body


def _wait_subscribers(bus, n=1):
    deadline = time.monotonic() + 5
    while bus.subscribers < n and time.monotonic() < deadline:
        time.sleep(0.02)
    assert bus.subscribers >= n, bus.subscribers


def _played(page):
    return page.evaluate("() => window.__callerPlayed.slice()")


def _publish(page, bus, payload, n):
    bus.publish("call", payload)
    page.wait_for_function(
        "(n) => window.__callerSse >= n", arg=n, timeout=3_000)


def _tap(page):
    box = page.locator("#start h1").bounding_box()
    assert box is not None
    page.mouse.click(box["x"] + 8, box["y"] + 8)


def _assert_played(page, suffixes):
    page.wait_for_function(
        "(n) => window.__callerPlayed.length >= n",
        arg=len(suffixes),
        timeout=2_000,
    )
    played = _played(page)
    assert len(played) == len(suffixes), played
    for got, suffix in zip(played, suffixes):
        assert got.endswith(suffix), played


@pytest.fixture
def caller_app(tmp_path, monkeypatch):
    voice = tmp_path / "voice"
    voice.mkdir()
    monkeypatch.setenv("DT_VOICE_DIR", str(voice))
    for i, stem in enumerate(_STEMS):
        (voice / ("%s.wav" % stem)).write_bytes(_wav(i + 1))
    app = create_app(
        str(tmp_path),
        capture_fn=_blank_frames,
        ts_fn=lambda: "1",
        monitor=StubMonitor(),
        batch_review=True,
        telemetry_start=False,
    )
    server = _serve(app)
    base = next(server)
    try:
        yield base, app.state.test_hooks["events"]
    finally:
        try:
            next(server)
        except StopIteration:
            pass


@pytest.fixture
def tablet(caller_app, page):
    base, bus = caller_app
    page.add_init_script(_INIT)
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(base, wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="visible", timeout=10_000)
    _wait_subscribers(bus)
    yield page, bus


def test_tablet_call_plays_in_order_after_the_first_tap(tablet):
    page, bus = tablet
    assert _played(page) == []
    _publish(page, bus, _phrase(), 1)
    assert _played(page) == []
    _tap(page)
    _assert_played(page, ("/caller/clips/t20", "/caller/clips/20"))


def test_a_call_that_names_its_voice_fetches_that_voices_clips(tablet):
    """0.11.20: with two voices on the board the call says which one speaks, and the tablet
    asks for exactly those clips."""
    page, bus = tablet
    _tap(page)
    _publish(page, bus, _phrase(voice="thorsten"), 1)
    _assert_played(page, ("/caller/clips/t20?v=thorsten", "/caller/clips/20?v=thorsten"))


def test_pi_sink_plays_nothing(tablet):
    page, bus = tablet
    _tap(page)
    assert _played(page) == []
    _publish(page, bus, _phrase(cid=1, clips=["20"], sinks=["pi"]), 1)
    assert _played(page) == []


def test_replaces_while_queued_plays_only_the_second_call(tablet):
    page, bus = tablet
    _publish(page, bus, _phrase(cid=1, clips=["t20", "20"]), 1)
    _publish(page, bus, _phrase(
        cid=2, clips=["d20", "t19"], replaces=1,
    ), 2)
    assert _played(page) == []
    _tap(page)
    _assert_played(page, ("/caller/clips/d20", "/caller/clips/t19"))


# Models Chromium's user-gesture rule. The other tests' stub always resolves, so
# a tap with an empty queue looks fine there. This one does not: play() outside
# the pointerdown turn rejects until a play() has run inside the gesture.
_GESTURE_INIT = """
window.__callerPlayed = [];
window.__callerSse = 0;
(() => {
  const Real = window.EventSource;
  function Wrapped(url, opts) {
    const es = new Real(url, opts);
    let user = null;
    Object.defineProperty(es, "onmessage", {
      configurable: true,
      enumerable: true,
      get() { return user; },
      set(fn) {
        user = fn;
        es.addEventListener("message", (ev) => {
          try { if (fn) fn.call(es, ev); }
          finally { window.__callerSse += 1; }
        });
      },
    });
    return es;
  }
  Wrapped.prototype = Real.prototype;
  Wrapped.CONNECTING = Real.CONNECTING;
  Wrapped.OPEN = Real.OPEN;
  Wrapped.CLOSED = Real.CLOSED;
  window.EventSource = Wrapped;
})();
delete window.AudioContext;
delete window.webkitAudioContext;
(() => {
  let gesture = false;
  document.addEventListener("pointerdown", () => {
    gesture = true;
    setTimeout(() => { gesture = false; }, 0);
  }, true);
  HTMLAudioElement.prototype.play = function () {
    if (this.__callerGesture !== true && !gesture) {
      return Promise.reject(new DOMException(
        "play() can only be initiated by a user gesture.", "NotAllowedError"));
    }
    if (gesture) this.__callerGesture = true;
    if (!this.src) {
      return Promise.reject(new DOMException(
        "The element has no supported sources.", "NotSupportedError"));
    }
    window.__callerPlayed.push(this.src);
    const el = this;
    queueMicrotask(() => el.dispatchEvent(new Event("ended")));
    return Promise.resolve();
  };
})();
"""


@pytest.fixture
def gesture_tablet(caller_app, page):
    base, bus = caller_app
    page.add_init_script(_GESTURE_INIT)
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(base, wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="visible", timeout=10_000)
    _wait_subscribers(bus)
    yield page, bus


def test_first_tap_unlocks_a_call_that_arrives_after_the_gesture(gesture_tablet):
    page, bus = gesture_tablet
    _tap(page)
    assert _played(page) == []
    page.wait_for_timeout(50)
    _publish(page, bus, _phrase(cid=4, clips=["t20", "20"]), 1)
    _assert_played(page, ("/caller/clips/t20", "/caller/clips/20"))


# The Web Audio path (the gap between name, "you require" and the number).
# A fake context records each scheduled clip with its start time; a clip's identity is the last
# byte of its WAV (caller_app writes 1..4 for _STEMS). Gapless = every clip starts exactly where
# the one before it ends, and all of them are scheduled before the first one has finished.
_WEBAUDIO_INIT = _INIT.replace("""HTMLAudioElement.prototype.play""", """
window.__callerScheduled = [];
class FakeBuffer { constructor(tag) { this.tag = tag; this.duration = 0.25; } }
class FakeSource {
  constructor(ctx) { this.ctx = ctx; this.buffer = null; this.onended = null; }
  connect() {}
  start(t) {
    window.__callerScheduled.push({ tag: this.buffer.tag, t });
    setTimeout(() => { if (this.onended) this.onended(); }, 10);
  }
}
class FakeCtx {
  constructor() { this.state = "suspended"; this.currentTime = 5; this.destination = {}; }
  resume() { this.state = "running"; return Promise.resolve(); }
  createGain() { return { gain: { value: 1 }, connect() {}, disconnect() {} }; }
  createBufferSource() { return new FakeSource(this); }
  decodeAudioData(ab) { const u = new Uint8Array(ab); return Promise.resolve(new FakeBuffer(u[u.length - 1])); }
}
window.AudioContext = FakeCtx;
HTMLAudioElement.prototype.play""", 1)


@pytest.fixture
def webaudio_tablet(caller_app, page):
    base, bus = caller_app
    page.add_init_script(_WEBAUDIO_INIT)
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(base, wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="visible", timeout=10_000)
    _wait_subscribers(bus)
    yield page, bus


def test_a_call_plays_gapless_through_web_audio_after_the_tap(webaudio_tablet):
    page, bus = webaudio_tablet
    _tap(page)
    page.wait_for_timeout(50)
    _publish(page, bus, _phrase(cid=7, clips=["t20", "20", "d20"]), 1)
    page.wait_for_function("() => window.__callerScheduled.length >= 3", timeout=3_000)
    sched = page.evaluate("() => window.__callerScheduled.slice()")
    assert [x["tag"] for x in sched] == [1, 2, 3], sched          # t20, 20, d20 in order
    for a, b in zip(sched, sched[1:]):
        assert abs(b["t"] - (a["t"] + 0.25)) < 1e-9, sched      # each starts where the last ends
    assert _played(page) == []                                   # the element played nothing


def test_a_missing_clip_is_skipped_and_the_rest_stays_gapless(webaudio_tablet):
    page, bus = webaudio_tablet
    _tap(page)
    page.wait_for_timeout(50)
    _publish(page, bus, _phrase(cid=8, clips=["t20", "nope", "t19"]), 1)
    page.wait_for_function("() => window.__callerScheduled.length >= 2", timeout=3_000)
    page.wait_for_timeout(100)
    sched = page.evaluate("() => window.__callerScheduled.slice()")
    assert [x["tag"] for x in sched] == [1, 4], sched
    assert abs(sched[1]["t"] - (sched[0]["t"] + 0.25)) < 1e-9


def test_the_next_call_waits_for_the_first_to_finish(webaudio_tablet):
    page, bus = webaudio_tablet
    _tap(page)
    page.wait_for_timeout(50)
    _publish(page, bus, _phrase(cid=9, clips=["t20"]), 1)
    _publish(page, bus, _phrase(cid=10, clips=["20"]), 2)
    page.wait_for_function("() => window.__callerScheduled.length >= 2", timeout=3_000)
    sched = page.evaluate("() => window.__callerScheduled.slice()")
    assert [x["tag"] for x in sched] == [1, 2], sched
