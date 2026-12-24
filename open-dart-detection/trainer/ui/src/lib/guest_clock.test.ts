import { test } from 'node:test'
import assert from 'node:assert/strict'
import { guestClockAttrs, tickGuestClocks } from './guest_clock.ts'

// A stand-in for the page: just what tickGuestClocks reads and writes.
function el(exp: number, pre: string) {
  return { dataset: { guestExp: String(exp), guestPre: pre } as Record<string, string>, textContent: '' }
}

test('the clock repaints every marked element with its time left', () => {
  const now = 1_800_000_000
  const a = el(now + 2 * 3600 + 5 * 60, '🔑 ')
  const b = el(now + 30, '')
  const root = { querySelectorAll: () => [a, b] } as unknown as ParentNode
  tickGuestClocks(root, now)
  assert.equal(a.textContent, '🔑 2h 5m')
  assert.equal(b.textContent, '<1m')
  tickGuestClocks(root, now + 60)
  assert.equal(b.textContent, 'ended')
})

test('string markup gets the two attributes, and nothing without an end time', () => {
  assert.equal(guestClockAttrs(1800000000.7, '🔑 '), ' data-guest-exp="1800000000" data-guest-pre="🔑 "')
  assert.equal(guestClockAttrs(null, '🔑 '), '')
})
