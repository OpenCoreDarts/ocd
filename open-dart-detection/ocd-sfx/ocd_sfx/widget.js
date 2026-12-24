/* Tablet glue for the sound-effects add-on.
 *
 * Silent until the first capture-phase pointerdown, which resumes an
 * AudioContext and primes an <audio> element. After that, cues are fetched
 * once, decoded, and cached. Playback gain comes from levels.json, times
 * the duck multiplier from cues.js. The master is 1 so levels.json is the
 * only playback gain.
 *
 * sync.at is an offset into the buffer: the sync point meets "now", and
 * start() is never given a time before currentTime. A negative sync.at
 * clamps to 0.
 *
 * Tablet only. If window.__OCD_EXT__ is missing this file does nothing and
 * does not open its own stream. Hidden pages drop scheduled sounds. The
 * ocd:ext-toggle event for id "sfx" stops and starts playback.
*/
(function (root, factory) {
  var api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.OCDSfx = api;
  if (typeof window !== "undefined" && window.__OCD_EXT__) api.boot(window);
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  var MASTER_GAIN = 1;

  function startOffset(cue) {
    var at = 0;
    if (cue && cue.sync && typeof cue.sync.at === "number" && Number.isFinite(cue.sync.at)) at = cue.sync.at;
    return at > 0 ? at : 0;
  }

  function createPlayer(env) {
    env = env || {};
    var win = env.window || {};
    var doc = win.document || { hidden: false, addEventListener: function () {}, createElement: function () { return { play: function () {} }; } };
    var cuesApi = env.cues || win.OCDSfxCues || null;
    var slot = {
      state: cuesApi && typeof cuesApi.freshState === "function" ? cuesApi.freshState() : null,
    };
    var unlocked = false;
    var enabled = true;
    var left = false;
    var gen = 0;
    var manifestP = null;
    var manifest = null;
    var levelsP = null;
    var levels = null;
    var buffers = {};
    var sources = [];
    var ctx = null;
    var ready = Promise.resolve();
    function clock() {
      if (typeof env.now === "function") return env.now();
      if (win.performance && typeof win.performance.now === "function") return win.performance.now() / 1000;
      return Date.now() / 1000;
    }

    function hidden() {
      return !!doc.hidden;
    }

    function canPlay() {
      return unlocked && enabled && !left && !hidden();
    }

    function ensureCtx() {
      if (ctx) return ctx;
      var AC = win.AudioContext;
      if (typeof AC !== "function") return null;
      try {
        ctx = new AC();
      } catch (err) {
        ctx = null;
      }
      return ctx;
    }

    function prime() {
      if (typeof doc.createElement !== "function") return;
      var audio = doc.createElement("audio");
      audio.preload = "auto";
      try {
        var pending = audio.play();
        if (pending && typeof pending.catch === "function") pending.catch(function () { return undefined; });
      } catch (err) {
        return undefined;
      }
      return audio;
    }

    function stopAll() {
      gen += 1;
      var live = sources;
      sources = [];
      for (var i = 0; i < live.length; i++) {
        try {
          if (typeof live[i].stop === "function") live[i].stop();
        } catch (err) {
          /* already ended*/
        }
      }
    }

    function unlock() {
      if (unlocked) return ready;
      unlocked = true;
      prime();
      var c = ensureCtx();
      if (c && typeof c.resume === "function") {
        try {
          var pending = c.resume();
          if (pending && typeof pending.then === "function") {
            ready = pending.then(function () { return undefined; }, function () { return undefined; });
          }
        } catch (err) {
          ready = Promise.resolve();
        }
      }
      return ready;
    }

    function loadManifest() {
      if (manifestP) return manifestP;
      manifestP = win.fetch("/plugins/sfx/manifest.json").then(function (res) {
        if (!res || !res.ok) throw new Error("manifest");
        return res.json();
      }).then(function (body) {
        manifest = body && typeof body === "object" ? body : {};
        return manifest;
      }).catch(function (err) {
        manifestP = null;
        throw err;
      });
      return manifestP;
    }

    function loadLevels() {
      if (levelsP) return levelsP;
      levelsP = win.fetch("/plugins/sfx/levels.json").then(function (res) {
        if (!res || !res.ok) throw new Error("levels");
        return res.json();
      }).then(function (body) {
        levels = body && typeof body === "object" ? body : {};
        return levels;
      }).catch(function (err) {
        levelsP = null;
        throw err;
      });
      return levelsP;
    }

    function levelGain(id) {
      var sounds = levels && levels.sounds && typeof levels.sounds === "object" ? levels.sounds : null;
      var row = sounds ? sounds[id] : null;
      if (row && typeof row.gain === "number" && Number.isFinite(row.gain)) return row.gain;
      return null;
    }

    function loadBuffer(id) {
      if (buffers[id]) return buffers[id];
      var job = win.fetch("/plugins/sfx/sounds/" + id).then(function (res) {
        if (!res || !res.ok) throw new Error("sound");
        return res.arrayBuffer();
      }).then(function (raw) {
        var c = ensureCtx();
        if (!c || typeof c.decodeAudioData !== "function") return { html: true };
        return c.decodeAudioData(raw);
      }).catch(function (err) {
        delete buffers[id];
        throw err;
      });
      buffers[id] = job;
      return job;
    }

    function startHtml(id, cue) {
      var audio = doc.createElement("audio");
      audio.preload = "auto";
      audio.src = "/plugins/sfx/sounds/" + id;
      var offset = startOffset(cue);
      if (offset > 0) audio.currentTime = offset;
      try {
        var pending = audio.play();
        if (pending && typeof pending.catch === "function") pending.catch(function () { return undefined; });
      } catch (err) {
        return false;
      }
      sources.push({ stop: function () { try { audio.pause(); } catch (e) { /* ended*/ } } });
      return true;
    }

    function startBuffer(id, buf, cue, per) {
      var c = ctx;
      if (!c || typeof c.createBufferSource !== "function") return startHtml(id, cue);
      var when = typeof c.currentTime === "number" ? c.currentTime : 0;
      var offset = startOffset(cue);
      var src = c.createBufferSource();
      src.buffer = buf;
      var node = c.createGain();
      var duck = 1;
      if (cuesApi && slot.state && typeof cuesApi.duckMultiplier === "function") {
        duck = cuesApi.duckMultiplier(cue, slot.state, clock());
      }
      if (typeof duck !== "number" || !Number.isFinite(duck)) duck = 1;
      node.gain.value = MASTER_GAIN * per * duck;
      if (typeof src.connect === "function") src.connect(node);
      if (typeof node.connect === "function" && c.destination) node.connect(c.destination);
      src.start(when, offset);
      sources.push(src);
      return true;
    }

    function play(id) {
      if (!canPlay()) return Promise.resolve(false);
      var my = gen;
      return ready.then(function () {
        if (my !== gen || !canPlay()) return false;
        return loadManifest().then(function (man) {
          if (my !== gen || !canPlay()) return false;
          return loadLevels().then(function () {
            if (my !== gen || !canPlay()) return false;
            var cue = man[id];
            var per = levelGain(id);
            if (!cue || per == null) return false;
            return loadBuffer(id).then(function (buf) {
              if (my !== gen || !canPlay()) return false;
              var c = ensureCtx();
              if (!c || c.state !== "running" || (buf && buf.html)) return startHtml(id, cue);
              return startBuffer(id, buf, cue, per);
            });
          });
        });
      }).catch(function () { return false; });
    }

    if (typeof doc.addEventListener === "function") {
      doc.addEventListener("pointerdown", function () { unlock(); }, true);
      doc.addEventListener("visibilitychange", function () {
        if (doc.hidden) stopAll();
      });
    }
    if (typeof win.addEventListener === "function") {
      win.addEventListener("pagehide", function () {
        left = true;
        stopAll();
      });
      win.addEventListener("ocd:ext-toggle", function (ev) {
        var detail = ev && ev.detail;
        if (!detail || detail.id !== "sfx") return;
        enabled = detail.enabled === true;
        if (!enabled) stopAll();
      });
    }

    return {
      play: play,
      get state() { return slot.state; },
      set state(value) { slot.state = value; },
      now: clock,
      get unlocked() { return unlocked; },
      get enabled() { return enabled; },
    };
  }

  function boot(win) {
    var ext = win && win.__OCD_EXT__;
    if (!ext || typeof ext.onEvent !== "function") return null;
    var cuesApi = win.OCDSfxCues || null;
    var player = createPlayer({ window: win, cues: cuesApi });

    function listen() {
      ext.onEvent(function (env) {
        var cues = win.OCDSfxCues;
        if (!cues || !player.state) return;
        var ids = cues.onEvent(player.state, env, player.now());
        for (var i = 0; i < ids.length; i++) player.play(ids[i]);
      });
    }

    if (cuesApi) {
      listen();
      return player;
    }
    var doc = win.document;
    if (!doc || typeof doc.createElement !== "function") return player;
    var script = doc.createElement("script");
    script.src = "/plugins/sfx/cues.js";
    script.onload = function () {
      if (win.OCDSfxCues) player.state = win.OCDSfxCues.freshState();
      listen();
    };
    var parent = doc.head || doc.body || doc;
    if (typeof parent.appendChild === "function") parent.appendChild(script);
    return player;
  }

  return {
    MASTER_GAIN: MASTER_GAIN,
    startOffset: startOffset,
    createPlayer: createPlayer,
    boot: boot,
  };
});
