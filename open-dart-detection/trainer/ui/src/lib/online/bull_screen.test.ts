import { test } from 'node:test'
import assert from 'node:assert/strict'
import { bullScreen, heldBullDart, type BullScreenInput } from './bull_screen.ts'

/** Seat 0 = Ann (this board), seat 1 = Bob. */
function view(over: Partial<BullScreenInput> = {}, bull: Record<string, unknown> | null = {}): BullScreenInput {
  return {
    online: { bound: true, slot: 0, bull: bull === null ? null : { round: 1, mine_in: false, opponent_in: false, ...bull } },
    state: { game: bull === null ? 'match501' : 'bulloff', players: ['Ann', 'Bob'], legs: [0, 0], darts: [0, 0] },
    held: [],
    ...over,
  }
}

test('no screen outside an online bull-off', () => {
  assert.equal(bullScreen({}), null)
  assert.equal(bullScreen({ online: { bound: false } }), null)
  assert.equal(bullScreen(view({}, null)), null)                 // a match with no bull-off behind it
  assert.equal(bullScreen({ ...view(), online: { bound: true, slot: null, bull: { round: 1 } } }), null)
})

test('round 1: one instruction — throw — and both lanes still to throw', () => {
  const s = bullScreen(view())!
  assert.equal(s.kind, 'bull')
  assert.equal(s.action, 'throw')
  assert.equal(s.headline, 'Throw one dart at the bull')
  assert.equal(s.rule, 'Closest to the centre throws first')
  assert.equal(s.round, 1)
  assert.deepEqual(s.lanes.map((l) => [l.name, l.you, l.state]), [['Ann', true, 'throw'], ['Bob', false, 'throw']])
  assert.equal(s.last, null)
  assert.equal(s.scoring, false)
  assert.equal(s.starts, null)
})

test('the opponent’s dart is in before mine: it shows as in, never what it scored', () => {
  const s = bullScreen(view({}, { opponent_in: true }))!
  assert.equal(s.action, 'throw')
  assert.deepEqual([s.lanes[1].state, s.lanes[1].score, s.lanes[1].mm, s.lanes[1].url], ['in', null, null, null])
  assert.match(s.detail, /Bob’s dart is in/)
})

test('my dart stands in the board: the instruction is to pull it, with what it scored', () => {
  const s = bullScreen(view({ held: [{ score: 'S13', confirmed: { x: 26.9, y: 6.2 } }] }))!
  assert.equal(s.action, 'pull')
  assert.equal(s.headline, 'Pull your dart')
  assert.deepEqual([s.lanes[0].state, s.lanes[0].score, s.lanes[0].mm], ['shown', 'S13', 27.6])
  assert.match(s.detail, /Wrong\? Tap here to see the board, then tap the dart/)
})

test('my dart is in and pulled: wait for the other player, by name', () => {
  const s = bullScreen(view({}, { mine_in: true }))!
  assert.equal(s.action, 'wait')
  assert.equal(s.headline, 'Wait for Bob')
  assert.equal(s.lanes[0].state, 'in')
  assert.equal(s.lanes[1].state, 'throw')
})

const TIED = { round: 1, darts: { '0': 'S13', '1': 'S6' }, mm: { '0': 27.6, '1': 28.5 },
  reason: 'the darts are too close to call (28 mm and 28 mm) — both throw again' }

test('a tied round is revealed: both darts, both distances, and why they throw again', () => {
  const s = bullScreen(view({}, { round: 2, last_round: TIED, rethrow_reason: TIED.reason }))!
  assert.equal(s.action, 'throw')
  assert.equal(s.headline, 'Throw again at the bull')
  assert.equal(s.round, 2)
  assert.ok(s.last)
  assert.equal(s.last!.round, 1)
  assert.equal(s.last!.reason, 'the darts are too close to call (28 mm and 28 mm)')
  assert.deepEqual(s.last!.lanes.map((l) => [l.name, l.state, l.score, l.mm]),
    [['Ann', 'shown', 'S13', 27.6], ['Bob', 'shown', 'S6', 28.5]])
})

test('the round is over and my dart of it still stands: pull it — then throw again', () => {
  const s = bullScreen(view({ held: [{ score: 'S13' }] },
    { round: 2, dart_round: 1, last_round: TIED, rethrow_reason: TIED.reason }))!
  assert.equal(s.action, 'pull')
  assert.equal(s.headline, 'Pull your dart')
  assert.match(s.detail, /Round 1 is over/)
  assert.match(s.detail, /throw again/)
  // the dart in the board is round 1's: it is not painted as round 2's
  assert.equal(s.lanes[0].state, 'throw')
})

test('my fresh dart of the NEW round is never taken for the old round’s', () => {
  // The board has not heard back from the hub yet (mine_in false), a tied round is on
  // screen, and a dart stands: only the round the board stamped on it tells the two apart.
  for (const dart_round of [2, undefined]) {
    const s = bullScreen(view({ held: [{ score: 'S6', confirmed: { x: 28.5, y: 0 } }] },
      { round: 2, dart_round, last_round: TIED }))!
    assert.equal(s.action, 'pull')
    assert.doesNotMatch(s.detail, /throw again/)
    assert.deepEqual([s.lanes[0].state, s.lanes[0].score], ['shown', 'S6'])
  }
})

const WON = { round: 2, darts: { '0': 'BULL', '1': '25' }, mm: { '0': 3.5, '1': 14.5 }, starter: 0, by: 'Ann' }

test('the bull is decided for me: both darts revealed, I throw first', () => {
  const s = bullScreen(view({ bull_result: WON }, null))!
  assert.equal(s.kind, 'handover')
  assert.equal(s.action, 'first')
  assert.equal(s.headline, 'You won the bull-off')
  assert.deepEqual(s.lanes.map((l) => [l.state, l.score, l.mm, l.best]),
    [['shown', 'BULL', 3.5, true], ['shown', '25', 14.5, false]])
  assert.match(s.detail, /You throw first/)
  assert.equal(s.scoring, false)
  assert.equal(s.starts, 'Ann starts')
})

test('the bull is decided for the other player: their name, and that I wait', () => {
  const s = bullScreen(view({ bull_result: { ...WON, starter: 1, by: 'Bob' } }, null))!
  assert.equal(s.action, 'second')
  assert.equal(s.headline, 'Bob won the bull-off')
  assert.match(s.detail, /Bob throws first\. Wait for Bob’s visit/)
  assert.equal(s.lanes[1].best, true)
  assert.equal(s.starts, 'Bob starts')
})

test('the decided bull-off names who starts, and scoring stays off until leg 1', () => {
  const mine = bullScreen(view({ bull_result: WON }, null))!
  assert.equal(mine.starts, 'Ann starts')
  assert.equal(mine.scoring, false)
  const theirs = bullScreen(view({ bull_result: { ...WON, starter: 1, by: 'Bob' } }, null))!
  assert.equal(theirs.headline, 'Bob won the bull-off')
  assert.equal(theirs.starts, 'Bob starts')
  const pulling = bullScreen(view({ bull_result: WON, awaiting_pull: true }, null))!
  assert.equal(pulling.starts, 'Ann starts')
  assert.equal(pulling.scoring, false)
})

test('decided, but my bull dart is still in the board: pull comes first', () => {
  const s = bullScreen(view({ bull_result: WON, awaiting_pull: true }, null))!
  assert.equal(s.kind, 'handover')
  assert.equal(s.action, 'pull')
  assert.equal(s.headline, 'Pull your dart')
  assert.match(s.detail, /You won the bull/)
})

test('the handover is gone the moment the leg has a dart', () => {
  assert.equal(bullScreen(view({ bull_result: WON, held: [{ score: 'T20' }] }, null)), null)
  assert.equal(bullScreen({ ...view({ bull_result: WON }, null),
    state: { game: 'match501', players: ['Ann', 'Bob'], legs: [0, 0], darts: [3, 0] } }), null)
  const v = view({ bull_result: WON }, null)
  v.online!.open_visit = { seat: 1, darts: [{ score: 'T20' }] }
  assert.equal(bullScreen(v), null)
  assert.equal(bullScreen({ ...view({ bull_result: WON }, null),
    state: { game: 'match501', players: ['Ann', 'Bob'], legs: [1, 0], darts: [0, 0] } }), null)
})

test('a picture of the opponent’s dart shows with the reveal of its round, never before', () => {
  const pics = (round: number, seat: number) => (seat === 1 ? `blob:r${round}` : null)
  // the open round: Bob's dart is in, its picture is held back
  const open = bullScreen(view({}, { round: 2, opponent_in: true, last_round: TIED }), pics)!
  assert.equal(open.lanes[1].url, null)
  assert.equal(open.last!.lanes[1].url, 'blob:r1')
  // decided: the deciding round's picture
  const done = bullScreen(view({ bull_result: { ...WON, starter: 1, by: 'Bob' } }, null), pics)!
  assert.equal(done.lanes[1].url, 'blob:r2')
  assert.equal(done.lanes[0].url, null)
})

test('a dart with no measured position has a score and no distance', () => {
  const s = bullScreen(view({ bull_result: { ...WON, mm: { '0': null, '1': 14.5 } } }, null))!
  assert.deepEqual([s.lanes[0].score, s.lanes[0].mm], ['BULL', null])
})

test('decided while my dart still stands: the reveal is now, not after the pull', () => {
  // The second dart decides the round the moment it lands, so it is always still in a board.
  const lost = { round: 1, darts: { '0': 'S19', '1': 'S14' }, mm: { '0': 97.3, '1': 24.8 }, starter: 1, by: 'Bob' }
  const s = bullScreen(view({ bull_result: lost, held: [{ score: 'S19' }] },
    { mine_in: true, opponent_in: true, decided: true, dart_round: 1 }),
    (r, seat) => 'blob:' + r + ':' + seat)!
  assert.equal(s.kind, 'handover')
  assert.equal(s.action, 'pull')
  assert.equal(s.headline, 'Pull your dart')
  assert.match(s.detail, /Bob won the bull and throws first/)
  assert.deepEqual(s.lanes.map((l) => [l.state, l.score, l.mm, l.best, l.url]),
    [['shown', 'S19', 97.3, false, 'blob:1:0'], ['shown', 'S14', 24.8, true, 'blob:1:1']])
  // pulled, the 501 not installed yet: the same reveal, now with who throws
  const p = bullScreen(view({ bull_result: lost }, { mine_in: true, opponent_in: true, decided: true }))!
  assert.equal(p.action, 'second')
  assert.equal(p.headline, 'Bob won the bull-off')
})

test('a bull not decided yet ignores a stale result of an earlier match', () => {
  const stale = { round: 1, darts: { '0': 'BULL', '1': '25' }, mm: { '0': 1, '1': 9 }, starter: 0, by: 'Ann' }
  assert.equal(bullScreen(view({ bull_result: stale }))!.kind, 'bull')
})

test('confirmed on the tablet is not pulled: the screen keeps asking for the pull', () => {
  // "Confirm visit" commits the dart locally (mine_in, nothing held); the hub has no pull yet.
  const s = bullScreen(view({}, { mine_in: true, opponent_in: true, mine_pulled: false, opponent_pulled: false }))!
  assert.equal(s.action, 'pull')
  assert.equal(s.headline, 'Pull your dart')
  assert.match(s.detail, /confirming on the tablet is not enough/)
  const last = bullScreen(view({}, { mine_in: true, opponent_in: true, mine_pulled: false, opponent_pulled: true }))!
  assert.equal(last.action, 'pull')
  assert.match(last.detail, /Bob has pulled/)
  // pulled: now the dart counts and the wait is the opponent's
  const w = bullScreen(view({}, { mine_in: true, opponent_in: false, mine_pulled: true }))!
  assert.equal(w.action, 'wait')
  assert.match(w.detail, /Your dart counts/)
  // a bridge before 0.2.33 sends no `mine_pulled`: never "pull" for ever
  assert.equal(bullScreen(view({}, { mine_in: true, opponent_in: false }))!.action, 'wait')
})

// --- three seats ----------------------------------------------
function view3(slot: number, bull: Record<string, unknown> | null, over: Partial<BullScreenInput> = {}): BullScreenInput {
  return {
    online: { bound: true, slot, bull: bull === null ? null : { round: 1, mine_in: false, opponent_in: false, ...bull } },
    state: { game: bull === null ? 'match501' : 'bulloff', players: ['ann', 'bob', 'cam'], legs: [0, 0, 0], darts: [0, 0, 0] },
    held: [],
    ...over,
  }
}

test('an out seat waits out of the bull-off, and the others throw again', () => {
  const s = bullScreen(view3(2, { round: 2, out: true, in_play: [0, 1], seats_in: [false, false, false],
    seats_pulled: [false, false, false],
    last_round: { round: 1, darts: { '0': '25', '1': '25', '2': 'MISS' }, mm: { '0': 9.5, '1': 9.5, '2': 180 },
                  reason: 'the darts are too close to call (9 / 9 mm) — ann and bob throw again' } }))!
  assert.equal(s.action, 'wait')
  assert.equal(s.headline, 'Out of the bull-off')
  assert.equal(s.detail, 'ann and bob throw again for first.')
  assert.deepEqual(s.lanes.map((l) => [l.name, l.state]), [['ann', 'throw'], ['bob', 'throw'], ['cam', 'out']])
  assert.deepEqual(s.last!.lanes.map((l) => [l.name, l.score]), [['ann', '25'], ['bob', '25'], ['cam', 'MISS']])
})

test('the reveal of three: a seat out of the deciding round reads out, not an empty dart', () => {
  const s = bullScreen(view3(1, null, {
    bull_result: { round: 2, darts: { '0': 'BULL', '1': '25', '2': null }, mm: { '0': 1.1, '1': 9.5, '2': null }, starter: 0, by: 'ann' },
  }))!
  assert.equal(s.action, 'second')
  assert.equal(s.headline, 'ann won the bull-off')
  assert.deepEqual(s.lanes.map((l) => [l.name, l.state, l.score]),
    [['ann', 'shown', 'BULL'], ['bob', 'shown', '25'], ['cam', 'out', null]])
})

test('three in the bull-off: my dart counts, waiting on the others by name', () => {
  const s = bullScreen(view3(0, { mine_in: true, mine_pulled: true, in_play: [0, 1, 2], out: false,
    seats_in: [true, true, false], seats_pulled: [true, false, false] }))!
  assert.equal(s.action, 'wait')
  assert.equal(s.headline, 'Wait for bob and cam')
  assert.deepEqual(s.lanes.map((l) => l.state), ['in', 'in', 'throw'])
})

test('three seats, the hub’s list unreadable: this seat waits out, and names nobody', () => {
  const s = bullScreen(view3(1, { round: 2, out: true, in_play: [], seats_in: [false, false, false], seats_pulled: [false, false, false] }))!
  assert.equal(s.headline, 'Out of the bull-off')
  assert.equal(s.detail, 'The others throw again for first.')
})

test('my own dart stays shown after my pull: score, distance and my picture', () => {
  const held = view({ held: [{ score: 'S20', confirmed: { x: 0, y: 30 } }] }, { mine_in: true })
  const mine = heldBullDart(held)!
  assert.deepEqual(mine, { round: 1, score: 'S20', mm: 30 })
  // pulled: the board holds no dart, the hub has it, the opponent has not thrown
  const waiting = bullScreen(view({ my_bull: mine }, { mine_in: true, mine_pulled: true }),
    (r, seat) => 'blob:' + r + ':' + seat)!
  assert.equal(waiting.action, 'wait')
  assert.deepEqual(waiting.lanes.map((l) => [l.state, l.score, l.mm, l.url]),
    [['shown', 'S20', 30, 'blob:1:0'], ['throw', null, null, null]])
  // the opponent's dart is in but its round is open: still nothing of theirs
  const both = bullScreen(view({ my_bull: mine }, { mine_in: true, mine_pulled: true, opponent_in: true }),
    (r, seat) => 'blob:' + r + ':' + seat)!
  assert.deepEqual(both.lanes[1], { ...both.lanes[1], state: 'in', score: null, mm: null, url: null })
  // a page that never saw the dart held (a reload) says only that it is in
  assert.equal(bullScreen(view({}, { mine_in: true, mine_pulled: true }))!.lanes[0].state, 'in')
  // a dart of the round before is not this round's
  assert.equal(bullScreen(view({ my_bull: mine }, { round: 2, mine_in: true, mine_pulled: true }))!.lanes[0].state, 'in')
  assert.equal(heldBullDart(view({ held: [{ score: 'S20' }] }, { round: 2, dart_round: 1 })), null)
  assert.equal(heldBullDart(view({ held: [{ score: 'S20' }] }, null)), null, 'a leg dart is not a bull dart')
})

/** The four /status envelopes of one online match: pending, one dart in, decided, leg 1. */
const pendingView = (): BullScreenInput => view()
const oneThrownView = (): BullScreenInput => view({}, { opponent_in: true })
const decidedView = (): BullScreenInput => view({ bull_result: { ...WON, starter: 1, by: 'Bob' } }, null)
const leg1View = (): BullScreenInput => ({
  ...view({ bull_result: { ...WON, starter: 1, by: 'Bob' } }, null),
  state: { game: 'match501', players: ['Ann', 'Bob'], legs: [0, 0], darts: [1, 0] },
})

test('phase a: bull-off pending maps to the open cover, scoring off', () => {
  const s = bullScreen(pendingView())!
  assert.equal(s.kind, 'bull')
  assert.equal(s.action, 'throw')
  assert.equal(s.scoring, false)
  assert.equal(s.starts, null)
})

test('phase b: one bull dart in still maps to the open cover, scoring off', () => {
  const s = bullScreen(oneThrownView())!
  assert.equal(s.kind, 'bull')
  assert.equal(s.scoring, false)
  assert.equal(s.starts, null)
  assert.equal(s.lanes[1].state, 'in')
})

test('phase c: decided maps to the handover, scoring still off, who starts named', () => {
  const s = bullScreen(decidedView())!
  assert.equal(s.kind, 'handover')
  assert.equal(s.headline, 'Bob won the bull-off')
  assert.equal(s.starts, 'Bob starts')
  assert.equal(s.scoring, false)
})

test('phase d: leg 1 with a dart maps to no bull-off screen', () => {
  assert.equal(bullScreen(leg1View()), null)
})

test('once I have pulled, the other player’s standing dart shows too — never before', () => {
  const pics = (r: number, seat: number) => 'blob:' + r + ':' + seat
  const seen = { '1': { score: 'S14', mm: 24.8 } }
  const s = bullScreen(view({}, { mine_in: true, mine_pulled: true, opponent_in: true, seen }), pics)!
  assert.equal(s.action, 'wait')
  assert.deepEqual([s.lanes[1].state, s.lanes[1].score, s.lanes[1].mm, s.lanes[1].url], ['shown', 'S14', 24.8, 'blob:1:1'])
  assert.match(s.detail, /Bob can still correct that dart/)
  // my dart is not pulled: nothing of theirs, whatever arrived
  for (const mine of [{ mine_in: false }, { mine_in: true, mine_pulled: false }]) {
    const hidden = bullScreen(view({}, { ...mine, opponent_in: true, seen }), pics)!
    assert.deepEqual([hidden.lanes[1].state, hidden.lanes[1].score, hidden.lanes[1].url], ['in', null, null])
  }
  const held = bullScreen(view({ held: [{ score: 'S20' }] }, { mine_in: true, opponent_in: true, seen }), pics)!
  assert.equal(held.lanes[1].state, 'in')
  // a bridge that sends no `seen` reads as before
  assert.equal(bullScreen(view({}, { mine_in: true, mine_pulled: true, opponent_in: true }))!.lanes[1].state, 'in')
})
