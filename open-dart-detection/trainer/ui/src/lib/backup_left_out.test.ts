import { test } from 'node:test'
import assert from 'node:assert/strict'
import { importLeftOutLine } from './backup_left_out.ts'

const MEMBERS_3 = ' This backup was made by a newer version: 3 parts of it are not known to this board'
  + ' and stay in the file. Keys are among them. Update the trainer, then import it again.'
const MEMBERS_1 = ' This backup was made by a newer version: 1 part of it is not known to this board'
  + ' and stays in the file. Update the trainer, then import it again.'
const MEMBERS_1_KEYS = ' This backup was made by a newer version: 1 part of it is not known to this board'
  + ' and stays in the file. Keys are among them. Update the trainer, then import it again.'
const HOUSE_1 = ' 1 household pass in it needs a newer version: that player scans once more here,'
  + ' or the import after the update may bring it back.'
const HOUSE_2 = ' 2 household passes in it need a newer version: those players scan once more here,'
  + ' or the import after the update may bring them back.'

test('a newer backup says how much it left out, and never a file name', () => {
  assert.equal(importLeftOutLine(undefined), '')
  assert.equal(importLeftOutLine(null), '')
  assert.equal(importLeftOutLine({}), '')
  assert.equal(importLeftOutLine({ members: 0, household: 0, keys: true }), '')
  assert.equal(importLeftOutLine({ members: 3, keys: true }), MEMBERS_3)
  assert.equal(importLeftOutLine({ members: 1, keys: false }), MEMBERS_1)
  assert.equal(importLeftOutLine({ members: 1, keys: true }), MEMBERS_1_KEYS)
  assert.equal(importLeftOutLine({ household: 1 }), HOUSE_1)
  assert.equal(importLeftOutLine({ household: 2 }), HOUSE_2)
  assert.equal(importLeftOutLine({ members: 3, keys: true, household: 1 }), MEMBERS_3 + HOUSE_1)
  assert.equal(importLeftOutLine({ members: 1, household: 2 }), MEMBERS_1 + HOUSE_2)
  const said = MEMBERS_3 + MEMBERS_1 + MEMBERS_1_KEYS + HOUSE_1 + HOUSE_2
  assert.doesNotMatch(said, /nsec|npub|admins|\.json|\/|registry|\d+\.\d+/)
})
