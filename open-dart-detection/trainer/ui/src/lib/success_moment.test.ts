import { test } from 'node:test'
import assert from 'node:assert/strict'
import { successTracker, successCard, successMoment, SUCCESS_MS } from './success_moment.ts'

test('the success moment fires once on the finish verdict, not on other darts', () => {
  const t = successTracker()
  assert.equal(t({ preview_success: false }), false)      // dart 1 on the way
  assert.equal(t({ preview_success: false }), false)      // dart 2 on the way
  assert.equal(t({ preview_success: true }), true)        // the checkout
  assert.equal(t({ preview_success: true }), false)       // the same held darts, repainted
  assert.equal(t({}), false)                              // a lean tick says nothing
  assert.equal(t({ preview_success: true }), false)       // still the same event
  assert.equal(t({ preview_success: false }), false)      // the pull cleared the visit
  assert.equal(t({ preview_success: true }), true)        // the next checkout fires again
})

test('a bust, no view or an older board never fire', () => {
  const t = successTracker()
  assert.equal(t(null), false)
  assert.equal(t(undefined), false)
  assert.equal(t({ preview_success: null }), false)
  assert.equal(t({ preview_success: false }), false)
})

// ── The moment: which card, how long, and the auto-commit path ──────────────

test('the match-winning dart lights the WINNER\'s card — no card is on turn once it is over', () => {
  const before = { players: ['Ann', 'Bob'], current: 1, display_current: 1, is_over: false }
  const after = { players: ['Ann', 'Bob'], current: 1, is_over: true, winner: 'Bob' }
  assert.equal(successCard(before, after), 1)
  // a 2v2 side card: the game's own winner_team
  assert.equal(successCard({ teams: [['A', 'C'], ['B', 'D']], current_team: 0 },
    { teams: [['A', 'C'], ['B', 'D']], is_over: true, winner_team: 1, winner: 'B + D' }), 1)
  // a draw names nobody: no card
  assert.equal(successCard(before, { players: ['Ann', 'Bob'], is_over: true, winner: null }), null)
})

test('a win shared on the last dart lights the thrower who caught up, not the first winner', () => {
  const players = ['Ann', 'Bob', 'Cat']
  const after = (winners: string[]) => ({ players, is_over: true, winner: winners[0], winners })
  assert.equal(successCard({ players, current: 2, is_over: false }, after(['Ann', 'Cat'])), 2)
  assert.equal(successCard({ players, current: 1, is_over: false }, after(['Ann', 'Cat'])), 0)
})

test('a leg won mid-match lights the THROWER\'s card, not the next leg\'s starter', () => {
  // the preview is already the next leg, where Ann (seat 0) throws first
  const before = { players: ['Ann', 'Bob'], current: 1, display_current: 1, is_over: false }
  const after = { players: ['Ann', 'Bob'], current: 0, display_current: 0, is_over: false }
  assert.equal(successCard(before, after), 1)
  assert.equal(successCard({ teams: [['A', 'C'], ['B', 'D']], current_team: 1 },
    { teams: [['A', 'C'], ['B', 'D']], current_team: 0, is_over: false }), 1)
  assert.equal(successCard(undefined, after), null)
})

test('one event, one pulse: a repaint inside the 800 ms resumes it, never restarts it', () => {
  const m = successMoment()
  const st0 = { players: ['Ann', 'Bob'], current: 1, display_current: 1, is_over: false }
  const won = { players: ['Ann', 'Bob'], current: 1, is_over: true, winner: 'Bob' }
  assert.equal(m.onView({ batch: true, preview_success: false, state: st0, preview_state: st0 }, undefined, 0), false)
  assert.equal(m.active(10), null)
  assert.equal(m.onView({ batch: true, preview_success: true, state: st0, preview_state: won }, st0, 1000), true)
  assert.deepEqual(m.active(1000), { card: 1, elapsed: 0 })
  // the next poll repaints the cards 300 ms later: same event, the pulse is 300 ms in
  assert.equal(m.onView({ batch: true, preview_success: true, state: st0, preview_state: won }, st0, 1300), false)
  assert.deepEqual(m.active(1300), { card: 1, elapsed: 300 })
  assert.equal(m.active(1000 + SUCCESS_MS), null)        // over: a later repaint marks nothing
})

test('auto-commit: the board\'s stamped event fires it, once; a batch commit does not fire again', () => {
  const m = successMoment()
  const st0 = { players: ['Ann'], current: 0, is_over: false }
  const won = { players: ['Ann'], current: 0, is_over: true, winner: 'Ann' }
  assert.equal(m.onView({ batch: false, throws_in_session: 0, state: st0 }, undefined, 0), false)
  m.arm([{ type: 'score_update' }])
  assert.equal(m.onView({ batch: false, throws_in_session: 1, state: st0 }, st0, 50), false)   // a dart on the way
  m.arm([{ type: 'game_over', success: true }])
  assert.equal(m.onView({ batch: false, throws_in_session: 2, state: won }, st0, 100), true)   // the checkout
  assert.deepEqual(m.active(100), { card: 0, elapsed: 0 })
  assert.equal(m.onView({ batch: false, throws_in_session: 2, state: won }, won, 400), false)  // the next tick
  // batch review pulsed at the preview already: the commit's stamped events stay quiet
  const b = successMoment()
  b.onView({ batch: true, preview_success: false, throws_in_session: 0, state: st0 }, undefined, 0)
  b.arm([{ type: 'game_over', success: true }])
  assert.equal(b.onView({ batch: true, preview_success: false, throws_in_session: 3, state: won }, st0, 10), false)
  // a bust is never stamped
  b.arm([{ type: 'bust' }])
  assert.equal(b.onView({ batch: false, throws_in_session: 4, state: st0 }, st0, 50), false)
})

test('re-served events never pulse: a reload, a later catch-up, a reloaded batch tablet', () => {
  const st0 = { players: ['Ann'], current: 0, is_over: false }
  const won = { players: ['Ann'], current: 0, is_over: true, winner: 'Ann' }
  // a reload/resume announces the board's last events before the first view: no pulse
  const r = successMoment()
  r.arm([{ type: 'game_over', success: true }])
  assert.equal(r.onView({ batch: false, throws_in_session: 2, state: won }, undefined, 0), false)
  // a batch tablet reloading after a committed checkout (its first announce cannot know the mode)
  const b = successMoment()
  b.onView({ batch: true, throws_in_session: 2, state: won }, undefined, 0)
  b.arm([{ type: 'game_over', success: true }])
  assert.equal(b.onView({ batch: true, throws_in_session: 2, state: won }, won, 10), false)
  // live: fires once; the same events re-served by a later catch-up (same committed dart) do not
  const m = successMoment()
  m.onView({ batch: false, throws_in_session: 1, state: st0 }, undefined, 0)
  m.arm([{ type: 'round_complete', success: true }])
  assert.equal(m.onView({ batch: false, throws_in_session: 2, state: st0 }, st0, 100), true)
  m.onView({}, undefined, 200)                                      // a lean tick in between
  m.arm([{ type: 'round_complete', success: true }])
  assert.equal(m.onView({ batch: false, throws_in_session: 2, state: st0 }, st0, 2000), false)
  // undo, then the checkout again: a new committed dart, a new pulse
  m.onView({ batch: false, throws_in_session: 1, state: st0 }, st0, 3000)
  m.arm([{ type: 'round_complete', success: true }])
  assert.equal(m.onView({ batch: false, throws_in_session: 2, state: st0 }, st0, 4000), true)
})


test('a finish for 3rd place that ends the game lights that player, not the winner', () => {
  const players = ['ann', 'bob', 'cat', 'dan']
  const before = { players, current: 3, winner: 'ann', is_over: false, playing_for: { place: 3 } }
  assert.equal(successCard(before, { players, current: 3, winner: 'ann', is_over: true }), 3)
})
