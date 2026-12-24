import { test } from 'node:test'
import assert from 'node:assert/strict'
import { sessionLine } from './session_line.ts'

test('the session line follows the subtitle, as the board wrote it, never on the hosted page', () => {
  assert.equal(sessionLine({ text: 'session 34 min · 186 darts' }, false), ' · session 34 min · 186 darts')
  assert.equal(sessionLine({ text: 'session 34 min · 186 darts' }, true), '')
  assert.equal(sessionLine(null, false), '')
  assert.equal(sessionLine({}, false), '')
})
