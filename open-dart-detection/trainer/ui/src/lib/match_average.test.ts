import { test } from 'node:test'
import assert from 'node:assert/strict'
import { matchAverageLine } from './match_average.ts'

test('ten legs or more name the average and the window', () => {
  assert.equal(
    matchAverageLine({ avg_x100: 5230, legs: 30, min_legs: 10, ranked: true }),
    '501 match average 52.3 · last 30 legs',
  )
})

test('fewer legs say so far and how many of the minimum', () => {
  assert.equal(
    matchAverageLine({ avg_x100: 5230, legs: 6, min_legs: 10, ranked: false }),
    '501 match average 52.3 so far · 6 of 10 legs',
  )
  assert.equal(
    matchAverageLine({ avg_x100: 5230, legs: 1, min_legs: 10, ranked: false }),
    '501 match average 52.3 so far · 1 of 10 legs',
  )
})

test('the figure is one decimal, half up from the integer', () => {
  assert.equal(
    matchAverageLine({ avg_x100: 5235, legs: 30, min_legs: 10, ranked: true }),
    '501 match average 52.4 · last 30 legs',
  )
  assert.equal(
    matchAverageLine({ avg_x100: 5234, legs: 30, min_legs: 10, ranked: true }),
    '501 match average 52.3 · last 30 legs',
  )
  assert.equal(
    matchAverageLine({ avg_x100: 5200, legs: 30, min_legs: 10, ranked: true }),
    '501 match average 52.0 · last 30 legs',
  )
})

test('a missing or unexpected answer is no line', () => {
  assert.equal(matchAverageLine(null), '')
  assert.equal(matchAverageLine(undefined), '')
  assert.equal(matchAverageLine('52.3'), '')
  assert.equal(matchAverageLine({ avg_x100: 5230, legs: 30, min_legs: 10 }), '')
  assert.equal(matchAverageLine({ avg_x100: 52.3, legs: 30, min_legs: 10, ranked: true }), '')
  assert.equal(matchAverageLine({ avg_x100: -1, legs: 30, min_legs: 10, ranked: true }), '')
  assert.equal(matchAverageLine({ avg_x100: 5230, legs: 0, min_legs: 10, ranked: true }), '')
  assert.equal(matchAverageLine({ avg_x100: 5230, legs: 30, min_legs: 0, ranked: true }), '')
  assert.equal(matchAverageLine({ avg_x100: Number.NaN, legs: 30, min_legs: 10, ranked: true }), '')
})
