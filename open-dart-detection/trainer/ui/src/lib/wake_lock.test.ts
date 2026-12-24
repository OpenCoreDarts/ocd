import { test } from 'node:test'
import assert from 'node:assert/strict'
import { AWAKE_AFTER_GAME_OVER_MS, createAwakeRule, createWakeLock } from './wake_lock.ts'

function rig(visible = true) {
  const log: string[] = []
  const listeners: Record<string, () => void> = {}
  let releaseCb: (() => void) | null = null
  const doc = { visibilityState: visible ? 'visible' : 'hidden',
    addEventListener: (ev: string, fn: () => void) => { listeners[ev] = fn } }
  const nav = { wakeLock: { request: async () => {
    log.push('request')
    return { release: async () => { log.push('release') },
      addEventListener: (_: 'release', fn: () => void) => { releaseCb = fn } }
  } } }
  const tick = () => new Promise((r) => setTimeout(r, 0))
  return { log, doc, nav, listeners, tick, systemRelease: () => releaseCb?.() }
}

test('a game on the board holds the screen on; no game lets it go', async () => {
  const r = rig()
  const w = createWakeLock(r.nav, r.doc)
  w.want(true); await r.tick()
  assert.equal(w.held(), true)
  w.want(true); await r.tick()                     // every status envelope says it again
  assert.deepEqual(r.log, ['request'])
  w.want(false); await r.tick()
  assert.deepEqual(r.log, ['request', 'release'])
  assert.equal(w.held(), false)
})

test('the browser drops the lock when the page is hidden; it is asked for again on return', async () => {
  const r = rig()
  const w = createWakeLock(r.nav, r.doc)
  w.want(true); await r.tick()
  r.doc.visibilityState = 'hidden'; r.systemRelease()
  assert.equal(w.held(), false)
  r.doc.visibilityState = 'visible'; r.listeners.visibilitychange!(); await r.tick()
  assert.equal(w.held(), true)
  assert.deepEqual(r.log, ['request', 'request'])
})

test('no wake lock API (the board\'s own http page): nothing happens, nothing throws', async () => {
  const r = rig()
  const w = createWakeLock({}, r.doc)
  w.want(true); await r.tick()
  assert.equal(w.held(), false)
  createWakeLock(undefined, undefined).want(true)
})

test('a refused request (battery saver) is not fatal and is retried on the next envelope', async () => {
  const r = rig()
  let fail = true
  const nav = { wakeLock: { request: async () => { if (fail) throw new Error('NotAllowedError'); return r.nav.wakeLock.request() } } }
  const w = createWakeLock(nav, r.doc)
  w.want(true); await r.tick()
  assert.equal(w.held(), false)
  fail = false
  w.want(true); await r.tick()
  assert.equal(w.held(), true)
})

test('a finished game keeps the screen on for five minutes, then lets the tablet sleep', () => {
  let t = 0
  const awake = createAwakeRule(() => t)
  assert.equal(awake({ state: null }), false)                               // no game: sleep
  assert.equal(awake({ state: { game: 'match501', is_over: false } }), true)
  t = 60 * 60 * 1000
  assert.equal(awake({ state: { game: 'match501', is_over: false } }), true, 'a long game never sleeps')
  assert.equal(awake({ state: { game: 'match501', is_over: true } }), true)  // the recap
  t += AWAKE_AFTER_GAME_OVER_MS - 1
  assert.equal(awake({ state: { game: 'match501', is_over: true } }), true)
  t += 2
  assert.equal(awake({ state: { game: 'match501', is_over: true } }), false, 'left at the board: dark')
  // the next game starts: awake again, and its own ending gets its own five minutes
  assert.equal(awake({ state: { game: 'count_up', is_over: false } }), true)
  assert.equal(awake({ state: { game: 'count_up', is_over: true } }), true)
})

test('a seated online match holds the screen while it waits for the opponent', () => {
  const awake = createAwakeRule(() => 0)
  assert.equal(awake({ state: { game: null }, online: { bound: true } }), true)
  assert.equal(awake({ state: { game: null }, online: { bound: false } }), false)
})
