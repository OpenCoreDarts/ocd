/**
 * Renew is its own action: its own title, its own button, its own
 * result line — never the words of adding a new guest. Repo runner: node --experimental-strip-types --test.
 */
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { RENEW_BUTTON, renewTitle, renewedLine, wrongPersonLine } from './renew.ts'

test('Renew says whose pass it renews, never "a guest"', () => {
  assert.equal(renewTitle('tester'), '🔄 Renew tester’s pass')
  assert.equal(renewedLine('tester'), '✓ tester’s pass renewed')
  assert.equal(RENEW_BUTTON, 'Renew')
  for (const s of [renewTitle('tester'), renewedLine('tester'), RENEW_BUTTON]) {
    assert.doesNotMatch(s, /guest|add/i)
  }
})

test('another Player ID on a Renew code is told plainly on the board', () => {
  assert.equal(wrongPersonLine('tester'), 'That was a different Player ID than tester’s.')
})
