import { test } from 'node:test'
import assert from 'node:assert/strict'
import { openingLines, killerClaimLines, bulloffLines } from './opening_view.ts'

const P = ['Alice', 'Ned']
const bull = (o = {}) => ({
  game: 'bulloff', mode: 'bulloff_official', players: P, round: 1, current: 0,
  current_player: 'Alice', is_over: false, winner: null, rethrow_reason: null,
  opening_phase: true, ...o,
})

const claim3 = (o = {}) => ({
  game: 'killer_claim', opening_phase: true,
  players: ['Alice', 'Bob', 'Max'], round: 1, current: 0,
  current_player: 'Alice', is_over: false, rethrow_reason: null,
  in_play: [0, 1, 2], batch_seats: [0, 1, 2], remaining_in_round: 3,
  claimed: [null, null, null], ...o,
})

test('openingLines dispatches bulloff', () => {
  const l = openingLines({ state: bull(), held: [], throw_in_visit: 0, visit_cap: 2 })
  assert.equal(l.who, 'Alice')
  assert.equal(l.main, 'to throw at the bull')
  assert.match(l.header, /Bull-off/)
  assert.equal(l.claims, undefined)
})

test('openingLines dispatches killer_claim', () => {
  const l = openingLines({ state: claim3(), held: [], throw_in_visit: 0, visit_cap: 3 })
  assert.equal(l.who, 'Alice')
  assert.equal(l.main, 'to throw weak-handed')
  assert.match(l.header, /weak-hand claim/)
  assert.ok(l.claims)
  assert.equal(l.claims!.length, 3)
})

test('killerClaimLines: claim chips show D·✓ / throwing… / —', () => {
  const l = killerClaimLines({
    state: claim3({ claimed: [14, null, null], current: 1, current_player: 'Bob' }),
    held: [], throw_in_visit: 0, visit_cap: 3,
  })
  assert.deepEqual(l.claims!.map((c) => `${c.name} · ${c.detail}`), [
    'Alice · D14 ✓', 'Bob · throwing…', 'Max · —',
  ])
  assert.equal(l.claims![1]!.throwing, true)
})

test('killerClaimLines: round 2+ unclaimed seats say re-throw', () => {
  const l = killerClaimLines({
    state: claim3({
      round: 2, claimed: [14, null, 9], current: 1, current_player: 'Bob',
      in_play: [1], batch_seats: [1], remaining_in_round: 1,
    }),
    held: [], throw_in_visit: 0, visit_cap: 1,
  })
  assert.equal(l.claims![1]!.detail, 'throwing…')
  assert.equal(l.claims![0]!.detail, 'D14 ✓')
  assert.equal(l.main, 'to throw weak-handed · round 2')
})

test('killerClaimLines: 4p mid-round pull names the next thrower', () => {
  const st4 = claim3({
    players: ['Alice', 'Bob', 'Max', 'Dee'],
    in_play: [0, 1, 2, 3], batch_seats: [0, 1, 2], remaining_in_round: 4,
    claimed: [14, 7, null, null], current: 2, current_player: 'Max',
  })
  const l = killerClaimLines({
    state: st4,
    preview_state: st4,
    held: [{ score: 'S14' }, { score: 'D7' }, { score: 'MISS' }],
    throw_in_visit: 0, visit_cap: 3,
  })
  assert.equal(l.standing, true)
  assert.match(l.main, /3 darts in the board — pull them, then Dee throws/)
  assert.equal(l.darts, 'Alice S14 · Bob D7 · Max MISS')
  assert.equal(l.who, '')
})

test('killerClaimLines: all claimed while standing asks for the pull', () => {
  const done = claim3({
    claimed: [14, 7, 9], is_over: true, current_player: null,
    in_play: [0, 1, 2], batch_seats: [0, 1, 2], remaining_in_round: 0,
  })
  const l = killerClaimLines({
    state: claim3({ claimed: [14, 7, 9] }),
    preview_state: done,
    held: [{ score: 'S14' }, { score: 'D7' }, { score: 'T9' }],
    throw_in_visit: 0, visit_cap: 3,
  })
  assert.equal(l.standing, true)
  assert.match(l.main, /All numbers claimed — pull the darts to start Killer/)
  assert.equal(l.status, l.main)
})

test('killerClaimLines: standing re-throw round uses note', () => {
  const l = killerClaimLines({
    state: claim3(),
    preview_state: claim3({
      round: 2, current: 2, current_player: 'Max',
      rethrow_reason: 'Max hit Bull (only 1–20 counts) — re-throw',
      claimed: [14, 7, null], in_play: [2], batch_seats: [2], remaining_in_round: 1,
    }),
    held: [{ score: 'S14' }, { score: 'D7' }, { score: 'BULL' }],
    throw_in_visit: 0, visit_cap: 3,
  })
  assert.equal(l.standing, true)
  assert.match(l.main, /Pull the darts, then re-throw/)
  assert.match(l.note, /Bull/)
})

test('darts map via batch_seats for 4p bull-off batch 1', () => {
  const st4 = bull({
    players: ['a', 'b', 'c', 'd'], in_play: [0, 1, 2, 3],
    batch_seats: [0, 1, 2], remaining_in_round: 4, current: 0, current_player: 'a',
  })
  const l = bulloffLines({
    state: st4, preview_state: st4,
    held: [{ score: 'S25' }, { score: 'BULL' }, { score: 'S5' }],
    visit_cap: 3, throw_in_visit: 0,
  })
  assert.equal(l.darts, 'a S25 · b BULL · c S5')
  assert.match(l.main, /3 darts in the board — pull them, then d throws/)
})
