import { test } from 'node:test'
import assert from 'node:assert/strict'
import { LAN_POLL_MS, RELAY_POLL_MS, pollFloorMs } from './poll_cadence.ts'

test('the LAN cadence is untouched', () => {
  assert.equal(LAN_POLL_MS, 400)
  assert.equal(pollFloorMs(false), 400)
})

test('hosted polls on a slower floor', () => {
  assert.equal(pollFloorMs(true), RELAY_POLL_MS)
  assert.ok(RELAY_POLL_MS >= 1500, 'hosted floor must be at least 1.5s')
})

test('the hosted floor stays under relay_boot’s 5s safety re-read', () => {
  // If the floor ever overtook the safety interval the floor would stop being a
  // floor — the safety timer would be the only thing keeping the tab alive.
  assert.ok(RELAY_POLL_MS < 5000)
})

test('hosted is strictly slower than LAN', () => {
  assert.ok(pollFloorMs(true) > pollFloorMs(false))
})
