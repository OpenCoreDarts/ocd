import { test } from "node:test";
import assert from "node:assert/strict";
import { createThrowerCam } from "./thrower_cam.ts";

test("the thrower's camera until their first dart, then not; nothing without a camera visit", () => {
  const g = createThrowerCam();
  assert.equal(g.wanted(), false);                 // nothing seen yet
  g.onVisit("0:0", 0);
  assert.equal(g.wanted(), true);
  assert.equal(g.wanted(1), false);                // a close-up that outran the record
  g.onVisit("0:0", 1);
  assert.equal(g.wanted(), false);                 // the first dart is in
  g.onVisit("1:0", 0);
  assert.equal(g.wanted(), true);                  // the next thrower's visit
  g.onVisit(null, 0);
  assert.equal(g.wanted(), false);                 // the bull-off, my own turn, no match
});

test("a tap holds until the next visit; a first dart taken back is the same visit", () => {
  const g = createThrowerCam();
  g.onVisit("0:0", 0);
  g.dismiss();
  assert.equal(g.wanted(), false);
  g.onVisit("0:0", 1);
  g.onVisit("0:0", 0);                             // the dart was taken back
  assert.equal(g.wanted(), false);
  g.onVisit("1:0", 0);
  assert.equal(g.wanted(), true);                  // their next visit
  g.dismiss();
  g.restore();
  assert.equal(g.wanted(), true);                  // the watch page's tap toggles back
  g.onVisit(null, 0);
  g.dismiss();                                     // nothing to tap away
  g.onVisit("0:1", 0);
  assert.equal(g.wanted(), true);
});
