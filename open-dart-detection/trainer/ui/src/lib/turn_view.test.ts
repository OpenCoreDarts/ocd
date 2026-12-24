import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  bullAwaitsMyPull,
  pullKeyAwaited,
  addFullMsg, afterCommitMsg, applyTurnColor, legWonNotice, mySeat, opponentName, outOfTurnNote, throwerRemaining, turnView, visitBustedFor,
  type TurnViewInput,
} from './turn_view.ts'

function view(over: Partial<TurnViewInput> & { online?: any; state?: any } = {}): TurnViewInput {
  return {
    held: [],
    ...over,
    online: { bound: true, hub_status: 'live', name: 'Ann', slot: 0, is_my_turn: true, ...(over.online || {}) },
    state: {
      players: ['Ann', 'Bob'], remaining: [141, 441], legs: [0, 0], current: 0,
      display_current: 0, legs_to_win: 2, score: 141, ...(over.state || {}),
    },
  }
}

test('not bound: nothing to say', () => {
  assert.equal(turnView({ online: { bound: false } }).headline, '')
  assert.equal(turnView(null).headline, '')
})

test('my turn says so and unlocks the visit controls', () => {
  const t = turnView(view())
  assert.equal(t.tone, 'mine')
  assert.equal(t.headline, 'Your turn')
  assert.equal(t.lock, false)
  assert.equal(t.msg, null)
  // the legs are '(0)' / '(1)' on the cards and 'first to 2' is on the game line: no third copy
  // (the same fact is not said again)
  assert.equal(t.detail, '')
})

test('their turn names the opponent and locks the visit controls', () => {
  const t = turnView(view({ online: { is_my_turn: false }, state: { current: 1, display_current: 1 } }))
  assert.equal(t.tone, 'theirs')
  assert.equal(t.headline, 'Bob is throwing')
  assert.equal(t.detail, '', 'the WAIT box already says wait; the banner says only what is new')
  assert.equal(t.lock, true)
  assert.ok(t.msg && !/pull/.test(t.msg), 'a waiting player is never told to pull: ' + t.msg)
})

test('their darts standing after dart 3 = checking their darts, never "all good? just pull"', () => {
  const t = turnView(view({
    online: { is_my_turn: false, open_visit: { seat: 1, darts: [{}, {}, {}] } },
    state: { current: 0, display_current: 1 },
  }))
  assert.equal(t.headline, 'Bob is checking the darts')
  assert.match(t.msg || '', /your turn after the pull/)
})

test('mid-visit opponent shows which dart they are on', () => {
  const t = turnView(view({
    online: { is_my_turn: false, open_visit: { seat: 1, darts: [{}] } },
    state: { current: 1, display_current: 1 },
  }))
  assert.equal(t.headline, 'Bob is throwing · dart 2 of 3')
})

test('opponent bust is visible to the waiting player with THEIR remaining', () => {
  const t = turnView(view({
    online: { is_my_turn: false, open_visit: { seat: 1, darts: [{}, {}], busted: true } },
    state: { current: 0, display_current: 1, remaining: [141, 40] },
  }))
  assert.equal(t.headline, 'Bob busts — stays on 40')
})

test('hosted: the hub journal says the standing visit busted', () => {
  const t = turnView(view({
    online: { is_my_turn: false, open_visit: { seat: 1, darts: [{}, {}] } },
    state: { current: 0, display_current: 1, remaining: [141, 40] },
  }), { status: 'live', holder: 1, last_visit_busted: true })
  assert.equal(t.headline, 'Bob busts — stays on 40')
})

test('early darts are reassured, not hidden', () => {
  const t = turnView(view({ online: { is_my_turn: false, pending_early: 2 }, state: { current: 1, display_current: 1 } }))
  assert.match(t.detail, /2 darts held — count on your turn/)
  const c = turnView(view({ online: { is_my_turn: false, pending_early: 1, waiting_on: 'opponent_not_pulled' } }))
  assert.match(c.detail, /1 dart held — counts when Bob pulls/)
})

test('opponent board offline is said on the waiting screen (board field or hub seats)', () => {
  const a = turnView(view({ online: { is_my_turn: false, opponent_board: { seated: true, online: false } } }))
  assert.equal(a.tone, 'warn')
  assert.equal(a.headline, 'Bob’s board is not answering')
  const b = turnView(view({ online: { is_my_turn: false } }),
    { status: 'live', seats: [{ board_identity: 'board-a', online: true }, { board_identity: 'board-b', online: false }] })
  assert.equal(b.tone, 'warn')
  // online: null / absent is no information — not an outage
  const c = turnView(view({ online: { is_my_turn: false, opponent_board: { seated: true, online: null } } }),
    { status: 'live', seats: [{ board_identity: 'board-a' }, { board_identity: 'board-b' }] })
  assert.equal(c.tone, 'theirs')
})

test('the bridge’s waiting_on: not_pulled = checking, syncing = joining, waiting_for names them', () => {
  const t = turnView(view({ online: { is_my_turn: false, waiting_on: 'opponent_not_pulled', waiting_for: 'Ben' } }))
  assert.equal(t.headline, 'Ben is checking the darts')
  assert.equal(turnView(view({ online: { is_my_turn: null, waiting_on: 'syncing' } })).headline, 'Joining the match…')
  assert.equal(turnView(view({ online: { waiting_on: 'seat_lost' } })).tone, 'warn')
})

test('on my turn, the opponent’s bust that just closed is still said (last_visit)', () => {
  const t = turnView(view({
    online: { is_my_turn: true, last_visit: { seat: 1, darts: [{}, {}], busted: true } },
    state: { remaining: [141, 40] },
  }))
  assert.equal(t.headline, 'Your turn')
  assert.equal(t.detail, 'Bob busted — still on 40')
})

test('a dart lost out of turn is said while it is news; a parked one is said elsewhere', () => {
  const now = Date.now() / 1000
  const lost = view({ online: { is_my_turn: false, out_of_turn: { outcome: 'overflow', n: 1, at: now - 2 } } })
  assert.match(turnView(lost).detail, /did not count/)
  const old = view({ online: { is_my_turn: false, out_of_turn: { outcome: 'discarded', n: 1, at: now - 600 } } })
  assert.doesNotMatch(turnView(old).detail, /did not count/)
  assert.equal(outOfTurnNote(view({ online: { out_of_turn: { outcome: 'parked', at: 100 } } }), 101), '')
  assert.match(outOfTurnNote(view({ online: { out_of_turn: { outcome: 'no_tip', at: 100 } } }), 101), /could not be read/)
  assert.equal(outOfTurnNote(view({ online: { out_of_turn: { outcome: 'played', n: 1, at: 100 } } }), 101), 'Your early dart counts as dart 1.')
  assert.match(outOfTurnNote(view({ online: { out_of_turn: { outcome: 'leg_over', at: 100 } } }), 101), /that leg is over/)
  assert.match(outOfTurnNote(view({ online: { out_of_turn: { outcome: 'pulled', at: 100 } } }), 101), /pulled out/)
  assert.equal(outOfTurnNote(view({ online: { out_of_turn: { outcome: 'played', at: 100 } } }), 120), '', 'brief')
})

test('open match names the opponent who has no board yet', () => {
  const t = turnView(view({ online: { hub_status: 'open', is_my_turn: null } }),
    { status: 'open', seats: [{ board_identity: 'board-a' }, null] })
  assert.equal(t.headline, 'Waiting for Bob')
  assert.match(t.detail, /Bob has not put a board/)
})

test('ended match says who ended it, from the board or the hub', () => {
  assert.equal(turnView({ online: { bound: false, last_match: { status: 'voided', ended_by: 'Bob' } } }).headline,
    'Bob ended the match')
  assert.equal(turnView({ online: { bound: false } }, { status: 'voided' }).headline, 'The match was ended')
  assert.equal(turnView(view({ online: { hub_status: 'live' } }), { status: 'voided', voided_by_seat: 0 }).headline,
    'You ended the match')
})

test('match over names the winner from my side', () => {
  assert.equal(turnView(view({ online: { hub_status: 'done' }, state: { winner: 'Ann', is_over: true } })).headline,
    'You win the match')
  assert.equal(turnView(view({ online: { hub_status: 'done' }, state: { winner: 'Bob', is_over: true } })).headline,
    'Bob wins the match')
})

test('bust remaining is the THROWER’s, not the next player’s', () => {
  // after a bust cur has rotated to Bob (441) while Ann's darts still stand (display_current 0)
  assert.equal(throwerRemaining({ remaining: [141, 441], current: 1, display_current: 0, score: 441 }), 141)
  assert.equal(throwerRemaining({ score: 99 }), 99)
})

test('seat falls back to the name when the bridge has no slot yet', () => {
  assert.equal(mySeat(view({ online: { slot: null, name: 'bob' } })), 1)
  assert.equal(opponentName(view({ online: { slot: null, name: 'Bob' } })), 'Ann')
})

test('leg win: who won, the score, and who starts the next leg', () => {
  const v = view({ state: { legs: [1, 0], current: 1, display_current: 0 } })
  assert.equal(legWonNotice([0, 0], v), '🎉 You win leg 1 · 1–0 · Bob throws first in leg 2')
  const w = view({ online: { slot: 1, name: 'Bob' }, state: { legs: [1, 0], current: 1 } })
  assert.equal(legWonNotice([0, 0], w), '🎉 Ann wins leg 1 · 1–0 · you throw first in leg 2')
  assert.equal(legWonNotice(null, v), null, 'first view of a match never announces')
  assert.equal(legWonNotice([1, 0], v), null)
  const m = view({ state: { legs: [2, 0], legs_to_win: 2, current: 1 } })
  assert.equal(legWonNotice([1, 0], m), '🏆 You win the match 2–0!')
  const m2 = view({ online: { slot: 1, name: 'Bob' }, state: { legs: [2, 0], legs_to_win: 2 } })
  assert.equal(legWonNotice([1, 0], m2), '🏆 Ann wins the match 2–0!')
})

test('a busted card shows BUST, mine from the preview, theirs from the open visit', () => {
  assert.equal(visitBustedFor(view({ preview_busted: true }), 0), true)
  assert.equal(visitBustedFor(view({ online: { open_visit: { seat: 1, darts: [{}], busted: true } } }), 1), true)
  assert.equal(visitBustedFor(view(), 1), false)
})

test('the commit line online names the next thrower instead of "throw dart 1"', () => {
  assert.equal(afterCommitMsg(view()), 'visit locked — pull your darts, then it’s Bob’s turn')
  assert.equal(afterCommitMsg({ online: { bound: false } }), 'visit locked — pull, then throw dart 1')
})

test('online results link to the hub scoresheet — the board has no recap for online runs', async () => {
  const { onlineScoresheetHref } = await import('./turn_view.ts')
  assert.equal(onlineScoresheetHref('online-abc123', true), '/match/abc123')
  // the results screen's Standings button: the room's table, by the match id
  const { onlineStandingsHref } = await import('./turn_view.ts')
  assert.equal(onlineStandingsHref('online-abc123', true), '/match/abc123/standings')
  assert.equal(onlineStandingsHref('online-abc123', false, 'https://ocdarts.com/'), 'https://ocdarts.com/match/abc123/standings')
  assert.equal(onlineStandingsHref('run-17', true), '', 'an offline game keeps Leaderboards')
  assert.equal(onlineStandingsHref('online-abc123', false, ''), '', 'no hub known: Leaderboards')
  assert.equal(onlineScoresheetHref('online-abc123', false, 'https://ocdarts.com/'), 'https://ocdarts.com/match/abc123')
  assert.equal(onlineScoresheetHref('online-abc123', false, ''), '')
  assert.equal(onlineScoresheetHref('run-42', true), '')
})

test('leg won in review: the winner hears it at once and the line matches her card', () => {
  const v = view({
    held: [{}, {}, {}],
    state: { legs: [0, 0] },
    preview_state: { legs: [1, 0], current: 1, display_current: 0 },
  } as any)
  const t = turnView(v)
  assert.equal(t.headline, 'You win leg 1!')
  assert.equal(t.detail, 'Confirm, then pull — Bob throws first in leg 2')
  assert.equal(legWonNotice([0, 0], v), '🎉 You win leg 1 · 1–0 · Bob throws first in leg 2')
})

test('after Confirm visit the line says pull, not "Your turn"', () => {
  const t = turnView(view({ awaiting_pull: true } as any))
  assert.equal(t.headline, 'Pull your darts')
  assert.equal(t.detail, 'then it’s Bob’s turn')
})

test('a visit picked up part-way that is now full says pull — never "Your turn"', () => {
  const t = turnView(view({
    held: [{}, {}], throw_in_visit: 1,
    online: { slot: 0, resumed_darts: 1, open_visit: { seat: 0, darts: [{}, {}, {}] } },
  } as any))
  assert.equal(t.headline, 'Visit full — pull your darts')
})

test('a dart thrown into a leg that just ended is said on the leg line', () => {
  const t = turnView(view({
    online: { is_my_turn: false, open_visit: { seat: 1, darts: [{}, {}, {}], leg_won: true },
      out_of_turn: { outcome: 'leg_over', n: 1, at: Date.now() / 1000 } },
    state: { current: 0, display_current: 1 },
  }))
  assert.equal(t.headline, 'Bob takes the leg')
  assert.match(t.detail, /that leg is over/)
})


// --- the online bull-off  ----------------------------------------------

test('bull-off: my dart to throw, then held, then waiting for theirs', () => {
  const mine = turnView(view({ online: { is_my_turn: true, bull: { round: 1, mine_in: false, opponent_in: false } },
    state: { game: 'bulloff', remaining: [501, 501] } }))
  assert.equal(mine.tone, 'mine')
  // The line says what the bull-off screen says (lib/online/bull_screen): ONE instruction.
  // Online both boards throw at once and the darts stay hidden until both are in — the copy
  // says so every time, because the local bull-off works differently.
  assert.equal(mine.headline, 'Throw one dart at the bull')
  assert.match(mine.detail || '', /You both throw now, each at your own board\. Pull your dart to lock it in — both are shown when both are pulled/)
  assert.match(mine.detail || '', /Closest to the centre throws first/)
  assert.equal(mine.lock, false)
  const held = turnView(view({ held: [{}], online: { is_my_turn: true, bull: { round: 1 } } }))
  assert.equal(held.headline, 'Pull your dart')
  assert.equal(held.lock, false, 'the pull must stay usable')
  const theirs = turnView(view({ online: { is_my_turn: false, waiting_on: 'bull_waiting', waiting_for: 'Bob',
    bull: { round: 1, mine_in: true, opponent_in: false } } }))
  assert.equal(theirs.tone, 'theirs')
  assert.equal(theirs.headline, 'Wait for Bob')
  assert.match(theirs.detail || '', /Your dart counts\. Bob still has to throw/)
  assert.equal(theirs.lock, true)
  assert.match(theirs.msg || '', /waiting for Bob/)
  const both = turnView(view({ online: { is_my_turn: false, waiting_on: 'bull_waiting', waiting_for: 'Bob',
    bull: { round: 1, mine_in: true, opponent_in: true } } }))
  // both darts are in, Bob has not pulled his: the round is decided on the pulls
  assert.equal(both.headline, 'Wait for Bob')
  assert.match(both.detail || '', /it still has to be pulled/)
  const pulled = turnView(view({ online: { is_my_turn: false, waiting_on: 'bull_waiting', waiting_for: 'Bob',
    bull: { round: 1, mine_in: true, opponent_in: true, mine_pulled: true, opponent_pulled: true } } }))
  assert.equal(pulled.headline, 'Both darts are pulled')
})

test('bull-off: a re-throw says why and hands the dart back', () => {
  const reason = 'the darts are too close to call (28 mm and 28 mm) — both throw again'
  const t = turnView(view({ online: { is_my_turn: true,
    bull: { round: 2, mine_in: false, opponent_in: false, rethrow_reason: reason,
      last_round: { round: 1, darts: { '0': 'S13', '1': 'S6' }, mm: { '0': 27.6, '1': 28.5 }, reason } } } }))
  assert.equal(t.headline, 'Throw again at the bull')
  assert.match(t.detail, /Round 1: the darts are too close to call \(28 mm and 28 mm\)\./)
  assert.match(t.detail, /Closest to the centre throws first/)
  assert.equal(t.tone, 'mine')
})

test('a board in the live room twice is said, under the turn line that stays', () => {
  const seats = [{ board_identity: 'board-a', online: true }, { board_identity: 'board-b', online: true, connected_twice: true }]
  const t = turnView(view(), { status: 'live', seats })
  assert.equal(t.headline, 'Your turn', 'whose turn it is stays the big line')
  assert.equal(t.lock, false)
  assert.match(t.detail, /Bob’s board is in the live room twice/)
  const mine = turnView(view(), { status: 'live', seats: [{ board_identity: 'board-a', connected_twice: true }, seats[0]] })
  assert.match(mine.detail, /Your board is in the live room twice/)
  assert.doesNotMatch(turnView(view(), { status: 'live', seats: [seats[0], seats[0]] }).detail, /twice/)
})

// ---- the bull-off's way out ---------------------------------

const bullView = (bull: Record<string, unknown> | null, held: unknown[] = []) => ({
  held,
  online: { bound: true, hub_status: 'live', bull } as any,
})

test('bullAwaitsMyPull: my dart is in, the hub has no pull from me, nothing held here', () => {
  // the board never saw the pull, the match waited on it forever, and the
  // screen offered no key for it.
  assert.equal(bullAwaitsMyPull(bullView({ mine_in: true, mine_pulled: false })), true)
})

test('bullAwaitsMyPull: a held dart too — the bull-off has no OK, the pull is the confirm', () => {
  // the bull-off lifecycle is throw, then dart in, then pulled.
  assert.equal(bullAwaitsMyPull(bullView({ mine_in: true, mine_pulled: false }, [{}])), true)
})

test('bullAwaitsMyPull: not once pulled, not before the throw', () => {
  assert.equal(bullAwaitsMyPull(bullView({ mine_in: true, mine_pulled: true })), false)
  assert.equal(bullAwaitsMyPull(bullView({ mine_in: false, mine_pulled: false })), false)
  assert.equal(bullAwaitsMyPull(bullView(null)), false)
  assert.equal(bullAwaitsMyPull(null), false)
})

// --- three seats: the bridge's /status for n > 2 -------------
/** cam's board (seat 2). ann has thrown dart 3: the engine's `current` already names bob, ann's
 *  darts still stand — the bridge says `waiting_for: 'ann'` (the holder) and `other_boards`. */
function three(over: { online?: any; state?: any } = {}): TurnViewInput {
  return {
    held: [],
    online: {
      bound: true, hub_status: 'live', name: 'cam', slot: 2, is_my_turn: false,
      waiting_on: 'opponent_not_pulled', waiting_for: 'ann',
      open_visit: { seat: 0, darts: [{ score: 'T20' }, { score: 'T20' }, { score: 'T20' }] },
      other_boards: [{ seat: 0, name: 'ann', seated: true, online: true, last_seen: null },
                     { seat: 1, name: 'bob', seated: true, online: true, last_seen: null }],
      ...(over.online || {}),
    },
    state: {
      players: ['ann', 'bob', 'cam'], remaining: [321, 501, 501], legs: [0, 0, 0], current: 1,
      display_current: 0, legs_to_win: 1, score: 501, ...(over.state || {}),
    },
  }
}

test('turn view waits on the holder of three', () => {
  const t = turnView(three())
  assert.equal(t.tone, 'theirs')
  assert.equal(t.headline, 'ann is checking the darts')
  assert.equal(t.detail, 'bob throws next, once ann pulls.')
  assert.equal(t.lock, true)
  // ann pulled, bob is throwing: the holder is bob now, and cam is not next to nobody
  const b = turnView(three({ online: { waiting_on: 'opponent_throwing', waiting_for: 'bob',
    open_visit: { seat: 1, darts: [{ score: 'S5' }] } }, state: { current: 1, display_current: 1 } }))
  assert.equal(b.headline, 'bob is throwing · dart 2 of 3')
  // bob's visit is over: cam is next, and is told so
  const c = turnView(three({ online: { waiting_for: 'bob', open_visit: { seat: 1, darts: [{}, {}, {}] } },
    state: { current: 2, display_current: 1 } }))
  assert.equal(c.headline, 'bob is checking the darts')
  assert.equal(c.detail, 'Your turn as soon as bob pulls.')
  // my own visit: after the pull it is the next seat's turn — ann, round the table
  assert.equal(opponentName(three({ online: { is_my_turn: true, waiting_on: null, waiting_for: null } })), 'ann')
  assert.equal(mySeat(three()), 2)
})

test('a board of three that is not answering is the holder’s, read from other_boards', () => {
  const t = turnView(three({ online: { waiting_on: 'opponent_throwing', open_visit: { seat: 0, darts: [] },
    other_boards: [{ seat: 0, name: 'ann', seated: true, online: false, last_seen: null },
                   { seat: 1, name: 'bob', seated: true, online: true, last_seen: null }] },
  state: { current: 0, display_current: 0 } }))
  assert.equal(t.headline, 'ann’s board is not answering')
})

test('a leg won among three names its winner, the legs in seat order', () => {
  const v = three({ state: { legs: [0, 0, 1], current: 0, legs_to_win: 2 } })
  assert.equal(legWonNotice([0, 0, 0], v), '🎉 You win leg 1 · 0–0–1 · ann throws first in leg 2')
})

test('a board of three while the match is open: no game yet, still three seats', () => {
  const t = turnView({
    held: [],
    online: { bound: true, hub_status: 'open', name: 'cam', slot: 2, is_my_turn: false, waiting_on: 'opponent_joining',
      waiting_for: null,
      other_boards: [{ seat: 0, name: null, seated: false, online: null, last_seen: null },
                     { seat: 1, name: null, seated: false, online: null, last_seen: null }] },
    state: null,
  }, { status: 'open', players: ['ann', 'bob', 'cam'], seats: [{ board_identity: 'board-a' }, null, { board_identity: 'board-c' }] })
  assert.equal(t.headline, 'Waiting for the other players')
  assert.equal(t.detail, 'bob has not put a board in this match yet.')
  const lan = turnView({ held: [], online: { bound: true, hub_status: 'open', name: 'cam', slot: 2, is_my_turn: false,
    other_boards: [{ seat: 0 }, { seat: 1 }] }, state: null })
  assert.equal(lan.headline, 'Waiting for the other players')
  assert.equal(lan.detail, 'The match starts when every board is in.')
})

// The engine keeps `current` on the holder after a bust or a short visit until the commit: the
// next thrower is then the seat after the holder, never "me" by default.
function bustBy(me: number, holder: number, over: { online?: any; state?: any } = {}): TurnViewInput {
  const names = ['ann', 'bob', 'cam']
  return three({
    online: { name: names[me], slot: me, waiting_on: 'opponent_not_pulled', waiting_for: names[holder],
      open_visit: { seat: holder, darts: [{ score: 'D16' }], busted: true }, ...(over.online || {}) },
    state: { current: holder, display_current: holder, remaining: [301, 20, 501], ...(over.state || {}) },
  })
}

test('a bust among three: someone else is next — named, not "your turn"', () => {
  const t = turnView(bustBy(0, 1))
  assert.equal(t.headline, 'bob busts — stays on 20')
  assert.equal(t.detail, 'That visit does not count. cam throws next, once bob pulls.')
  assert.notEqual(t.msg, 'your turn after the pull')
})

test('a bust among three: I am next', () => {
  const t = turnView(bustBy(2, 1))
  assert.equal(t.detail, 'That visit does not count. Your turn once bob pulls.')
  assert.equal(t.msg, 'your turn after the pull')
})

test('a short visit among three: the next thrower is the seat after the holder', () => {
  const short = (me: number) => turnView(bustBy(me, 1, { online: { open_visit: { seat: 1, darts: [{ score: 'S5' }] },
    pending_early: 1 } }))
  const other = short(0)
  assert.equal(other.headline, 'bob is checking the darts')
  assert.equal(other.detail, 'cam throws next, once bob pulls. 1 dart held — counts on your turn.')
  const mine = short(2)
  assert.equal(mine.detail, 'Your turn as soon as bob pulls. 1 dart held — counts when bob pulls.')
})

test('pullKeyAwaited: a reverted visit confirmed on a board that does not read empty', () => {
  assert.equal(pullKeyAwaited({ pull_owed: true }), true)
  assert.equal(pullKeyAwaited({ pull_owed: false }), false)
  assert.equal(pullKeyAwaited({}), false)
  assert.equal(pullKeyAwaited(null), false)
})

test('pullKeyAwaited: the bull-off dart that is in and not pulled still counts', () => {
  assert.equal(pullKeyAwaited(bullView({ mine_in: true, mine_pulled: false })), true)
  assert.equal(pullKeyAwaited(bullView({ mine_in: true, mine_pulled: true })), false)
})

test('another player took their pull back: the board says wait and locks, even on "my turn"', () => {
  const t = turnView(view({ online: { is_my_turn: true, taken_back: { by: 'Ben', seat: 1 } } }))
  assert.equal(t.headline, 'Ben took their pull back — wait')
  assert.equal(t.lock, true)
  assert.equal(t.tone, 'theirs')
  assert.equal(t.msg, 'waiting for Ben to pull')
})

test('no pull taken back: the turn line is what it was', () => {
  assert.equal(turnView(view({ online: { is_my_turn: true, taken_back: null } })).headline, 'Your turn')
})

test('addFullMsg: a visit confirmed in full asks for the pull, a full card for a phantom', () => {
  assert.equal(addFullMsg({ heldN: 0, committed: 3, cap: 3 }, null),
    'visit is full — pull the darts off the board, then throw')
  assert.equal(addFullMsg({ heldN: 1, committed: 2, cap: 3 }, null),
    'visit is full — phantom the miss-detection first, then ➕ Dart')
  assert.equal(addFullMsg({ heldN: 3, committed: 0, cap: 3 }, null),
    'visit is full — phantom the miss-detection first, then ➕ Dart')
  assert.equal(addFullMsg({ heldN: 1, committed: 1, cap: 3 }, null), null)
  assert.equal(addFullMsg({ heldN: 0, committed: 3, cap: 3 }, view()),     // online: the pull, then their turn
    'visit is full — pull your darts — then it’s Bob’s turn')
})

/** The status cell, as far as the colour attribute: node --test has no document. */
function turnCell() {
  const attrs: Record<string, string> = {}
  return {
    getAttribute(attr: string) { return Object.prototype.hasOwnProperty.call(attrs, attr) ? attrs[attr]! : null },
    setAttribute(attr: string, value: string) { attrs[attr] = value },
    removeAttribute(attr: string) { delete attrs[attr] },
  }
}

test('a shared board names the local player', () => {
  // Ann's board also holds Max (seats 0 and 2). The engine seat is Max, so the line names him
  // and carries his colour for the status cell (data-turn-color).
  const max = '#6789ab'
  const shared = (over: { online?: any; state?: any } = {}) => view({
    online: {
      name: 'Ann', slot: 0, is_my_turn: true,
      local_slots: [0, 2], player_colors: ['#aa1122', '#334455', max],
      ...(over.online || {}),
    },
    state: {
      players: ['Ann', 'Bob', 'Max'], remaining: [501, 501, 320], legs: [0, 0, 0],
      current: 2, display_current: 2, legs_to_win: 2, score: 320,
      ...(over.state || {}),
    },
  })
  const cell = turnCell()
  const t = turnView(shared())
  applyTurnColor(cell, t)
  assert.equal(t.headline, "Max's turn")
  assert.equal(t.color, max)
  assert.equal(cell.getAttribute('data-turn-color'), max)
  const bull = turnView(shared({
    online: { bull: { round: 1, mine_in: false, opponent_in: false } },
  }))
  applyTurnColor(cell, bull)
  assert.equal(bull.headline, 'Bull-off: Max throws')
  assert.equal(bull.color, max)
  assert.equal(cell.getAttribute('data-turn-color'), max)
  const hand = turnView(shared({
    online: {
      local_handover: 'Max',
      last_visit: { seat: 1, darts: [{}, {}], busted: true },
    },
    state: { remaining: [501, 40, 320] },
  }))
  assert.equal(hand.headline, "Max's turn")
  assert.ok(hand.detail.startsWith('Next at this board: Max'), hand.detail)
  assert.match(hand.detail, /Bob busted — still on 40/)
})

test('a shared board keeps the handover when another board is in the live room twice', () => {
  const t = turnView(view({
    online: {
      name: 'Ann', slot: 0, is_my_turn: true,
      local_slots: [0, 2], local_handover: 'Max',
      last_visit: { seat: 1, darts: [{}, {}], busted: true },
    },
    state: {
      players: ['Ann', 'Bob', 'Max'], remaining: [501, 40, 320], legs: [0, 0, 0],
      current: 2, display_current: 2,
    },
  }), {
    status: 'live',
    seats: [
      { board_identity: 'board-a', online: true },
      { board_identity: 'board-b', online: true, connected_twice: true },
      { board_identity: 'board-c', online: true },
    ],
  })
  assert.ok(t.detail.startsWith('Next at this board: Max'), t.detail)
  assert.match(t.detail, /Bob busted — still on 40/)
  assert.match(t.detail, /twice/)
  assert.equal(t.say, t.detail)
  assert.notEqual(t.say, 'Bob’s board is in the live room twice')
  assert.match(t.detail, /still on 40\. Bob’s board is in the live room twice/)
})

test('a bull-off on a shared board keeps who throws when another board is in twice', () => {
  const t = turnView(view({
    online: {
      name: 'Ann', slot: 0, is_my_turn: true,
      local_slots: [0, 2],
      bull: { round: 1, mine_in: false, opponent_in: false },
    },
    state: {
      players: ['Ann', 'Bob', 'Max'], remaining: [501, 501, 501], legs: [0, 0, 0],
      current: 2, display_current: 2,
    },
  }), {
    status: 'live',
    seats: [
      { board_identity: 'board-a', online: true },
      { board_identity: 'board-b', online: true, connected_twice: true },
      { board_identity: 'board-c', online: true },
    ],
  })
  assert.equal(t.headline, 'Bull-off: Max throws')
  assert.ok(t.say && t.say.startsWith('Bull-off: Max throws'), t.say)
  assert.match(t.say || '', /Bull-off: Max throws\. Bob’s board is in the live room twice/)
  assert.match(t.detail, /You all throw now/)
  assert.match(t.detail, /Closest to the centre throws first\. Bob’s board is in the live room twice/)
})

test('a one-seat board still says Your turn', () => {
  const t = turnView(view({ online: { is_my_turn: true } }))
  assert.equal(t.headline, 'Your turn')
})

test('the status cell says the turn once: what the other player is doing, or news on my turn', () => {
  // The banner over the panel is gone; `say` is the cell's
  // sentence, so the waiting board learns who throws and what happened there
  const throwing = turnView(view({ online: { is_my_turn: false, open_visit: { seat: 1, darts: [{}] } },
    state: { current: 1, display_current: 1 } }))
  assert.equal(throwing.say, 'Bob is throwing · dart 2 of 3')
  const checking = turnView(view({ online: { is_my_turn: false, open_visit: { seat: 1, darts: [{}, {}, {}] } },
    state: { current: 0, display_current: 1 } }))
  assert.equal(checking.say, 'Bob is checking the darts')
  const early = turnView(view({ online: { is_my_turn: false, pending_early: 1, open_visit: { seat: 1, darts: [{}] } },
    state: { current: 1, display_current: 1 } }))
  assert.match(early.say || '', /1 dart held — counts/, 'a dart this board holds outranks the opponent news')
  assert.equal(turnView(view()).say, '', 'my own turn with nothing new: the normal chain owns the cell')
  const back = turnView(view({ online: { is_my_turn: true, taken_back: { by: 'Ben', seat: 1 } } }))
  assert.equal(back.say, 'Ben took their pull back')
})
