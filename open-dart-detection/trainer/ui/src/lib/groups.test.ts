import { test } from 'node:test'
import assert from 'node:assert/strict'
import { NEW_GROUP_SAY, SHORT_PASSPHRASE, groupPickerShown, passphraseWarning, pickGroup } from './groups.ts'

const FRI = { hash: 'aaaaaaaaaaaaaaaa', name: 'Friday', board: false }
const CLUB = { hash: 'bbbbbbbbbbbbbbbb', name: 'Club', board: true }

test('a short typed passphrase is warned about, never refused (task 10b)', () => {
  assert.equal(passphraseWarning('darts'), SHORT_PASSPHRASE)
  assert.equal(passphraseWarning('  our club  '), SHORT_PASSPHRASE)
  assert.equal(passphraseWarning(''), '')
  assert.equal(passphraseWarning('seven bright darts under the old moon'), '')
  assert.match(SHORT_PASSPHRASE, /easy to guess/)
  assert.match(NEW_GROUP_SAY, /six words/i)
})

test('the picker opens on the last group viewed, else the selected player\'s first', () => {
  const d = { groups: [FRI, CLUB], default: FRI.hash }
  assert.equal(pickGroup(d, CLUB.hash), CLUB.hash, 'the last one viewed, while it is listed')
  assert.equal(pickGroup(d, 'cccccccccccccccc'), FRI.hash, 'a group no longer listed: the default')
  assert.equal(pickGroup(d, ''), FRI.hash)
  assert.equal(pickGroup({ groups: [], default: null }, CLUB.hash), '')
})

test('one group looks as today: no picker; two or more: the picker', () => {
  assert.equal(groupPickerShown([CLUB]), false)
  assert.equal(groupPickerShown([]), false)
  assert.equal(groupPickerShown([FRI, CLUB]), true)
})
