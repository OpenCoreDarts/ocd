import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createPress } from './press.ts'

/** A clock and timers the test moves by hand. */
function rig() {
  let t = 0
  const timers: { at: number; fn: () => void; id: number }[] = []
  let ids = 0
  const p = createPress({
    now: () => t,
    setTimer: (fn, ms) => { const id = ++ids; timers.push({ at: t + ms, fn, id }); return id },
    clearTimer: (id) => { const i = timers.findIndex((x) => x.id === id); if (i >= 0) timers.splice(i, 1) },
  })
  const advance = (ms: number) => {
    const end = t + ms
    for (;;) {
      timers.sort((a, b) => a.at - b.at)
      const next = timers[0]
      if (!next || next.at > end) break
      timers.shift(); t = next.at; next.fn()
    }
    t = end
  }
  return { p, advance }
}
function btn() {
  const attrs = new Map<string, string>()
  return {
    setAttribute: (k: string, v: string) => { attrs.set(k, v) },
    removeAttribute: (k: string) => { attrs.delete(k) },
    getAttribute: (k: string) => attrs.get(k) ?? null,
    busy: () => attrs.get('aria-busy') === 'true',
  }
}

test('a press shows at once and stays long enough to be seen, even when nothing is asked', () => {
  const { p, advance } = rig(); const b = btn()
  assert.equal(p.press(b), true)
  assert.equal(b.busy(), true)
  advance(249); assert.equal(b.busy(), true)
  advance(1); assert.equal(b.busy(), false)
})

test('it stays while the board is asked to change something, and goes when the answer is in', () => {
  const { p, advance } = rig(); const b = btn()
  p.press(b); const w = p.begin()
  advance(2000); assert.equal(b.busy(), true)
  p.end(w)
  advance(119); assert.equal(b.busy(), true)       // a chained call may follow at once
  advance(1); assert.equal(b.busy(), false)
})

test('two calls in a row keep it up without a flicker between them', () => {
  const { p, advance } = rig(); const b = btn()
  p.press(b); const w = p.begin(); advance(300); p.end(w)
  advance(50); const w2 = p.begin()                // the follow-up call
  advance(500); assert.equal(b.busy(), true)
  p.end(w2); advance(120); assert.equal(b.busy(), false)
})

test('a fast answer still shows the press for its minimum time', () => {
  const { p, advance } = rig(); const b = btn()
  p.press(b); const w = p.begin(); advance(20); p.end(w)
  advance(120); assert.equal(b.busy(), true)       // settled, but only 140 ms shown
  advance(110); assert.equal(b.busy(), false)
})

test('a second press of a button whose request is under way is swallowed', () => {
  const { p } = rig(); const b = btn()
  assert.equal(p.press(b), true)
  p.begin()
  assert.equal(p.press(b), false)
})

test('quick repeated presses with nothing under way all count (a stepper, a keypad)', () => {
  const { p, advance } = rig(); const b = btn()
  assert.equal(p.press(b), true)
  advance(60)
  assert.equal(p.press(b), true)
  advance(60)
  assert.equal(p.press(b), true)
  assert.equal(b.busy(), true)
  advance(250); assert.equal(b.busy(), false)      // measured from the LAST press
})

test('a request that never answers cannot leave a dead button', () => {
  const { p, advance } = rig(); const b = btn()
  p.press(b); p.begin()
  advance(7999); assert.equal(b.busy(), true)
  advance(1); assert.equal(b.busy(), false)
  assert.equal(p.press(b), true)                   // and it takes presses again
})

test('changing the pane lets go of every button', () => {
  const { p } = rig(); const a = btn(), b = btn()
  p.press(a); p.press(b); p.begin()
  p.sweep()
  assert.equal(a.busy() || b.busy(), false)
})

test('a button that is switched off is not marked', () => {
  const { p } = rig(); const b = btn()
  b.setAttribute('aria-disabled', 'true')
  assert.equal(p.press(b), true)                   // not swallowed here: its own handler decides
  assert.equal(b.busy(), false)
})

test('a write belongs to the last press: another button pressed meanwhile still counts', () => {
  // Players: Add posts, ✕ is pressed while that post is under way
  const { p } = rig(); const add = btn(), close = btn()
  assert.equal(p.press(add), true)
  p.begin()                                        // Add's post
  assert.equal(p.press(close), true)
  assert.equal(p.press(close), true)               // ✕ started no write: it is never swallowed
  assert.equal(p.press(add), false)                // Add's own post is still under way
})

test('a button is let go when its own write is in, whatever else is still posting', () => {
  const { p, advance } = rig(); const add = btn(), close = btn()
  p.press(add); const w = p.begin()
  p.press(close); advance(250)
  assert.equal(close.busy(), false)                // its minimum shown, nothing of its own pending
  p.press(add)                                     // swallowed: not a new press
  advance(1000); p.end(w)
  advance(120); assert.equal(add.busy(), false)
})

test('the next visit\'s close counts while the second add is still posting (the Players case)', () => {
  // Before: ✕ of visit 1 was held by Add's post, the second Add began before it settled, and
  // ✕ of visit 2 was swallowed — the Players screen stayed over the start screen.
  const { p, advance } = rig(); const chip = btn(), add = btn(), close = btn()
  p.press(chip); advance(300)
  p.press(add); const w1 = p.begin(); p.press(close)          // visit 1: Add, then ✕ at once
  advance(100); p.press(chip); advance(100); p.end(w1)
  advance(20)                                                 // inside the old settle window
  assert.equal(p.press(add), true); const w2 = p.begin()      // visit 2: Add, slow again
  assert.equal(p.press(close), true)                          // ✕ closes
  assert.equal(p.press(add), false)                           // a double tap on Add still posts once
  p.end(w2)
})

test('a write with no press behind it (a poll, a timer) holds no button', () => {
  const { p, advance } = rig(); const b = btn()
  p.press(b); advance(300)                         // b let go
  const w = p.begin()
  assert.equal(p.press(b), true)                   // a fresh press, nothing of its own pending
  p.end(w)
  advance(250); assert.equal(b.busy(), false)
})
