import { test } from 'node:test'
import assert from 'node:assert/strict'
import { PERIODS, isPeriod, periodBounds, periodNote, windowQuery } from './stats_period.ts'

const at = (y: number, m: number, d: number, h = 12) => new Date(y, m - 1, d, h)
const sec = (dt: Date) => dt.getTime() / 1000

test('the week starts on Monday and is compared with the week before', () => {
  const b = periodBounds('week', at(2026, 11, 25))          // a Wednesday
  assert.equal(b.since, sec(at(2026, 11, 23, 0)))
  assert.equal(b.prevSince, sec(at(2026, 11, 16, 0)))
  const sun = periodBounds('week', at(2026, 11, 29))        // Sunday still belongs to that week
  assert.equal(sun.since, sec(at(2026, 11, 23, 0)))
})

test('the month and the year are calendar ones, against the one before', () => {
  const m = periodBounds('month', at(2026, 1, 15))
  assert.equal(m.since, sec(at(2026, 1, 1, 0)))
  assert.equal(m.prevSince, sec(at(2025, 12, 1, 0)))
  const y = periodBounds('year', at(2026, 11, 25))
  assert.equal(y.since, sec(at(2026, 1, 1, 0)))
  assert.equal(y.prevSince, sec(at(2025, 1, 1, 0)))
})

test('the request carries a count or a time range, never both', () => {
  assert.equal(windowQuery(10, at(2026, 11, 25)), '&window=10')
  const q = windowQuery('month', at(2026, 11, 25))
  assert.equal(q, '&since=' + sec(at(2026, 11, 1, 0)) + '&prev_since=' + sec(at(2026, 10, 1, 0)))
})

test('the three periods, and what is one', () => {
  assert.deepEqual(PERIODS.map(p => p.key), ['week', 'month', 'year'])
  assert.deepEqual(PERIODS.map(p => p.label), ['Week', 'Month', 'Year'])
  assert.equal(isPeriod('month'), true)
  assert.equal(isPeriod(10), false)
  assert.equal(isPeriod('fortnight'), false)
})

test('the note names both sides of a period', () => {
  const w = { unit: 'games', current: 6, previous: 9, career: 40, trend_ok: true, excluded_incomplete: 0 }
  assert.equal(periodNote('month', w), 'this month: 6 games · last month: 9 games')
  assert.equal(periodNote('week', { ...w, current: 1, unit: 'legs' }), 'this week: 1 leg · last week: 9 legs')
  assert.equal(periodNote('year', { ...w, previous: 2, trend_ok: false }),
    'this year: 6 games · last year: 2 games · too few to compare — no trend shown')
  assert.equal(periodNote('month', { ...w, excluded_incomplete: 2 }),
    'this month: 6 games · last month: 9 games · 2 unfinished games left out, so these will not match the board totals')
})

test('one unfinished game is one game', () => {
  const w = { unit: 'games', current: 4, previous: 3, career: 9, trend_ok: true, excluded_incomplete: 1 }
  assert.match(periodNote('month', w), /1 unfinished game left out/)
})
