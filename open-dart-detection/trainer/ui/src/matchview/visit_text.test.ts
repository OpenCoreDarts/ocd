import { test } from 'node:test'
import assert from 'node:assert/strict'
import { visitText } from './visit_text.ts'

test('the small visit number is the points, with no minus in front', () => {
  assert.equal(visitText(60), '60')
  assert.equal(visitText(180), '180')
})

test('a busted visit still reads BUST, a bull-off dart and an empty visit read nothing', () => {
  assert.equal(visitText(60, { busted: true }), 'BUST')
  assert.equal(visitText(19, { inBull: true }), '')
  assert.equal(visitText(0), '')
})
