import { test } from 'node:test'
import assert from 'node:assert/strict'
import { CLOCK_LINE, homeClockText, noteClock, paintClockLine } from './clock_line.ts'

test('the clock line shows while the board clock is not synced', () => {
  noteClock(undefined)
  assert.equal(homeClockText(), '')
  noteClock(true)
  assert.equal(homeClockText(), '')

  noteClock(false)
  assert.equal(homeClockText(), CLOCK_LINE)
  assert.equal(CLOCK_LINE, 'Board clock not synced — games stay local until time syncs.')

  const el = { textContent: '' }
  const prev = (globalThis as { document?: unknown }).document
  ;(globalThis as { document?: unknown }).document = {
    getElementById: (id: string) => (id === 'msg-start' ? el : null),
  }
  try {
    paintClockLine()
    assert.equal(el.textContent, CLOCK_LINE)
    el.textContent = 'could not start'
    paintClockLine()
    assert.equal(el.textContent, 'could not start')
    el.textContent = CLOCK_LINE
    noteClock(true)
    paintClockLine()
    assert.equal(el.textContent, '')
    assert.equal(homeClockText(), '')
  } finally {
    ;(globalThis as { document?: unknown }).document = prev
    noteClock(true)
  }
})
