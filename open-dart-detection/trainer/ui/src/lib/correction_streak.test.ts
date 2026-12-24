// The words on the Detection card's correction rows.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { correctionRows, formatCount } from './correction_streak.ts'
import type { CorrectionDetail, CorrectionStreak, StreakRow } from './correction_streak.ts'

const NOW = new Date(2026, 11, 16, 18, 0, 0).getTime()
const STREAK = 'Darts since the last correction'
const LAST = 'Last correction'

function ago(days: number): number {
  const d = new Date(2026, 11, 16 - days, 12, 0, 0)
  return d.getTime() / 1000
}

function streak(over: Partial<CorrectionStreak>): CorrectionStreak {
  return { state: 'clean_run', darts: 1284, last_ts: ago(12), kind: 'wrong_placement', detail: 'segment', ...over }
}

function rows(over: Partial<CorrectionStreak> = {}): StreakRow[] {
  return correctionRows(streak(over), NOW)
}

test('a clean run is the count and the last correction on two rows', () => {
  assert.equal(formatCount(1284), '1284')
  assert.deepEqual(rows(), [
    { label: STREAK, value: '1284', detail: '', last: false },
    { label: LAST, value: '12 days ago', detail: 'Wrong placement — the score was wrong.', last: true },
  ])
  assert.deepEqual(rows({ darts: 1 }), [
    { label: STREAK, value: '1', detail: '', last: false },
    { label: LAST, value: '12 days ago', detail: 'Wrong placement — the score was wrong.', last: true },
  ])
  assert.equal(rows({ detail: 'bed' })[1].detail,
    'Wrong placement — the score was right, it was the inner or the outer single.')
  assert.equal(rows({ detail: 'cosmetic' })[1].detail,
    'Wrong placement — the score was right, the marker was off.')
  assert.equal(rows({ darts: 12400 })[0].value, '12400')
  assert.ok(!JSON.stringify(rows({ darts: 1284 })).includes('1,284'))
  assert.ok(!rows()[0].label.includes('1284'))
})

test('zero darts since the correction is the number 0', () => {
  assert.deepEqual(rows({ darts: 0, last_ts: ago(1) }), [
    { label: STREAK, value: '0', detail: '', last: false },
    { label: LAST, value: 'yesterday', detail: 'Wrong placement — the score was wrong.', last: true },
  ])
})

test('each motion kind is a short name and one reason', () => {
  const lines: [CorrectionDetail, string][] = [
    ['missed_dart', 'Missed dart — the board did not see it.'],
    ['bounce_not_seen', 'Bounce the board did not see — a dart bounced out.'],
    ['false_bounce', 'False bounce call — the dart was in the board.'],
    ['phantom', 'Phantom — the board showed a dart that was never thrown.'],
    ['pull_too_soon', 'Pull too soon — the board took a dart off.'],
  ]
  for (const [detail, line] of lines) {
    const got = rows({ kind: 'motion', detail, darts: 40, last_ts: ago(3) })
    assert.equal(got.length, 2, detail)
    assert.equal(got[0].value, '40', detail)
    assert.equal(got[1].value, '3 days ago', detail)
    assert.equal(got[1].detail, line, detail)
    assert.ok(!got[1].detail.includes('motion'), detail)
  }
})

test('today and yesterday are the value, and a later day is a count of days', () => {
  assert.equal(rows({ last_ts: ago(0) })[1].value, 'today')
  assert.equal(rows({ last_ts: ago(1) })[1].value, 'yesterday')
  assert.equal(rows({ last_ts: ago(12) })[1].value, '12 days ago')
  const ahead = new Date(2026, 11, 18, 12, 0, 0).getTime() / 1000
  assert.equal(rows({ last_ts: ahead })[1].value, 'today')
})

test('no correction yet is one row and the count', () => {
  const s = streak({ state: 'none', darts: 12400, last_ts: null, kind: null, detail: null })
  assert.deepEqual(correctionRows(s, NOW), [
    { label: STREAK, value: '12400', detail: '', last: false },
  ])
  assert.deepEqual(correctionRows(streak({ state: 'none', darts: 0, last_ts: null, kind: null, detail: null }), NOW), [
    { label: STREAK, value: '0', detail: '', last: false },
  ])
})

test('an unreadable stretch shows the dash and no count', () => {
  const s = streak({ state: 'unreadable', darts: null, last_ts: null, kind: null, detail: null })
  const got = correctionRows(s, NOW)
  assert.deepEqual(got, [
    { label: STREAK, value: '—', detail: 'This board cannot say how long it has been since a correction.', last: false },
  ])
  assert.ok(!/\d/.test(got[0].value))
  assert.ok(!got[0].detail.includes('wrong placement'))
})

test('an unknown kind names the day and says the board cannot tell', () => {
  const dated = streak({ state: 'unknown_kind', darts: null, last_ts: ago(12), kind: null, detail: null })
  assert.deepEqual(correctionRows(dated, NOW), [
    { label: STREAK, value: '—', detail: '', last: false },
    { label: LAST, value: '12 days ago', detail: 'Kind unknown — this board cannot tell.', last: true },
  ])
  const undated = streak({ state: 'unknown_kind', darts: null, last_ts: null, kind: null, detail: null })
  const plain = correctionRows(undated, NOW)
  assert.equal(plain[1].value, '—')
  assert.equal(plain[1].detail, 'Kind unknown — this board cannot tell.')
  assert.ok(!JSON.stringify(plain).includes('wrong placement'))
  assert.ok(!JSON.stringify(plain).includes('motion'))
})

test('a missing payload is no rows', () => {
  assert.deepEqual(correctionRows(null, NOW), [])
  assert.deepEqual(correctionRows(undefined, NOW), [])
  assert.deepEqual(correctionRows(streak({ state: 'empty', darts: null, last_ts: null, kind: null, detail: null }), NOW), [])
})
