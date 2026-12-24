import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import cues from "../ocd_sfx/cues.js";
import widget from "../ocd_sfx/widget.js";

const here = path.dirname(fileURLToPath(import.meta.url));
const tests = [];

function test(name, fn) {
  tests.push({ name, fn });
}

function assert(cond, msg) {
  if (!cond) throw new Error(msg || "assertion failed");
}

const MANIFEST = {
  "celebration-popper": {
    gain: 1,
    under_voiceover_db: -5,
    sync: { at: 0.01 },
    file: "sounds/celebration/celebration-popper.wav",
  },
  "tone-ding-high": { gain: 1, under_voiceover_db: -3, sync: { at: 0 }, file: "sounds/tones/tone-ding-high.wav" },
  neg: { gain: 1, under_voiceover_db: -3, sync: { at: -1 }, file: "sounds/neg.wav" },
};

// Playback gain lives here, not in the vendored manifest. The stub gains differ
// from the manifest so a player that still reads cue.gain fails the check.
const LEVELS = {
  sounds: {
    "celebration-popper": { gain: 1.7 },
    "tone-ding-high": { gain: 1.7 },
    neg: { gain: 1.7 },
  },
};

function make() {
  const made = [];
  const fetches = [];
  const doc = {
    hidden: false,
    listeners: {},
    elements: [],
    head: { children: [], appendChild(node) { this.children.push(node); if (node.onload) node.onload(); } },
    addEventListener(type, fn, cap) {
      (this.listeners[type] ||= []).push({ fn, cap: cap === true });
    },
    createElement(tag) {
      const el = {
        tagName: tag,
        preload: "",
        src: "",
        currentTime: 0,
        played: 0,
        paused: false,
        play() { this.played += 1; return Promise.resolve(); },
        pause() { this.paused = true; },
      };
      this.elements.push(el);
      return el;
    },
  };

  function AudioContext() {
    made.push(this);
    this.state = "suspended";
    this.currentTime = 5;
    this.destination = {};
    this.resumeCalls = 0;
    this.gains = [];
    this.sources = [];
    this.decodes = 0;
  }
  AudioContext.prototype.resume = function () {
    this.resumeCalls += 1;
    this.state = "running";
    return Promise.resolve();
  };
  AudioContext.prototype.createGain = function () {
    const node = { gain: { value: 1 }, connect() {} };
    this.gains.push(node);
    return node;
  };
  AudioContext.prototype.createBufferSource = function () {
    const src = {
      buffer: null,
      stopped: false,
      when: null,
      offset: null,
      connect() {},
      start(when, offset) { this.when = when; this.offset = offset; },
      stop() { this.stopped = true; },
    };
    this.sources.push(src);
    return src;
  };
  AudioContext.prototype.decodeAudioData = function (raw) {
    this.decodes += 1;
    return Promise.resolve({ byteLength: raw.byteLength });
  };

  const win = {
    document: doc,
    listeners: {},
    AudioContext,
    performance: { now() { return 0; } },
    fetch(url) {
      fetches.push(String(url));
      if (String(url).endsWith("manifest.json")) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(MANIFEST) });
      }
      if (String(url).endsWith("levels.json")) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(LEVELS) });
      }
      return Promise.resolve({ ok: true, arrayBuffer: () => Promise.resolve(new ArrayBuffer(8)) });
    },
    addEventListener(type, fn) {
      (this.listeners[type] ||= []).push({ fn });
    },
  };
  return { win, doc, fetches, context: () => made[0] || null };
}

function fire(target, type, event) {
  for (const item of target.listeners[type] || []) item.fn(event || {});
}

function unlock(doc) {
  assert(doc.listeners.pointerdown && doc.listeners.pointerdown[0].cap === true);
  fire(doc, "pointerdown");
}

test("nothing plays before the first tap", async () => {
  const h = make();
  const player = widget.createPlayer({ window: h.win, cues });
  assert(await player.play("celebration-popper") === false);
  assert(h.fetches.length === 0);
  assert(h.doc.elements.length === 0);
  assert(h.context() === null);
  unlock(h.doc);
  assert(h.context().resumeCalls === 1);
  assert(h.context().state === "running");
  assert(h.doc.elements[0].played >= 1);
  assert(h.doc.elements[0].src === "");
  assert(await player.play("celebration-popper") === true);
  assert(h.context().sources.length === 1);
});

test("a hidden page drops scheduled sounds and stays quiet until it shows", async () => {
  const h = make();
  const player = widget.createPlayer({ window: h.win, cues });
  unlock(h.doc);
  assert(await player.play("celebration-popper") === true);
  h.doc.hidden = true;
  fire(h.doc, "visibilitychange");
  assert(h.context().sources[0].stopped === true);
  assert(await player.play("celebration-popper") === false);
  h.doc.hidden = false;
  assert(await player.play("tone-ding-high") === true);
});

test("turning sound effects off stops them and another id does not", async () => {
  const h = make();
  const player = widget.createPlayer({ window: h.win, cues });
  unlock(h.doc);
  assert(await player.play("celebration-popper") === true);
  fire(h.win, "ocd:ext-toggle", { detail: { id: "sfx", enabled: false } });
  assert(h.context().sources[0].stopped === true);
  assert(player.enabled === false);
  assert(await player.play("celebration-popper") === false);
  fire(h.win, "ocd:ext-toggle", { detail: { id: "other", enabled: true } });
  assert(await player.play("celebration-popper") === false);
  fire(h.win, "ocd:ext-toggle", { detail: { id: "sfx", enabled: true } });
  assert(player.unlocked === true);
  assert(await player.play("celebration-popper") === true);
});

test("leaving the page stops playback", async () => {
  const h = make();
  const player = widget.createPlayer({ window: h.win, cues });
  unlock(h.doc);
  assert(await player.play("celebration-popper") === true);
  fire(h.win, "pagehide");
  assert(h.context().sources[0].stopped === true);
  assert(await player.play("celebration-popper") === false);
});

test("the sync point meets now and a negative sync.at does not seek backwards", async () => {
  const h = make();
  const player = widget.createPlayer({ window: h.win, cues });
  unlock(h.doc);
  assert(await player.play("celebration-popper") === true);
  const src = h.context().sources[0];
  assert(src.when >= h.context().currentTime);
  assert(src.when === h.context().currentTime);
  assert(src.offset === 0.01);
  assert(await player.play("neg") === true);
  assert(h.context().sources[1].offset === 0);
  assert(widget.startOffset({ sync: { at: -2 } }) === 0);
  assert(widget.startOffset({ sync: { at: 0.989 } }) === 0.989);
});

test("the gain is the master times the cue times the duck", async () => {
  const clock = { t: 11 };
  const h = make();
  const player = widget.createPlayer({ window: h.win, cues, now: () => clock.t });
  unlock(h.doc);
  cues.onEvent(player.state, { type: "call", data: { sinks: ["tablet"], clips: ["a", "b", "c", "d"] } }, 10);
  assert(await player.play("celebration-popper") === true);
  const entry = MANIFEST["celebration-popper"];
  const mul = cues.duckMultiplier(entry, player.state, clock.t);
  assert(mul < 1);
  const gain = h.context().gains[0].gain.value;
  const per = LEVELS.sounds["celebration-popper"].gain;
  assert(Math.abs(gain - widget.MASTER_GAIN * per * mul) < 1e-9);
  assert(widget.MASTER_GAIN === 1);
});

test("the player reads levels.json and ignores the manifest gain", async () => {
  const h = make();
  const player = widget.createPlayer({ window: h.win, cues });
  unlock(h.doc);
  assert(await player.play("celebration-popper") === true);
  assert(h.fetches.some((url) => url.indexOf("levels.json") !== -1));
  const played = h.context().gains[0].gain.value;
  const fromLevels = widget.MASTER_GAIN * LEVELS.sounds["celebration-popper"].gain;
  const fromManifest = widget.MASTER_GAIN * MANIFEST["celebration-popper"].gain;
  assert(Math.abs(played - fromLevels) < 1e-9);
  assert(Math.abs(fromLevels - fromManifest) > 0.1);
});

test("a decoded cue is fetched once", async () => {
  const h = make();
  const player = widget.createPlayer({ window: h.win, cues });
  unlock(h.doc);
  assert(await player.play("celebration-popper") === true);
  assert(await player.play("celebration-popper") === true);
  const wavs = h.fetches.filter((url) => url.indexOf("/sounds/celebration-popper") !== -1);
  assert(wavs.length === 1);
  assert(h.fetches.filter((url) => url.indexOf("manifest.json") !== -1).length === 1);
  assert(h.fetches.filter((url) => url.indexOf("levels.json") !== -1).length === 1);
});

test("without Web Audio the cue plays through an audio element at the sync offset", async () => {
  const h = make();
  h.win.AudioContext = undefined;
  const player = widget.createPlayer({ window: h.win, cues });
  unlock(h.doc);
  assert(await player.play("celebration-popper") === true);
  const audio = h.doc.elements[h.doc.elements.length - 1];
  assert(audio.src === "/plugins/sfx/sounds/celebration-popper");
  assert(audio.currentTime === 0.01);
  assert(audio.played >= 1);
});

test("boot does nothing when the page has no shared stream", () => {
  const h = make();
  assert(widget.boot(h.win) === null);
  const calls = [];
  h.win.__OCD_EXT__ = { onEvent(fn) { calls.push(fn); } };
  h.win.OCDSfxCues = cues;
  const player = widget.boot(h.win);
  assert(player);
  assert(calls.length === 1);
  const src = fs.readFileSync(path.join(here, "../ocd_sfx/widget.js"), "utf8");
  assert(src.indexOf("onEvent") !== -1);
  assert(src.indexOf("pointerdown") !== -1);
  assert(src.indexOf("EventSource") === -1);
});

let failed = 0;
for (const item of tests) {
  try {
    await item.fn();
    console.log("ok " + item.name);
  } catch (err) {
    failed += 1;
    console.error("FAIL " + item.name);
    console.error(err && err.stack ? err.stack : err);
  }
}
if (failed) {
  console.error(failed + " failed");
  process.exit(1);
}
console.log(tests.length + " passed");
