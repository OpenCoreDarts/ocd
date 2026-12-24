// lib/dom.esc is the ONE escaper for innerHTML. Player names are free text from other rigs
// (Global/group leaderboards) and the online opponent, so it must neutralise markup in text
// AND in quoted attributes.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { esc } from './dom.ts'

test('a hostile player name renders as text', () => {
  assert.equal(esc('<img src=x onerror=alert(1)>'), '&lt;img src=x onerror=alert(1)&gt;')
})

test('quotes are escaped for attribute contexts', () => {
  assert.equal(esc(`a"b'c`), 'a&quot;b&#39;c')
})

test('ampersands first, so entities are not double-decoded', () => {
  assert.equal(esc('&lt;'), '&amp;lt;')
})

test('null and numbers are safe', () => {
  assert.equal(esc(null), '')
  assert.equal(esc(undefined), '')
  assert.equal(esc(501), '501')
})
