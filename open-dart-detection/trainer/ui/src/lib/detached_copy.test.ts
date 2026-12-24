import { test } from 'node:test'
import assert from 'node:assert/strict'
import { NO_STATS_SERVER, idLine, ladderEmptyText, restoreFailureText } from './detached_copy.ts'

test('a board with no stats server says so on an empty ladder', () => {
  assert.equal(ladderEmptyText(true), 'This board has no stats server.')
  assert.equal(ladderEmptyText(true), NO_STATS_SERVER)
  assert.equal(ladderEmptyText(false), 'no matches yet — play 501 H2H!')
})

test('the ID line is the check alone when the board has no stats server', () => {
  assert.equal(idLine(true, false), '🔑 ID ✓')
  assert.equal(idLine(true, true), '🔑 ID ✓')
  assert.equal(idLine(false, false), '🔑 ID ✓ · no central stats yet')
  assert.equal(idLine(false, true), '🔑 ID ✓ · stats from all your boards')
})

test('a restore 409 shows the server detail', () => {
  assert.equal(restoreFailureText(409, NO_STATS_SERVER), 'This board has no stats server.')
  assert.equal(restoreFailureText(502, 'central restore failed'), 'Restore failed — try again later')
  assert.equal(restoreFailureText(409, ''), 'Restore failed — try again later')
  assert.equal(restoreFailureText(0, undefined), 'Restore failed — try again later')
})
