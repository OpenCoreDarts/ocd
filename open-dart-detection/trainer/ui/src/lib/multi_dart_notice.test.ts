import { test } from 'node:test'
import assert from 'node:assert/strict'
import { multiDartNotice, MULTI_DART_TEXT } from './multi_dart_notice.ts'

test('two darts in one detection are said in plain words, only while the board flags the visit', () => {
  assert.equal(multiDartNotice({ multi_dart_hint: true }),
    '⚠ Two darts may have landed together. Check this visit: one may be missing.')
  assert.equal(multiDartNotice({ multi_dart_hint: false }), null)   // committed, or a dart was added
  assert.equal(multiDartNotice({}), null)                           // a board before this build
  assert.equal(multiDartNotice(null), null)
})

test('the hint is short and has no dash to stumble over', () => {
  assert.ok(MULTI_DART_TEXT.length <= 80)
  assert.ok(!/[–—]/.test(MULTI_DART_TEXT))
})
