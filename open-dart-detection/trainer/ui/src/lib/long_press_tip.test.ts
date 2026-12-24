import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createLongPress, placeTip, HOLD_MS, MOVE_CANCEL_PX, SHOW_MS, SUPPRESS_MS } from './long_press_tip.ts'
import { MODE_TIP, modeTip } from './mode_tips.ts'
import { MODE_DESC } from './labels.ts'
import { GROUPS } from './home_model.ts'
import { PRIMARY_SHELF, SECONDARY_SHELF, PARTY_SHELF } from './play_lineup.ts'

/** A fake clock: timers run when `advance` passes them. */
function rig() {
  let t = 0
  let seq = 0
  const timers = new Map<number, { at: number; fn: () => void }>()
  const events: string[] = []
  const lp = createLongPress<string>({
    now: () => t,
    setTimer: (fn, ms) => { const id = ++seq; timers.set(id, { at: t + ms, fn }); return id },
    clearTimer: id => { timers.delete(id as number) },
    show: el => events.push('show:' + el),
    hide: () => events.push('hide'),
  })
  const advance = (ms: number) => {
    const end = t + ms
    for (;;) {
      const next = [...timers.entries()].filter(([, v]) => v.at <= end).sort((a, b) => a[1].at - b[1].at)[0]
      if (!next) break
      t = next[1].at
      timers.delete(next[0])
      next[1].fn()
    }
    t = end
  }
  return { lp, events, advance }
}

test('a short tap shows nothing and its click goes through', () => {
  const { lp, events, advance } = rig()
  lp.down('repeat', 100, 100, 1)
  advance(HOLD_MS - 1)
  lp.up(1)
  assert.equal(lp.click('repeat'), false)
  advance(SHOW_MS)
  assert.deepEqual(events, [])
})

test('a hold shows the tip and swallows the release click', () => {
  const { lp, events, advance } = rig()
  lp.down('bounce', 100, 100, 1)
  advance(HOLD_MS)
  assert.deepEqual(events, ['show:bounce'])
  assert.equal(lp.shown, true)
  lp.up(1)
  assert.equal(lp.click('bounce'), true)
  // swallowed once; a later real tap counts again
  lp.down('bounce', 100, 100, 2)
  lp.up(2)
  assert.equal(lp.click('bounce'), false)
})

test('a click on another element after a hold is not swallowed, and the window closes', () => {
  const { lp, advance } = rig()
  lp.down('a', 0, 0, 1)
  advance(HOLD_MS)
  lp.up(1)
  assert.equal(lp.click('b'), false)
  advance(SUPPRESS_MS + 1)
  assert.equal(lp.click('a'), false)
})

test('moving 10 px cancels the hold, so scrolling a list never opens a tip', () => {
  const { lp, events, advance } = rig()
  lp.down('tile', 100, 100, 1)
  lp.move(100, 100 + MOVE_CANCEL_PX - 1, 1)
  lp.move(100, 100 + MOVE_CANCEL_PX, 1)
  advance(HOLD_MS * 2)
  lp.up(1)
  assert.deepEqual(events, [])
  assert.equal(lp.click('tile'), false)
})

test('the tip closes on the next touch anywhere, on Escape, and on its own after a while', () => {
  const r1 = rig()
  r1.lp.down('x', 0, 0, 1); r1.advance(HOLD_MS); r1.lp.up(1)
  r1.lp.down(null, 300, 300, 2)
  assert.deepEqual(r1.events, ['show:x', 'hide'])

  const r2 = rig()
  r2.lp.down('x', 0, 0, 1); r2.advance(HOLD_MS); r2.lp.up(1)
  r2.lp.dismiss()
  assert.deepEqual(r2.events, ['show:x', 'hide'])

  const r3 = rig()
  r3.lp.down('x', 0, 0, 1); r3.advance(HOLD_MS); r3.lp.up(1)
  r3.advance(SHOW_MS - 1)
  assert.equal(r3.lp.shown, true)
  r3.advance(1)
  assert.deepEqual(r3.events, ['show:x', 'hide'])
})

test('a second finger does not move the first finger\'s hold', () => {
  const { lp, events, advance } = rig()
  lp.down('x', 0, 0, 1)
  lp.move(200, 200, 7)
  advance(HOLD_MS)
  assert.deepEqual(events, ['show:x'])
})

test('the popover stays inside the viewport: above, flipped below, clamped left and right', () => {
  const view = { width: 360, height: 640 }
  const tip = { width: 200, height: 60 }
  const mid = placeTip({ left: 140, top: 300, width: 80, height: 40 }, tip, view)
  assert.deepEqual(mid, { left: 80, top: 232, below: false })
  const top = placeTip({ left: 140, top: 20, width: 80, height: 40 }, tip, view)
  assert.equal(top.below, true)
  assert.equal(top.top, 68)
  assert.equal(placeTip({ left: 0, top: 300, width: 40, height: 40 }, tip, view).left, 8)
  assert.equal(placeTip({ left: 330, top: 300, width: 30, height: 40 }, tip, view).left, 152)
  // wider than the screen: pinned to the left pad
  assert.equal(placeTip({ left: 100, top: 300, width: 40, height: 40 }, { width: 400, height: 60 }, view).left, 8)
  // no room above or below: kept on screen
  const tall = placeTip({ left: 100, top: 5, width: 40, height: 620 }, tip, view)
  assert.ok(tall.top >= 8 && tall.top + 60 <= 640 - 8)
})

test('every pickable mode has its own quick info, not the tile subtitle', () => {
  const modes = new Set<string>([
    ...GROUPS.flatMap(g => g.modes),
    ...[...PRIMARY_SHELF, ...SECONDARY_SHELF, ...PARTY_SHELF].map(t => t.mode),
    ...Object.keys(MODE_DESC),
  ])
  for (const m of modes) {
    const tip = modeTip(m)
    assert.ok(tip.length >= 40, `${m}: quick info missing or too short`)
    assert.notEqual(tip, MODE_DESC[m], `${m}: repeats the subtitle`)
    assert.ok(tip.split(/(?<=[.!?])\s/).length <= 2, `${m}: more than two sentences`)
  }
  assert.equal(modeTip('no_such_mode'), '')
  assert.ok(Object.keys(MODE_TIP).includes('beat_score') && Object.keys(MODE_TIP).includes('scram'))
})
