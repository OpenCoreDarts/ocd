/**
 * One ID = one name: the one closed state and the switch from a key
 * on this board to a guest pass. Repo runner: node --experimental-strip-types --test.
 */
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { closedName, idMark, signedIn } from './player_status.ts'
import { closedSay, switchAsk, switchDone } from './player_id.ts'
import { CLOSED_LABEL, GLOBAL_NEEDS_ID, rosterIdBadge, statsGlobalState } from './roster_ui.ts'

test('Global needs a Player ID: a name-only player has no Global switch to flip', () => {
  const plain = statsGlobalState({ has_id: false })
  assert.equal(plain.globalMuted, true)
  assert.equal(plain.globalOn, false)
  assert.equal(plain.globalTitle, GLOBAL_NEEDS_ID)
  const id = statsGlobalState({ has_id: true })
  assert.equal(id.globalMuted, false)
  assert.equal(id.globalOn, true)
  assert.equal(statsGlobalState({}).globalMuted, false)             // unknown: as before
})

test('one closed state: an ended guest, a removed key, an ended household pass are all locked', () => {
  assert.equal(closedName({ guest: true, locked: true }), true)          // an ended guest
  assert.equal(closedName({ closed: true, locked: true }), true)         // a removed key, an ended member
  assert.equal(closedName({ guest: true, locked: false }), false)        // a live guest plays
  assert.equal(closedName({ claimed: true, closed: true }), false)       // a key here wins
  assert.equal(closedName({}), false)                                    // a plain local player
  assert.equal(signedIn({ claimed: false, closed: true, locked: true }), false)
  assert.equal(idMark({ claimed: false, closed: true, locked: true }), '🔒')
})

test('a closed row reads locked and offers Renew, like an ended guest', () => {
  const b = rosterIdBadge({ closed: true, locked: true })
  assert.deepEqual(b, { kind: 'closed', label: CLOSED_LABEL, renew: true })
  assert.equal(rosterIdBadge({ guest: true, locked: true }).kind, 'guest_ended')
  assert.equal(rosterIdBadge({}).kind, 'save_id')
})

test('the closed screen and the switch to a guest pass say the way back in plain words, naming no app', () => {
  for (const s of [closedSay('Alex'), switchAsk('Alex'), switchDone('Alex')]) {
    assert.match(s, /Alex/)
    assert.match(s, /Guest pass \(QR\)/)
    assert.match(s, /Player ID app/)
    assert.doesNotMatch(s, /dart-room|Amber|nostr/i)
  }
  assert.match(closedSay('Alex'), /12 words/)
  assert.match(switchAsk('Alex'), /key leaves this board/)
  assert.match(switchAsk('Alex'), /games stay/)
})
