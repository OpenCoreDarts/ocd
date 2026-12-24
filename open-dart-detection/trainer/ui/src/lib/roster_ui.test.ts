/**
 * Shared roster row helpers (badge copy, Stats/Global coupling, Residents/Guests).
 * Repo runner: node --experimental-strip-types --test (and npm test).
 */
import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  idScreenLabel,
  rosterIdBadge,
  groupRosterPlayers,
  statsGlobalState,
  GLOBAL_NEEDS_SENDING,
  GLOBAL_NEEDS_STATS,
  ID_HELP_LABEL,
  idHelpOffered,
} from './roster_ui.ts'
import { PASS_GLOBAL } from './board_id.ts'

const at = (h: number, m: number) => new Date(2026, 10, 21, h, m).getTime() / 1000

test('ID badge: claimed → ID ✓; unlinked → Save ID', () => {
  assert.deepEqual(rosterIdBadge({ claimed: true }), {
    kind: 'id_ok', label: 'ID ✓', renew: false,
  })
  assert.deepEqual(rosterIdBadge({ claimed: false }), {
    kind: 'save_id', label: 'Save ID', renew: false,
  })
  assert.deepEqual(rosterIdBadge(null), {
    kind: 'save_id', label: 'Save ID', renew: false,
  })
})

test('ID badge: live guest shows its time left; expired → guest ended + Renew', () => {
  assert.deepEqual(
    rosterIdBadge({ claimed: false, guest: true, locked: false, exp: Date.now() / 1000 + 38 * 60 + 20 }),
    { kind: 'guest_live', label: '🔑 38m', renew: false },
  )
  assert.deepEqual(
    rosterIdBadge({ claimed: false, guest: true, locked: true, exp: at(23, 30) }),
    { kind: 'guest_ended', label: '🔒 guest ended', renew: true },
  )
})

test('Stats ON keeps Global interactive; Stats OFF mutes Global with tooltip', () => {
  const on = statsGlobalState({ no_stats: false, no_global: false })
  assert.equal(on.statsOn, true)
  assert.equal(on.statsLabel, 'Stats ON')
  assert.equal(on.globalOn, true)
  assert.equal(on.globalLabel, 'Global ON')
  assert.equal(on.globalMuted, false)
  assert.notEqual(on.globalTitle, GLOBAL_NEEDS_STATS)

  const off = statsGlobalState({ no_stats: true, no_global: false })
  assert.equal(off.statsOn, false)
  assert.equal(off.statsLabel, 'Stats OFF')
  assert.equal(off.globalOn, true)
  assert.equal(off.globalMuted, true)
  assert.equal(off.globalTitle, GLOBAL_NEEDS_STATS)

  const bothOff = statsGlobalState({ no_stats: true, no_global: true })
  assert.equal(bothOff.globalOn, false)
  assert.equal(bothOff.globalLabel, 'Global OFF')
  assert.equal(bothOff.globalMuted, true)
  assert.equal(bothOff.globalTitle, GLOBAL_NEEDS_STATS)
})

test('Global is on only after a yes, and turning it on is a question', () => {
  const yes = statsGlobalState({ sharing: 'yes', global: 'yes' })
  assert.deepEqual([yes.globalOn, yes.globalLabel, yes.globalMuted, yes.globalAsks], [true, 'Global ON', false, false])
  for (const global of ['ask', 'no']) {
    const s = statsGlobalState({ sharing: 'yes', global })
    assert.deepEqual([s.globalOn, s.globalLabel, s.globalMuted, s.globalAsks], [false, 'Global OFF', false, true])
  }
})

test('a phone pass player answers for Global like everyone, unless the pass can not reach it', () => {
  const s = statsGlobalState({ has_id: true, on_pass: true, sharing: 'yes', global: 'ask' })
  assert.deepEqual([s.globalMuted, s.globalAsks], [false, true])
  assert.equal(statsGlobalState({ has_id: true, on_pass: true, sharing: 'yes', global: 'yes' }).globalOn, true)
  const off = statsGlobalState({ has_id: true, on_pass: true, sharing: 'yes', global: 'pass' })
  assert.deepEqual([off.globalOn, off.globalMuted, off.globalTitle], [false, true, PASS_GLOBAL])
})

test('an older board that knows only the switch is as before', () => {
  assert.equal(statsGlobalState({ sharing: 'yes', no_global: true }).globalAsks, false)
})

test('default Stats/Global are ON when flags absent', () => {
  const s = statsGlobalState({})
  assert.equal(s.statsOn, true)
  assert.equal(s.globalOn, true)
  assert.equal(s.globalMuted, false)
})

test('Residents vs Guests grouping preserves order within each section', () => {
  const players = [
    { name: 'ann' },
    { name: 'bob', guest: true, locked: false },
    { name: 'cara' },
    { name: 'dave', guest: true, locked: true },
  ]
  const g = groupRosterPlayers(players)
  assert.deepEqual(g.residents.map(p => p.name), ['ann', 'cara'])
  assert.deepEqual(g.guests.map(p => p.name), ['bob', 'dave'])
  assert.equal(g.hasGuests, true)
})

test('no guests → empty Guests section, hasGuests false', () => {
  const g = groupRosterPlayers([{ name: 'ann' }, { name: 'bob' }])
  assert.deepEqual(g.residents.map(p => p.name), ['ann', 'bob'])
  assert.deepEqual(g.guests, [])
  assert.equal(g.hasGuests, false)
})

test('the "?" beside Save ID is offered only where Save ID is, never on the hosted page', () => {
  assert.equal(idHelpOffered(rosterIdBadge({ claimed: false }), false), true)
  assert.equal(idHelpOffered(rosterIdBadge({ claimed: false }), true), false)
  assert.equal(idHelpOffered(rosterIdBadge({ claimed: true }), false), false)
  assert.equal(idHelpOffered(rosterIdBadge({ claimed: false, guest: true, locked: false, exp: Date.now() / 1000 + 600 }), false), false)
  assert.equal(ID_HELP_LABEL, 'What is a Player ID?')
})

test('the ID button says it opens that player’s Player ID, in every state', () => {
  assert.equal(idScreenLabel('mina', 'ID ✓'), 'ID ✓ — mina’s Player ID')
  assert.equal(idScreenLabel('owen', 'Back up ID'), 'Back up ID — owen’s Player ID')
})

test('Global is off for a player whose games stay on this board, whatever the switch says', () => {
  for (const sharing of ['no', 'ask']) {
    const s = statsGlobalState({ sharing })
    assert.equal(s.globalOn, false)
    assert.equal(s.globalLabel, 'Global OFF')
    assert.equal(s.globalMuted, true)
    assert.equal(s.globalTitle, GLOBAL_NEEDS_SENDING)
  }
  assert.equal(statsGlobalState({ sharing: 'yes', global: 'yes' }).globalOn, true)
  assert.equal(statsGlobalState({}).globalMuted, false, 'a board without a server is as before')
})
