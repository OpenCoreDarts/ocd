import { test } from 'node:test'
import assert from 'node:assert/strict'
import { BULL_PULL_KEY_DELAY_MS, bullPullKeyDue } from './bull_pull_key.ts'

// The 🖐 Pulled key is a manual pull: it photographs the board as EMPTY, unchecked. Shown the
// moment the bull dart lands, it invites a tap with the dart still in,
// so it waits until an automatic pull would long have happened.

test('no key in the first seconds after the dart is in', () => {
  const a = bullPullKeyDue(true, null, 1000)
  assert.equal(a.show, false)
  assert.equal(a.since, 1000)
  assert.equal(a.wakeInMs, BULL_PULL_KEY_DELAY_MS)
  const b = bullPullKeyDue(true, a.since, 1000 + BULL_PULL_KEY_DELAY_MS - 1)
  assert.equal(b.show, false)
  assert.equal(b.wakeInMs, 1)
})

test('the key once the board has waited long enough for a pull it did not see', () => {
  const r = bullPullKeyDue(true, 1000, 1000 + BULL_PULL_KEY_DELAY_MS)
  assert.equal(r.show, true)
  assert.equal(r.wakeInMs, null)
})

test('the clock starts again for the next wait', () => {
  const off = bullPullKeyDue(false, 1000, 50_000)
  assert.deepEqual(off, { show: false, since: null, wakeInMs: null })
  assert.equal(bullPullKeyDue(true, off.since, 60_000).show, false)
})

test('a few seconds is long enough for an automatic pull and short enough for a way out', () => {
  // the good bull-off pulls were seen ~5 s after the dart
  assert.ok(BULL_PULL_KEY_DELAY_MS >= 6000 && BULL_PULL_KEY_DELAY_MS <= 15000)
})
