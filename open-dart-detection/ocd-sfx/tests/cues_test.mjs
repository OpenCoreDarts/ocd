import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import cues from "../ocd_sfx/cues.js";

const here = path.dirname(fileURLToPath(import.meta.url));
const tests = [];

function test(name, fn) {
  tests.push({ name, fn });
}

function assert(cond, msg) {
  if (!cond) throw new Error(msg || "assertion failed");
}

function same(got, want) {
  const a = [...got].sort();
  const b = [...want].sort();
  assert(a.length === b.length && a.every((x, i) => x === b[i]), "got [" + a.join(", ") + "] want [" + b.join(", ") + "]");
}

function dart(slot, score, extra, type) {
  return {
    type: type || "throw",
    data: Object.assign({ throw_in_visit: slot, score: score, run_id: "r", player: "p" }, extra || {}),
  };
}

function feed(scores, extraOnLast) {
  const state = cues.freshState();
  let last = [];
  scores.forEach((score, i) => {
    const extra = i === scores.length - 1 ? extraOnLast : undefined;
    last = cues.onEvent(state, dart(i + 1, score, extra), 0);
  });
  return { state, last };
}

test("an ordinary dart plays nothing", () => {
  const state = cues.freshState();
  same(cues.onEvent(state, dart(1, "S20"), 0), []);
  same(cues.onEvent(state, dart(2, "S5"), 0), []);
  same(cues.onEvent(state, dart(3, "S1"), 0), []);
  same(cues.onEvent(cues.freshState(), dart(1, "MISS"), 0), []);
  same(cues.onEvent(cues.freshState(), dart(1, "D20"), 0), []);
});

test("a hit on the target plays the hit tick", () => {
  same(cues.onEvent(cues.freshState(), dart(1, "D1", { target: 1, target_ring: "double", outcome: "hit_target" }), 0), [cues.CUE.hit]);
  same(cues.onEvent(cues.freshState(), dart(1, "BULL", { target: "Bull", target_ring: "double", outcome: "hit_target", ring: "bull" }), 0), [cues.CUE.hit, cues.CUE.bullInner]);
});

test("a scored dart with a target plays the miss tick", () => {
  same(cues.onEvent(cues.freshState(), dart(1, "S20", { target: 1, target_ring: "double", outcome: "scored" }), 0), [cues.CUE.miss]);
});

test("a miss with a target plays the miss tick", () => {
  same(cues.onEvent(cues.freshState(), dart(1, "MISS", { target: 1, target_ring: "double", outcome: "miss", ring: "miss" }), 0), [cues.CUE.miss]);
});

test("a bounce with a target plays the miss tick", () => {
  same(cues.onEvent(cues.freshState(), dart(1, "MISS", { target: 1, outcome: "bounce", bounce: true, ring: "miss" }), 0), [cues.CUE.miss]);
});

test("a dart with no target stays silent", () => {
  same(cues.onEvent(cues.freshState(), dart(1, "S20", { target: null, outcome: "scored" }), 0), []);
  same(cues.onEvent(cues.freshState(), dart(1, "MISS", { target: null, outcome: "miss" }), 0), []);
  same(cues.onEvent(cues.freshState(), dart(1, "MISS", { target: null, outcome: "bounce", bounce: true }), 0), []);
  same(cues.onEvent(cues.freshState(), dart(1, "T20", { outcome: "hit_target" }), 0), []);
});

test("dart_landed and the following throw tick once", () => {
  const state = cues.freshState();
  same(cues.onEvent(state, dart(1, "D1", { target: 1, outcome: "hit_target" }, "dart_landed"), 0), [cues.CUE.hit]);
  same(cues.onEvent(state, dart(1, "D1", { target: 1, outcome: "hit_target" }), 0), []);
  // dart_landed.outcome is a preview and can differ from the committed throw. The preview plays.
  same(cues.onEvent(state, dart(2, "S5", { target: 1, outcome: "miss" }, "dart_landed"), 0), [cues.CUE.miss]);
  same(cues.onEvent(state, dart(2, "D1", { target: 1, outcome: "hit_target" }), 0), []);
});

test("a correction never re-plays a tick", () => {
  const state = cues.freshState();
  same(cues.onEvent(state, dart(1, "D1", { target: 1, outcome: "hit_target" }, "dart_landed"), 0), [cues.CUE.hit]);
  same(cues.onEvent(state, {
    type: "visit_edited",
    data: {
      run_id: "r",
      player: "p",
      action: "correct",
      held: [{ score: "S20", target: 1, outcome: "scored" }],
    },
  }, 0), []);
  same(cues.onEvent(state, dart(1, "S20", { target: 1, outcome: "scored" }), 0), []);
});

function bobsMiss(slot, outcome) {
  return dart(slot, outcome === "miss" ? "MISS" : "S5", {
    target: 1,
    target_ring: "double",
    outcome: outcome,
    mode: "bobs_27",
    ring: outcome === "miss" ? "miss" : "single",
  });
}

test("Bob's 27 three misses play a miss tick each and the bust once", () => {
  const state = cues.freshState();
  same(cues.onEvent(state, bobsMiss(1, "miss"), 0), [cues.CUE.miss]);
  same(cues.onEvent(state, bobsMiss(2, "scored"), 0), [cues.CUE.miss]);
  same(cues.onEvent(state, bobsMiss(3, "bounce"), 0), [cues.CUE.miss]);
  same(cues.onEvent(state, {
    type: "round_complete",
    data: { mode: "bobs_27", target: 1, hits: 0, delta: -2, score: 25, run_id: "r", player: "p" },
  }, 0), [cues.CUE.bust]);
  same(cues.onEvent(state, { type: "bust", data: { mode: "bobs_27", score: 25, run_id: "r" } }, 0), []);
});

test("Bob's 27 two misses and a hit do not play the bust", () => {
  const state = cues.freshState();
  same(cues.onEvent(state, bobsMiss(1, "miss"), 0), [cues.CUE.miss]);
  same(cues.onEvent(state, bobsMiss(2, "scored"), 0), [cues.CUE.miss]);
  same(cues.onEvent(state, dart(3, "D1", { target: 1, target_ring: "double", outcome: "hit_target", mode: "bobs_27" }), 0), [cues.CUE.hit]);
  same(cues.onEvent(state, {
    type: "round_complete",
    data: { mode: "bobs_27", target: 1, hits: 1, delta: 2, score: 29, run_id: "r", player: "p" },
  }, 0), []);
});

test("another target game with three misses does not play the bust", () => {
  const state = cues.freshState();
  for (let slot = 1; slot <= 3; slot += 1) {
    same(cues.onEvent(state, dart(slot, "S5", {
      target: 1, target_ring: "single", outcome: "scored", mode: "shanghai",
    }), 0), [cues.CUE.miss]);
  }
  same(cues.onEvent(state, {
    type: "round_complete",
    data: { mode: "shanghai", round: 1, score: 0, run_id: "r", player: "p" },
  }, 0), []);
});

test("a negative delta from another mode does not play the bust", () => {
  const state = cues.freshState();
  same(cues.onEvent(state, {
    type: "round_complete",
    data: { mode: "shanghai", delta: -10, run_id: "r", player: "p" },
  }, 0), []);
});

test("a Bob's 27 round with delta zero does not play the bust", () => {
  const state = cues.freshState();
  same(cues.onEvent(state, {
    type: "round_complete",
    data: { mode: "bobs_27", target: 1, hits: 0, delta: 0, score: 27, run_id: "r", player: "p" },
  }, 0), []);
});

test("99 is silent and 100 is a ton", () => {
  same(feed(["T20", "S20", "S19"]).last, []);
  same(feed(["T20", "S20", "S20"]).last, [cues.CUE.ton]);
});

test("139 is a ton and 140 is the higher band", () => {
  same(feed(["T20", "T20", "S19"]).last, [cues.CUE.ton]);
  same(feed(["T20", "T20", "S20"]).last, [cues.CUE.oneForty]);
});

test("179 is the 140 band and 180 is its own cue", () => {
  same(feed(["T20", "T20", "T19"], { visit_total: 179 }).last, [cues.CUE.oneForty]);
  same(feed(["T20", "T20", "T20"]).last, [cues.CUE.oneEighty]);
});

test("the first two darts of a 180 are silent", () => {
  const state = cues.freshState();
  same(cues.onEvent(state, dart(1, "T20"), 0), []);
  same(cues.onEvent(state, dart(2, "T20"), 0), []);
  same(cues.onEvent(state, dart(3, "T20"), 0), [cues.CUE.oneEighty]);
});

test("a visit_total from the board wins over the sum of the labels", () => {
  same(feed(["S20", "S20", "S20"], { visit_total: 180 }).last, [cues.CUE.oneEighty]);
});

test("a visit_band from the board overrides the sum", () => {
  same(feed(["T20", "T20", "T20"], { visit_band: "100" }).last, [cues.CUE.ton]);
  same(feed(["T20", "T20", "T20"], { visit_band: "140" }).last, [cues.CUE.oneForty]);
  same(feed(["S20", "S20", "S20"], { visit_band: "180" }).last, [cues.CUE.oneEighty]);
  same(feed(["T20", "T20", "T20"], { visit_band: null }).last, []);
  same(feed(["T20", "T20", "T20"], { visit_band: "180", closes_visit: true }).last, [cues.CUE.checkout]);
});

test("without visit_band the bands stay the sum", () => {
  same(feed(["T20", "T20", "T20"]).last, [cues.CUE.oneEighty]);
  same(feed(["T20", "T20", "S20"]).last, [cues.CUE.oneForty]);
  same(feed(["T20", "S20", "S20"]).last, [cues.CUE.ton]);
});

test("a bust still wins when the board sends a band", () => {
  same(cues.onEvent(cues.freshState(), dart(3, "T20", { outcome: "bust", visit_band: "180" }), 0), [cues.CUE.bust]);
});

test("a bull inside a 140 plays the bull and the band", () => {
  same(feed(["T20", "T20", "BULL"]).last, [cues.CUE.bullInner, cues.CUE.oneForty]);
});

test("an inner bull has the high bell", () => {
  same(cues.onEvent(cues.freshState(), dart(1, "BULL", { ring: "bull" }), 0), [cues.CUE.bullInner]);
});

test("an outer bull has its own quieter bell", () => {
  same(cues.onEvent(cues.freshState(), dart(1, "25", { ring: "25" }), 0), [cues.CUE.bullOuter]);
});

test("a bust plays the deflate and suppresses the bull and the band", () => {
  same(cues.onEvent(cues.freshState(), dart(1, "BULL", { outcome: "bust" }), 0), [cues.CUE.bust]);
  const state = cues.freshState();
  same(cues.onEvent(state, dart(3, "T20", { outcome: "bust", visit_total: 180 }), 0), [cues.CUE.bust]);
});

test("a bust event plays once and a later dart of the dead visit is silent", () => {
  const state = cues.freshState();
  same(cues.onEvent(state, { type: "bust", data: { run_id: "r" } }, 0), [cues.CUE.bust]);
  same(cues.onEvent(state, { type: "bust", data: { run_id: "r" } }, 0), []);
  same(cues.onEvent(state, dart(2, "T20", { visit_busted: true }), 0), []);
});

test("a checkout fires once across preview, commit and game over", () => {
  const state = cues.freshState();
  same(cues.onEvent(state, dart(1, "D20", { preview_success: true }, "dart_landed"), 0), [cues.CUE.checkout]);
  same(cues.onEvent(state, dart(1, "D20", { remaining_after: 0 }), 0), []);
  same(cues.onEvent(state, { type: "game_over", id: "over", data: { run_id: "r" } }, 0), [cues.CUE.game]);
});

test("a checkout does not also play the visit band", () => {
  same(feed(["T20", "S20", "S20"], { preview_success: true }).last, [cues.CUE.checkout]);
  same(feed(["T20", "T20", "T20"], { closes_visit: true }).last, [cues.CUE.checkout]);
});

test("a direct commit checkout plays once and the game won sound is separate", () => {
  const state = cues.freshState();
  same(cues.onEvent(state, dart(1, "D16", { remaining_after: 0 }), 0), [cues.CUE.checkout]);
  same(cues.onEvent(state, { type: "game_over", id: "over", data: {} }, 0), [cues.CUE.game]);
  same(cues.onEvent(state, { type: "game_over", id: "over-2", data: {} }, 0), []);
});

test("dart_landed and the following throw sound once", () => {
  const state = cues.freshState();
  same(cues.onEvent(state, dart(1, "T20", {}, "dart_landed"), 0), []);
  same(cues.onEvent(state, dart(1, "T20"), 0), []);
  same(cues.onEvent(state, dart(2, "T20", {}, "dart_landed"), 0), []);
  same(cues.onEvent(state, dart(2, "T20"), 0), []);
  same(cues.onEvent(state, dart(3, "T20", {}, "dart_landed"), 0), [cues.CUE.oneEighty]);
  same(cues.onEvent(state, dart(3, "T20"), 0), []);
});

test("a replayed commit sounds once", () => {
  const state = cues.freshState();
  same(cues.onEvent(state, dart(3, "T20", { visit_total: 180 }), 0), [cues.CUE.oneEighty]);
  same(cues.onEvent(state, dart(3, "T20", { visit_total: 180 }), 0), []);
});

test("visit_edited does not re-cheer", () => {
  const { state } = feed(["T20", "T20", "T20"]);
  const edited = {
    type: "visit_edited",
    data: {
      run_id: "r",
      player: "p",
      action: "correct",
      held: [{ score: "T20" }, { score: "T20" }, { score: "T20" }],
    },
  };
  same(cues.onEvent(state, edited, 0), []);
  same(cues.onEvent(state, dart(3, "T20", { visit_total: 180 }), 0), []);
});

test("removing a score does not cheer", () => {
  const { state } = feed(["T20", "T20", "T20"]);
  same(cues.onEvent(state, {
    type: "visit_edited",
    data: { run_id: "r", player: "p", action: "remove", held: [{ score: "T20" }, { score: "T20" }] },
  }, 0), []);
});

test("takeout and bus_reset let the next visit celebrate", () => {
  const pulled = cues.freshState();
  cues.onEvent(pulled, dart(3, "T20", { visit_total: 180 }), 0);
  same(cues.onEvent(pulled, { type: "takeout", data: { reason: "manual" } }, 0), []);
  same(cues.onEvent(pulled, dart(3, "T20", { visit_total: 180 }), 0), [cues.CUE.oneEighty]);

  const reset = cues.freshState();
  cues.onEvent(reset, dart(3, "T20", { visit_total: 180 }), 0);
  same(cues.onEvent(reset, { type: "bus_reset", data: {} }, 0), []);
  same(cues.onEvent(reset, dart(3, "T20", { visit_total: 180 }), 0), [cues.CUE.oneEighty]);
});

test("a remote turn stays quiet and a local turn plays", () => {
  const state = cues.freshState();
  same(cues.onEvent(state, { type: "turn", data: { remote: true, player: "opp" } }, 0), []);
  same(cues.onEvent(state, dart(1, "T20"), 0), []);
  same(cues.onEvent(state, dart(2, "T20"), 0), []);
  same(cues.onEvent(state, dart(3, "T20"), 0), []);
  same(cues.onEvent(state, { type: "turn", data: { remote: false, player: "p" } }, 0), []);
  same(cues.onEvent(state, dart(1, "T20"), 0), []);
  same(cues.onEvent(state, dart(2, "T20"), 0), []);
  same(cues.onEvent(state, dart(3, "T20"), 0), [cues.CUE.oneEighty]);
});

test("takeout does not clear a remote turn", () => {
  const state = cues.freshState();
  cues.onEvent(state, { type: "turn", data: { remote: true } }, 0);
  cues.onEvent(state, { type: "takeout", data: {} }, 0);
  same(cues.onEvent(state, dart(3, "T20", { visit_total: 180 }), 0), []);
});

test("a remote player's game won still plays here", () => {
  const state = cues.freshState();
  cues.onEvent(state, { type: "turn", data: { remote: true } }, 0);
  same(cues.onEvent(state, { type: "game_over", id: "over", data: {} }, 0), [cues.CUE.game]);
});

test("a leg that does not end the match applauds once", () => {
  const state = cues.freshState();
  same(cues.onEvent(state, { type: "leg_complete", id: "leg-1", data: {} }, 0), [cues.CUE.leg]);
  same(cues.onEvent(state, { type: "leg_complete", id: "leg-1", data: {} }, 0), []);
});

test("a match-winning landing skips the leg applause", () => {
  const state = cues.freshState();
  same(cues.onEvent(state, dart(1, "D20", { preview_success: true, preview_over: true }), 0), [cues.CUE.checkout]);
  same(cues.onEvent(state, { type: "leg_complete", id: "leg-9", data: {} }, 0), []);
  same(cues.onEvent(state, { type: "game_over", id: "over", data: {} }, 0), [cues.CUE.game]);
});

test("game start plays once per run and clears a remote latch", () => {
  const state = cues.freshState();
  cues.onEvent(state, { type: "turn", data: { remote: true } }, 0);
  same(cues.onEvent(state, { type: "game_start", id: "g", data: { run_id: "run-1" } }, 0), [cues.CUE.start]);
  assert(state.remote === false);
  same(cues.onEvent(state, { type: "game_start", id: "g", data: { run_id: "run-1" } }, 0), []);
  same(cues.onEvent(state, { type: "game_start", id: "g2", data: { run_id: "run-2" } }, 0), [cues.CUE.start]);
});

test("a tablet call ducks and a call for the pi alone does not", () => {
  assert(cues.CLIP_SECONDS === 0.55);
  const state = cues.freshState();
  cues.onEvent(state, { type: "call", data: { sinks: ["tablet"], clips: ["a", "b", "c", "d"] } }, 10);
  assert(Math.abs(state.duckUntil - (10 + 4 * 0.55)) < 1e-9);
  cues.onEvent(state, { type: "call", data: { sinks: ["pi"], clips: ["x", "x", "x", "x", "x", "x", "x", "x", "x", "x"] } }, 11);
  assert(Math.abs(state.duckUntil - (10 + 4 * 0.55)) < 1e-9);
  assert(cues.ducking(state, 12.0) === true);
  assert(cues.ducking(state, 12.3) === false);
  const pi = cues.freshState();
  cues.onEvent(pi, { type: "call", data: { sinks: ["pi"], clips: ["a", "b"] } }, 0);
  assert(cues.ducking(pi, 0.1) === false);
  const bare = cues.freshState();
  cues.onEvent(bare, { type: "call", data: { clips: ["a"] } }, 0);
  assert(bare.duckUntil === 0);
  const entry = { gain: 1, under_voiceover_db: -5 };
  const ducked = cues.cueGain(entry, state, 11, 0.4);
  assert(Math.abs(ducked - 0.4 * Math.pow(10, -5 / 20)) < 1e-9);
  assert(cues.cueGain(entry, state, 13, 0.4) === 0.4);
});

test("a call with replaces restarts the window", () => {
  const state = cues.freshState();
  cues.onEvent(state, { type: "call", data: { sinks: ["tablet"], clips: ["a", "b", "c", "d"] } }, 10);
  cues.onEvent(state, { type: "call", data: { sinks: ["tablet"], clips: ["z"], replaces: "cid-1" } }, 12.0);
  assert(Math.abs(state.duckUntil - (12 + 0.55)) < 1e-9);
  assert(cues.ducking(state, 12.4) === true);
  assert(cues.ducking(state, 12.6) === false);
});

test("a tablet call with no clips does not open a window", () => {
  const state = cues.freshState();
  cues.onEvent(state, { type: "call", data: { sinks: ["tablet"], clips: [] } }, 5);
  assert(state.duckUntil === 0);
});

test("every cue id the mapping can emit is in the manifest", () => {
  const manifest = JSON.parse(fs.readFileSync(path.join(here, "../ocd_sfx/vendor/sfx-kit/manifest.json"), "utf8"));
  for (const id of cues.CUE_IDS) {
    assert(manifest[id] && typeof manifest[id].file === "string", id);
    assert(typeof manifest[id].gain === "number", id);
    assert(manifest[id].sync && typeof manifest[id].sync.at === "number", id);
    assert(typeof manifest[id].under_voiceover_db === "number", id);
  }
});

test("the hit and miss ticks are in the manifest and quieter than the big moments", () => {
  const manifest = JSON.parse(fs.readFileSync(path.join(here, "../ocd_sfx/vendor/sfx-kit/manifest.json"), "utf8"));
  const levels = JSON.parse(fs.readFileSync(path.join(here, "../ocd_sfx/levels.json"), "utf8"));
  assert(manifest[cues.CUE.hit] && typeof manifest[cues.CUE.hit].file === "string", "hit");
  assert(manifest[cues.CUE.miss] && typeof manifest[cues.CUE.miss].file === "string", "miss");
  const played = (id) => levels.sounds[id].loudness_lufs + 20 * Math.log10(levels.sounds[id].gain);
  for (const id of cues.CUE_IDS) {
    if (id === cues.CUE.hit || id === cues.CUE.miss) continue;
    assert(played(id) > played(cues.CUE.hit), id);
    assert(played(id) > played(cues.CUE.miss), id);
  }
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
