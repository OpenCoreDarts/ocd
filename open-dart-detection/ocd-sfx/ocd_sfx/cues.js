/* Sound-effect cues for one tablet.
 *
 * Pure: an event envelope plus a small state becomes a list of cue ids.
 * No audio and no DOM. The widget plays whatever this returns.
 *
 * Moments (v1): 180, 140–179, 100–139, inner bull, outer bull, bust,
 * checkout, leg won, game won, game start. An ordinary dart with no
 * target (X01 and the other point games) is silent.
 *
 * Bands follow the overlay: 180, then >= 140, then >= 100, and only when
 * the visit is complete (slot >= 3). A bull does not suppress a band.
 * A checkout does: the flourish is the moment, the band would talk over it.
 * A bust suppresses both the bull and the band.
 *
 * visit_band is the board's own answer ("180", "140", "100", or null) and
 * wins when the envelope has the field, null included. The sum below is only
 * the fallback for an older board that omits the field. visit_total is used
 * for that sum when the board sends a finite number. Otherwise the visit is
 * the sum of the published labels (T20 = 60, D20 = 40, S20 = 20, inner bull
 * = 50, outer bull = 25, miss/bounce = 0). Bust and checkout come from
 * outcome, visit_busted, preview_success, closes_visit and remaining_after
 * — this file does not re-implement the game rules.
 *
 * Outer bull (25) has its own smaller cue, tone-ding-mid. Inner bull
 * (50 / ring bull) is tone-ding-high. Same bell, a step down.
 *
 * A dart with a non-null target (Bob's 27, Shanghai, and the other target
 * games) plays a quiet tick. hit_target is the hit tick. scored, miss,
 * and bounce are the miss tick: scored means the dart hit the board and
 * missed the target. A bust outcome still suppresses the tick, the bull,
 * and the band.
 *
 * The tick plays on the first of dart_landed and throw for that dart.
 * dart_landed's outcome is a preview and can differ from the committed
 * throw: a direct commit cannot preview bust, and a correction can change
 * the dart before the pull. The preview is what plays. The later throw is
 * the same dart and stays silent. visit_edited never emits a tick, so a
 * correction does not re-play one. A dart with no dart_landed (a late add)
 * plays from the committed throw.
 *
 * Bob's 27 charges the visit when all three darts miss. The game emits
 * round_complete with a negative delta (the points lost) after that third
 * throw. score_update is not on the bus. The bust event fires only when
 * the score goes below zero, which is a subset of those visits. The bust
 * cue plays on round_complete when mode is bobs_27 and delta is negative,
 * and bustSent keeps it to one play if the bust event follows. Another
 * target game's three misses do not: their round_complete has no such
 * delta, and the mode gate refuses them anyway.
 *
 * A remote turn (turn.remote === true: the coming throw is on the other
 * board, and this board waits) suppresses per-dart and per-visit cues,
 * including the hit and miss ticks and a Bob's 27 all-miss bust.
 * The other board's tablet plays those. A leg won and a game won still
 * play here, so both rooms hear the result. game_start clears the latch.
 *
 * Ducking: a call whose sinks include "tablet" opens a window of
 * CLIP_SECONDS per clip (one short caller word; the envelope has no
 * duration). A later tablet call, including one with replaces, restarts
 * the window. A call for the Pi alone, or a call with no clips, does not
 * move it. While the window is open the widget multiplies the cue by
 * 10^(under_voiceover_db/20).
*/
(function (root, factory) {
  var api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.OCDSfxCues = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  var CLIP_SECONDS = 0.55;

  var CUE = {
    oneEighty: "celebration-popper",
    oneForty: "notification-success-fanfare",
    ton: "notification-success-chime",
    bullInner: "tone-ding-high",
    bullOuter: "tone-ding-mid",
    bust: "notification-failure-deflate",
    checkout: "notification-success-flourish",
    leg: "celebration-applause-small",
    game: "celebration-fireworks",
    start: "digital-power-up",
    hit: "impact-light-hard",
    miss: "impact-light-soft",
  };

  var CUE_IDS = [
    CUE.oneEighty, CUE.oneForty, CUE.ton, CUE.bullInner, CUE.bullOuter,
    CUE.bust, CUE.checkout, CUE.leg, CUE.game, CUE.start,
    CUE.hit, CUE.miss,
  ];

  function freshState() {
    return {
      visitGen: 0,
      darts: [],
      seen: {},
      lastSlot: null,
      bandSent: false,
      bustSent: false,
      checkoutSent: false,
      remote: false,
      duckUntil: 0,
      gameSent: false,
      matchClosing: false,
      startedRun: null,
      legIds: {},
    };
  }

  function resetVisit(state) {
    state.visitGen += 1;
    state.darts = [];
    state.seen = {};
    state.lastSlot = null;
    state.bandSent = false;
    state.bustSent = false;
    state.checkoutSent = false;
  }

  function resetAll(state) {
    state.remote = false;
    state.duckUntil = 0;
    state.gameSent = false;
    state.matchClosing = false;
    state.startedRun = null;
    state.legIds = {};
    resetVisit(state);
  }

  function text(value) {
    return value == null ? "" : String(value);
  }

  function pointsOf(score, ring) {
    var s = text(score).toUpperCase();
    var r = text(ring).toLowerCase();
    if (s === "MISS" || s === "BO" || s === "BOUNCE" || r === "miss" || r === "bounce") return 0;
    if (s === "BULL" || s === "DBULL" || s === "D25" || s === "50" || r === "bull") return 50;
    if (s === "25" || s === "S25" || r === "25") return 25;
    var m = /^(S|D|T)?(\d{1,2})$/.exec(s);
    if (!m) return 0;
    var n = Number(m[2]);
    if (n === 25) return m[1] === "D" ? 50 : 25;
    if (n < 1 || n > 20) return 0;
    var mult = m[1] === "T" ? 3 : m[1] === "D" ? 2 : 1;
    return n * mult;
  }

  function bullOf(score, ring) {
    var s = text(score).toUpperCase();
    var r = text(ring).toLowerCase();
    if (s === "BULL" || s === "DBULL" || s === "D25" || s === "50" || r === "bull") return "inner";
    if (s === "25" || s === "S25" || r === "25") return "outer";
    return null;
  }

  function slotOf(data) {
    var n = data ? data.throw_in_visit : null;
    if (typeof n === "number" && Number.isFinite(n)) return n;
    if (typeof n === "string" && n.trim() !== "" && Number.isFinite(Number(n))) return Number(n);
    return null;
  }

  function runOf(env, data) {
    if (data && data.run_id != null) return data.run_id;
    if (env && env.run_id != null) return env.run_id;
    return "";
  }

  function dartKey(state, env, data, slot) {
    var player = data && data.player != null ? data.player : "";
    return String(runOf(env, data)) + "|" + String(player) + "|" + state.visitGen + "|" +
      (slot == null ? "?" : String(slot));
  }

  function visitTotal(data, darts) {
    var given = data ? data.visit_total : null;
    if (typeof given === "number" && Number.isFinite(given)) return given;
    var sum = 0;
    for (var i = 0; i < darts.length; i++) sum += pointsOf(darts[i].score, darts[i].ring);
    return sum;
  }

  function bandCue(total) {
    if (total === 180) return CUE.oneEighty;
    if (total >= 140 && total < 180) return CUE.oneForty;
    if (total >= 100 && total < 140) return CUE.ton;
    return null;
  }

  // undefined: the board did not say, so the sum still decides.
  // null: the board said this visit has no band.
  function bandFromBoard(data) {
    if (!data || !("visit_band" in data)) return undefined;
    if (data.visit_band === "180") return CUE.oneEighty;
    if (data.visit_band === "140") return CUE.oneForty;
    if (data.visit_band === "100") return CUE.ton;
    return null;
  }

  function isBust(data) {
    return !!(data && data.outcome === "bust");
  }

  function isCheckout(data) {
    if (!data || data.outcome === "bust" || data.visit_busted === true) return false;
    if (data.preview_success === true) return true;
    if (data.closes_visit === true) return true;
    return typeof data.remaining_after === "number" && Number.isFinite(data.remaining_after) &&
      data.remaining_after <= 0;
  }

  function deadDart(data) {
    if (!data) return false;
    return data.outcome === "bounce" || data.outcome === "miss" || data.bounce === true;
  }

  function hasTarget(data) {
    return !!(data && data.target != null);
  }

  // Quiet per-dart tick. Null when this dart is not in a target game, or when
  // its outcome is a bust (that cue replaces the tick).
  function targetTick(data) {
    if (!hasTarget(data)) return null;
    if (data.outcome === "hit_target") return CUE.hit;
    if (data.outcome === "miss" || data.outcome === "scored" || data.outcome === "bounce") return CUE.miss;
    return null;
  }

  function noteCall(state, data, now) {
    var sinks = data && Array.isArray(data.sinks) ? data.sinks : null;
    if (!sinks || sinks.indexOf("tablet") === -1) return;
    var clips = data && Array.isArray(data.clips) ? data.clips : [];
    if (clips.length === 0) return;
    var t = typeof now === "number" && Number.isFinite(now) ? now : 0;
    // Any tablet call restarts the window. `replaces` is a new phrase; so is
    // a second call that does not name the one it cuts off.
    state.duckUntil = t + clips.length * CLIP_SECONDS;
  }

  function ducking(state, now) {
    return typeof now === "number" && Number.isFinite(now) && now < state.duckUntil;
  }

  function duckMultiplier(entry, state, now) {
    if (!ducking(state, now)) return 1;
    var db = entry && typeof entry.under_voiceover_db === "number" ? entry.under_voiceover_db : 0;
    return Math.pow(10, db / 20);
  }

  function cueGain(entry, state, now, master) {
    var g = entry && typeof entry.gain === "number" ? entry.gain : 1;
    var m = typeof master === "number" ? master : 1;
    return m * g * duckMultiplier(entry, state, now);
  }

  function applyHeld(state, env, data) {
    var held = Array.isArray(data.held) ? data.held : [];
    state.darts = [];
    state.seen = {};
    for (var i = 0; i < held.length; i++) {
      var row = held[i] || {};
      state.darts.push({ score: row.score, ring: row.ring });
      state.seen[dartKey(state, env, data, i + 1)] = true;
    }
    state.lastSlot = held.length ? held.length : null;
    if (data.preview_busted) state.bustSent = true;
    if (data.preview_success || data.preview_visit_closed) state.checkoutSent = true;
    if (data.preview_over) state.matchClosing = true;
  }

  function onDart(state, env, data) {
    var slot = slotOf(data);
    var key = dartKey(state, env, data, slot);
    if (state.seen[key]) return [];
    if (slot != null && state.lastSlot != null && slot < state.lastSlot) {
      resetVisit(state);
      key = dartKey(state, env, data, slot);
    }
    state.seen[key] = true;
    if (slot != null) state.lastSlot = slot;
    if (data.preview_over === true) state.matchClosing = true;

    // Already-dead visit: this dart is not a new bust and not a new cheer.
    if (data.visit_busted === true && !isBust(data)) {
      state.bustSent = true;
      return [];
    }

    if (deadDart(data)) {
      state.darts.push({ score: "MISS", ring: "miss" });
    } else {
      state.darts.push({ score: data.score, ring: data.ring });
    }

    if (isBust(data)) {
      if (state.bustSent) return [];
      state.bustSent = true;
      return [CUE.bust];
    }

    var cues = [];
    var tick = targetTick(data);
    if (tick) cues.push(tick);
    if (!deadDart(data)) {
      var kind = bullOf(data.score, data.ring);
      if (kind === "inner") cues.push(CUE.bullInner);
      else if (kind === "outer") cues.push(CUE.bullOuter);
    }

    var checkout = isCheckout(data);
    if (checkout && !state.checkoutSent) {
      state.checkoutSent = true;
      cues.push(CUE.checkout);
    }

    var complete = (slot != null && slot >= 3) || state.darts.length >= 3;
    if (complete && !state.bandSent && !checkout) {
      var fromBoard = bandFromBoard(data);
      var band = fromBoard === undefined ? bandCue(visitTotal(data, state.darts)) : fromBoard;
      if (band) {
        state.bandSent = true;
        cues.push(band);
      }
    }
    return cues;
  }

  function onEvent(state, env, now) {
    if (!state || !env || typeof env !== "object") return [];
    var type = env.type;
    var data = env.data && typeof env.data === "object" ? env.data : {};

    if (type === "call") {
      noteCall(state, data, now);
      return [];
    }
    if (type === "game_start") {
      var run = data.run_id != null ? data.run_id : (env.id != null ? env.id : null);
      if (run != null && state.startedRun === run) return [];
      resetAll(state);
      state.startedRun = run;
      return [CUE.start];
    }
    if (type === "bus_reset" || type === "game_abandon") {
      resetAll(state);
      return [];
    }
    if (type === "takeout") {
      resetVisit(state);
      return [];
    }
    if (type === "turn") {
      state.remote = data.remote === true;
      resetVisit(state);
      return [];
    }
    if (type === "game_over") {
      state.matchClosing = true;
      if (state.gameSent) return [];
      state.gameSent = true;
      return [CUE.game];
    }
    if (type === "leg_complete") {
      if (state.matchClosing) return [];
      var lid = env.id != null ? String(env.id) : "";
      if (lid && state.legIds[lid]) return [];
      if (lid) state.legIds[lid] = true;
      return [CUE.leg];
    }
    if (state.remote && (type === "dart_landed" || type === "throw" || type === "bust" ||
        type === "visit_edited" || type === "round_complete")) {
      return [];
    }
    if (type === "visit_edited") {
      applyHeld(state, env, data);
      return [];
    }
    if (type === "bust") {
      if (state.bustSent) return [];
      state.bustSent = true;
      return [CUE.bust];
    }
    if (type === "round_complete") {
      // Bob's 27 only. A negative delta is the visit that missed with all
      // three darts and lost points. The bust event, when the score then
      // goes below zero, is the same cue and bustSent holds it to one.
      var delta = data.delta;
      if (data.mode !== "bobs_27") return [];
      if (typeof delta !== "number" || !Number.isFinite(delta) || delta >= 0) return [];
      if (state.bustSent) return [];
      state.bustSent = true;
      return [CUE.bust];
    }
    if (type === "dart_landed" || type === "throw") return onDart(state, env, data);
    return [];
  }

  return {
    CLIP_SECONDS: CLIP_SECONDS,
    CUE: CUE,
    CUE_IDS: CUE_IDS,
    freshState: freshState,
    onEvent: onEvent,
    ducking: ducking,
    duckMultiplier: duckMultiplier,
    cueGain: cueGain,
  };
});
