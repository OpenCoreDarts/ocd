import { test } from 'node:test'
import assert from 'node:assert/strict'
import { bulloffLines } from './bulloff_view.ts'

const P = ['Alice', 'Ned']
const st = (o = {}) => ({ game: 'bulloff', mode: 'bulloff_official', players: P, round: 1, current: 0,
  current_player: 'Alice', is_over: false, winner: null, rethrow_reason: null, ...o })

test('a fresh bull-off names the thrower and says what counts', () => {
  const l = bulloffLines({ state: st(), preview_state: st(), held: [], throw_in_visit: 0, visit_cap: 2 })
  assert.equal(l.who, 'Alice')
  assert.equal(l.main, 'to throw at the bull')
  assert.match(l.rule, /only the bull counts/)
  assert.equal(l.standing, false)
  assert.equal(l.status, '')
})

test('a tied round says PULL before anyone throws again', () => {
  // T20 and S5: different segments, both outside the bull — the official rule ties them.
  const l = bulloffLines({
    state: st(),
    preview_state: st({ round: 2, current: 1, current_player: 'Ned',
      rethrow_reason: 'both darts are outside the bull — throw again, Ned first' }),
    held: [{ score: 'T20' }, { score: 'S5' }], throw_in_visit: 0, visit_cap: 2 })
  assert.equal(l.standing, true)
  assert.equal(l.who, '', 'no "Ned to throw" chip while the darts still stand')
  assert.match(l.main, /pull both darts/)
  assert.match(l.main, /round 2/)
  assert.match(l.status, /pull both darts/)
  assert.equal(l.darts, 'Alice T20 · Ned S5')
  assert.match(l.note, /outside the bull/)
})

test('whose dart is whose follows who threw first', () => {
  const l = bulloffLines({ state: st({ current: 1, current_player: 'Ned' }),
    preview_state: st({ current: 0, current_player: 'Alice' }),
    held: [{ score: 'S20' }], throw_in_visit: 0, visit_cap: 2 })
  assert.equal(l.darts, 'Ned S20')
  assert.equal(l.who, 'Alice')
  assert.equal(l.standing, false)
})

test('a decided round names the winner and still asks for the pull', () => {
  const l = bulloffLines({ state: st({ current: 1, current_player: 'Ned' }),
    preview_state: st({ is_over: true, winner: 'Alice', current_player: null }),
    held: [{ score: 'T20' }, { score: 'BULL' }], throw_in_visit: 0, visit_cap: 2 })
  assert.equal(l.who, 'Alice')
  assert.match(l.main, /throws first — pull the darts/)
  assert.equal(l.status, 'Alice throws first — pull the darts')
  assert.equal(l.darts, 'Ned T20 · Alice BULL')
})

test('nearest mode states its own rule; a committed dart drops the name labels', () => {
  const l = bulloffLines({ state: st({ mode: 'bulloff_nearest' }), preview_state: st({ mode: 'bulloff_nearest' }),
    held: [{ score: 'S20' }], throw_in_visit: 1, visit_cap: 1 })
  assert.match(l.rule, /closer to the centre/)
  assert.equal(l.darts, '')
})

test('three players: the words say the tied players, not both', () => {
  const st3 = { game: 'bulloff', mode: 'bulloff_official', players: ['a', 'b', 'c'], round: 1, current: 1,
    current_player: 'b', is_over: false, in_play: [1, 2, 0] }
  const l = bulloffLines({ state: st3, held: [{ score: 'S25' }, { score: 'BULL' }, { score: 'S5' }], visit_cap: 3, throw_in_visit: 0 } as any)
  assert.match(l.rule, /the tied players throw again/)
  assert.doesNotMatch(l.rule + l.main + l.status, /both/)
  assert.equal(l.darts, 'b S25 · c BULL · a S5')
  assert.match(l.main, /pull the darts/)
})
