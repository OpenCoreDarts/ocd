import { test } from 'node:test'
import assert from 'node:assert/strict'
import { isX01DartsBoard, x01AvgCells, X01_AVG_HEAD } from './lb_x01.ts'

test('the X01 darts-to-finish boards get the average columns, Highest Finish and Elo do not', () => {
  assert.equal(isX01DartsBoard('x01'), true)
  assert.equal(isX01DartsBoard('x01_301'), true)
  assert.equal(isX01DartsBoard('x01_170_so'), true)
  assert.equal(isX01DartsBoard('x01_finish'), false)
  assert.equal(isX01DartsBoard('match501'), false)
  assert.equal(isX01DartsBoard('count_up'), false)
})

test('a row with averages shows them to one decimal, in the order of the header', () => {
  assert.deepEqual(X01_AVG_HEAD, ['Ø', 'first 9', 'to 170'])
  assert.deepEqual(x01AvgCells({ avg: 100.2, first9: 120, avg_to_170: 110.5 }), ['100.2', '120.0', '110.5'])
})

test('an old row, or a missing number, is a dash and never a 0', () => {
  assert.deepEqual(x01AvgCells(undefined), ['—', '—', '—'])
  assert.deepEqual(x01AvgCells({ avg: 167 }), ['167.0', '—', '—'])
  assert.deepEqual(x01AvgCells({ avg: 0, first9: 'x', avg_to_170: null }), ['—', '—', '—'])
})

// the recent list showed the three best runs, never today's — the sort
// subtracted timestamp strings (ISO from central, epoch digits from a local board) and got NaN.
import { recentFirst, tsMs } from './lb_x01.ts'

test('a row time is read from epoch seconds, epoch digits as text, and ISO text', () => {
  assert.equal(tsMs(1795129761), 1795129761000)
  assert.equal(tsMs('1795129761'), 1795129761000)
  assert.equal(tsMs('2026-11-19T23:09:21.444576Z'), Date.parse('2026-11-19T23:09:21.444Z'))
  assert.equal(tsMs(null), 0)
  assert.equal(tsMs('soon'), 0)
})

test('your recent runs are the newest, whatever form their time came in', () => {
  const rows = [
    { metric: 26, ts: '2026-08-12T10:00:00Z' },        // the best run, months old
    { metric: 29, ts: '2026-09-08T10:00:00Z' },
    { metric: 36, ts: '2026-11-19T23:09:21Z' },        // today's
    { metric: 51, ts: '2026-11-19T16:10:44Z' },
  ]
  assert.deepEqual(recentFirst(rows, 3).map(r => r.metric), [36, 51, 29])
  const local = [{ metric: 26, ts: '1786000000' }, { metric: 36, ts: '1795129761' }]
  assert.deepEqual(recentFirst(local, 3).map(r => r.metric), [36, 26])
})

test('the 180s board is a count, not a darts board: no average columns', () => {
  // Ø / First 9 / To 170 stood empty on the 180s list, its
  // count was titled "darts", and the columns squeezed the name to one letter.
  assert.equal(isX01DartsBoard('x01_180'), false)
  assert.equal(isX01DartsBoard('x01_501_do'), true)
})
