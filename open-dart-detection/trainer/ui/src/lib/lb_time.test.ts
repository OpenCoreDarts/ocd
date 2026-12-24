import { test } from 'node:test'
import assert from 'node:assert/strict'
import { tsMs, inWindow } from './lb_x01.ts'

// Week / Month / Year showed nothing on Group and Global — central's rows carry ISO text,
// and the page compared that text with a number of seconds (always false).
const T = Date.UTC(2026, 10, 22, 12, 0, 0)

test('every form a row time arrives in reads as the same moment', () => {
  assert.equal(tsMs('2026-11-22T12:00:00.000000Z'), T)        // central
  assert.equal(tsMs('2026-11-22T12:00:00'), T)                // an old central: bare ISO is UTC, not local
  assert.equal(tsMs(String(T / 1000)), T)                     // this board: epoch seconds as digits
  assert.equal(tsMs(T / 1000), T)
  assert.equal(tsMs(T), T)                                    // already milliseconds
  assert.equal(tsMs(''), 0)
  assert.equal(tsMs(undefined), 0)
})

test('a time window keeps central rows and local rows alike, and ranks them again', () => {
  const rows = [
    { player: 'ann', ts: '2026-11-22T11:00:00.000000Z' },
    { player: 'bob', ts: '2026-10-01T11:00:00.000000Z' },
    { player: 'cam', ts: String(T / 1000 - 60) },
    { player: 'dan' },
  ]
  const cut = Date.UTC(2026, 10, 16) / 1000                     // the week's Monday, in seconds
  assert.deepEqual(inWindow(rows, cut).map(e => [e.player, e.rank]), [['ann', 1], ['cam', 2]])
})

test('no window keeps every row as it came', () => {
  const rows = [{ player: 'ann', ts: 'x' }]
  assert.equal(inWindow(rows, 0), rows)
})
