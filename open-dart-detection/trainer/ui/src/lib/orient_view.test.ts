import { test } from 'node:test'
import assert from 'node:assert/strict'
import { orientStatus, tappedFields } from './orient_view.ts'

test('a tap says how many fields clockwise from the top it lies', () => {
  const at = (deg: number, r = 0.8) => tappedFields(
    100 + 100 * r * Math.sin(deg * Math.PI / 180), 100 - 100 * r * Math.cos(deg * Math.PI / 180), 200)
  assert.equal(at(0), 0)
  assert.equal(at(18), 1)
  assert.equal(at(90), 5)
  assert.equal(at(180), 10)
  assert.equal(at(342), 19)
  assert.equal(at(8.9), 0)            // anywhere in the field counts
  assert.equal(at(9.1), 1)
  assert.equal(at(351.1), 0)
  assert.equal(at(90, 0.1), null)     // the bull has no direction
})

test('where both ways agree there is little left to check', () => {
  const s = orientStatus({ k: 3, from: 'both', sure: true }, 3)
  assert.equal(s.tone, 'ok')
  assert.equal(s.line, '✓ The board found the 20')
  assert.equal(s.note, 'The numbers around the board and your last calibration say the same.')
})

test('the numbers alone are enough on a new board', () => {
  const s = orientStatus({ k: 3, from: 'numbers', sure: true }, 3)
  assert.equal(s.tone, 'ok')
  assert.equal(s.note, 'It read the numbers around the board.')
})

test('numbers and last time disagree: the page says so', () => {
  const s = orientStatus({ k: 3, from: 'numbers', sure: false, before: 5 }, 3)
  assert.equal(s.tone, 'warn')
  assert.equal(s.line, 'Is the 20 at the top?')
  assert.equal(s.note, 'The numbers say so, but it was somewhere else at your last calibration. '
    + 'That is fine if you turned the board or this camera since then.')
})

test('only last time is known: a question, not a promise', () => {
  const s = orientStatus({ k: 3, from: 'before', sure: false }, 3)
  assert.equal(s.tone, '')
  assert.equal(s.line, 'Is the 20 at the top?')
  assert.equal(s.note, 'It was there at your last calibration. The numbers could not be read this time.')
})

test('nothing known: tap the 20', () => {
  for (const s of [orientStatus(undefined, 0), orientStatus(undefined, 7)]) {
    assert.equal(s.line, 'Tap the 20 in the picture')
    assert.equal(s.note, 'The board could not find it by itself this time.')
    assert.equal(s.back, null)
  }
})

test('turned away from what the board read: it says so and offers the way back', () => {
  for (const from of ['both', 'numbers'] as const) {
    const s = orientStatus({ k: 3, from, sure: true }, 4)
    assert.equal(s.tone, 'warn')
    assert.equal(s.line, 'The numbers say something else')
    assert.equal(s.note, 'The board read the 20 in another place. Look for the printed 20: is it really at the top now?')
    assert.equal(s.back, 3)
  }
  // last time's place is no reading: turning away from it is what the page asked for
  const s = orientStatus({ k: 3, from: 'before', sure: false }, 4)
  assert.deepEqual([s.tone, s.line, s.back], ['', 'Is the 20 at the top?', null])
  assert.equal(s.note, 'You turned it. The numbers could not be read this time.')
})
