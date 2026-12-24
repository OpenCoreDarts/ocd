import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ratingLine, ratingSettled } from './rating_line.ts'

test('a rating that is not counted yet says so', () => {
  assert.equal(ratingLine({ ranked: true, elo_status: 'pending', elo_reason: 'darts_on_record' }, false),
    'Rating: waiting for confirmation')
  assert.equal(ratingLine({ ranked: true, elo_status: 'rejected', elo_reason: 'untrusted_rig' }, false),
    'Rating: not counted — this board is not trusted for ratings yet')
  assert.equal(ratingLine({ ranked: true, elo_status: 'local' }, false), 'Ranked on this board')
  assert.equal(ratingLine({ ranked: true, elo_status: 'unconfirmed' }, false), 'Rating: not confirmed by the server')
})

test('a counted rating shows its numbers, not a line', () => {
  assert.equal(ratingLine({ ranked: true, elo_status: 'counted', elo: { a: { before: 1500, after: 1516 } } }, false), null)
})

test('a board from before the read-back keeps today\'s words', () => {
  assert.equal(ratingLine({ ranked: true }, false), 'Elo: syncing…')
  assert.equal(ratingLine({ ranked: true }, true), 'Elo: not synced yet — it lands once this board reaches the server')
})

test('an unknown reason still says not counted, plainly', () => {
  assert.equal(ratingLine({ ranked: true, elo_status: 'rejected', elo_reason: 'something_new' }, false), 'Rating: not counted')
})

test('polling stops once the rating is settled', () => {
  assert.equal(ratingSettled({ ranked: true, elo_status: 'pending' }), false)
  assert.equal(ratingSettled({ ranked: true }), false)
  for (const s of ['counted', 'rejected', 'local', 'unconfirmed']) assert.equal(ratingSettled({ ranked: true, elo_status: s }), true)
  assert.equal(ratingSettled({ ranked: true, elo: { a: { before: 1, after: 2 } } }), true)
})
