/**
 * Settings → Admins.
 * Repo runner: node --experimental-strip-types --test (and npm test).
 */
import { test } from 'node:test'
import assert from 'node:assert/strict'
import type { AdminState } from './admin_session.ts'
import * as v from './admin_view.ts'

const owner = { npub: 'npub1owner', name: 'tester', has_pin: true, owner: true, since: 1 }
const second = { npub: 'npub1second', name: 'tester2', has_pin: false, owner: false, since: 2 }

function st(over: Partial<AdminState> = {}): AdminState {
  return { owner: { npub: 'npub1owner', since: 1, how: 'first_id' }, admins: [owner, second], protected: true,
           lock_on_play: false, copied_from: null, lines: [], you: null,
           players: [{ npub: 'npub1owner', name: 'tester' }, { npub: 'npub1second', name: 'tester2' },
                     { npub: 'npub1kid', name: 'kiddo' }], ...over }
}

test('the owner line, or the question while nobody owns the board', () => {
  assert.equal(v.ownerLine(st()), 'Owner: tester')
  assert.equal(v.ownerLine(st({ owner: null })), 'Who owns this board? Pick your name.')
})

test("an admin's row lists that admin's actions", () => {
  assert.deepEqual(v.rowActions(st(), owner), [])                              // the only PIN: nobody else resets it
  assert.deepEqual(v.rowActions(st(), second), ['set_pin', 'make_owner', 'remove'])
  const both = st({ admins: [owner, { ...second, has_pin: true }] })
  assert.deepEqual(v.rowActions(both, owner), ['reset_pin'])
  assert.deepEqual(v.rowActions(both, both.admins[1]), ['reset_pin', 'make_owner', 'remove'])
  // an open board: only the owner's PIN can be the first
  const open = st({ protected: false, admins: [{ ...owner, has_pin: false }, second] })
  assert.deepEqual(v.rowActions(open, open.admins[0]), ['set_pin'])
  assert.deepEqual(v.rowActions(open, second), ['make_owner', 'remove'])
})

test('Add admin offers the players with a Player ID who are not admins yet', () => {
  assert.deepEqual(v.addable(st()), [{ npub: 'npub1kid', name: 'kiddo' }])
})

test('a copy code is read in three groups, and a scanned copy QR gives address and code', () => {
  assert.equal(v.codeInWords('abcd2345efgh'), 'ABCD 2345 EFGH')
  assert.deepEqual(v.parseCopyUrl('http://192.168.1.20:8788/api/admin/v1/copy/ABCD2345EFGH'),
                   { address: '192.168.1.20:8788', code: 'ABCD2345EFGH' })
  assert.equal(v.parseCopyUrl('https://example.com/x'), null)
  assert.equal(v.parseCopyUrl('abandon abandon'), null)
})

test('a tablet-only lock says so; a board lock says what it locks', () => {
  assert.equal(v.screenLockLine(st({ protected: false }), true),
               'This lock is on this tablet only. Set a PIN in Admins to lock every screen of the board.')
  assert.match(v.screenLockLine(null, false), /Set a PIN in Admins first/)
  assert.match(v.screenLockLine(st({ lock_on_play: true }), false), /Every screen of this board stays on Play/)
})

test('the Admins card says whose PIN is open on this screen, how long, and what ends it', () => {
  assert.equal(v.openLine('Ann', 15 * 60_000),
    "Ann's PIN stays open on this screen until 15 minutes pass without a tap. Lock ends it now.")
  assert.equal(v.openLine('', 30_000),
    'The PIN stays open on this screen until 30 seconds pass without a tap. Lock ends it now.')
})
