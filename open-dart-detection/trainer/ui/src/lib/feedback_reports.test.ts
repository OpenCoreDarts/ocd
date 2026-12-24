import { test } from 'node:test'
import assert from 'node:assert/strict'
import { finishLink, opensReports, reportState, reportWhen } from './feedback_reports.ts'

test('the link to finish a report is this board’s page at #feedback', () => {
  assert.equal(finishLink('http://192.0.2.10:8788'), 'http://192.0.2.10:8788/#feedback')
  assert.equal(finishLink('http://board.local:8788/'), 'http://board.local:8788/#feedback')
})

test('only #feedback opens the reports', () => {
  assert.equal(opensReports('#feedback'), true)
  assert.equal(opensReports(''), false)
  assert.equal(opensReports('#feedback2'), false)
})

const base = { detail: '', note: '', note_pending: false }

test('a queued report: the words go with it', () => {
  assert.equal(reportState({ ...base, status: 'queued' }).text, 'Waiting to send.')
  assert.equal(reportState({ ...base, status: 'queued', note: 'x', note_pending: true }).text,
    'Waiting to send. Your words go with it.')
})

test('a delivered report whose words are on the board only says it is sending them', () => {
  const s = reportState({ ...base, status: 'sent', note: 'x', note_pending: true })
  assert.match(s.text, /sending/)
  assert.equal(s.bad, false)
})

test('a delivered report with its words, and one without', () => {
  assert.equal(reportState({ ...base, status: 'sent', note: 'x' }).text, 'Sent, with your words.')
  assert.equal(reportState({ ...base, status: 'sent' }).text, 'Sent, no words yet.')
})

test('a refused note says so, in red, and never claims the server has it', () => {
  const s = reportState({ ...base, status: 'refused', note: 'x', note_pending: true,
                          detail: 'the feedback server refused the note (it may need an update)' })
  assert.equal(s.bad, true)
  assert.match(s.text, /refused/)
  assert.match(s.text, /this board only/)
})

test('this week shows the day, older shows the date', () => {
  const now = Date.UTC(2026, 11, 7, 12) / 1000
  assert.match(reportWhen(now - 3600, now), /^[A-Z][a-z]{2} \d\d:\d\d$/)
  assert.match(reportWhen(now - 10 * 86400, now), /^\d{1,2} [A-Z][a-z]{2} \d\d:\d\d$/)
})

test('a voice note the server did not keep is said, in red', () => {
  const s = reportState({ ...base, status: 'sent', audio_lost: true, note: 'x' })
  assert.equal(s.bad, true)
  assert.match(s.text, /voice note was not kept/)
})
