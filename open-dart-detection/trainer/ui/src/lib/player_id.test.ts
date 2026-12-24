import { test } from 'node:test'
import assert from 'node:assert/strict'
import { HOSTED_ID_NOTE, idPopHtml, renameDone, shortNpub, TYPE_WORDS_LABEL } from './player_id.ts'

test('Add ID offers scan, type the 12 words, or create', () => {
  const h = idPopHtml(false)
  assert.match(h, /📷 Scan my ID code/)
  assert.ok(h.includes(TYPE_WORDS_LABEL) && TYPE_WORDS_LABEL === '⌨ Type my 12 words')
  assert.match(h, /data-id-type="1"/)
  assert.match(h, /Create a new ID/)
})

test('the hosted page never offers a way to enter the words or a key', () => {
  const h = idPopHtml(true)
  assert.ok(h.includes(HOSTED_ID_NOTE))
  for (const s of ['data-id-scan', 'data-id-type', 'data-id-new', 'Scan', 'Type', 'Create']) assert.ok(!h.includes(s), s)
})

test('a public address is shortened to its start and end', () => {
  const n = 'npub1' + 'a'.repeat(54) + 'wxyz'
  assert.equal(shortNpub(n), 'npub1aaaaaaaa…wxyz')
  assert.equal(shortNpub(''), '')
})


test('Add ID offers a guest pass first, and only the guest pass works on an empty slot', () => {
  const named = idPopHtml(false, true)
  assert.ok(named.indexOf('🎟 Guest pass') < named.indexOf('Scan my ID code'))
  const empty = idPopHtml(false, false)
  assert.match(empty, /data-id-guest="1"/)
  assert.match(empty, /data-id-scan="1" disabled/)
  assert.match(empty, /data-id-new="1" disabled/)
  assert.doesNotMatch(idPopHtml(true, true), /Guest pass/)          // the hosted page
})

test('a change of capitals is a rename that sticks, said plainly', () => {
  assert.equal(renameDone('mina', 'Mina'), 'Name changed to Mina.')
  assert.ok(renameDone('alex', 'max').startsWith('Now max. Your games as alex stay yours'))
})
