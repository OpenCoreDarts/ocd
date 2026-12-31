import { test } from 'node:test'
import assert from 'node:assert/strict'
import { canJoin, joinNote, joinOut, joinedMsg, sitOutKey, sitOutMsg, skipPlayerShown, undoSkipShown } from './skip_player.ts'

const ready = {
  state: { can_skip: true },
  is_over: false,
  throw_in_visit: 0,
  held: [],
  disputed: false,
  resumable: false,
}

test('Skip player shows after an auto-pull even while revert is offered', () => {
  // After auto-pull: resumable is true, the new visit has no darts held. Skip is restored.
  assert.equal(skipPlayerShown({ ...ready, resumable: true }, false), true)
})

test('Skip player hides once a dart is in the visit or held, and when disputed or over', () => {
  assert.equal(skipPlayerShown(ready, false), true)
  assert.equal(skipPlayerShown({ ...ready, throw_in_visit: 1 }, false), false)
  assert.equal(skipPlayerShown({ ...ready, held: [{}] }, false), false)
  assert.equal(skipPlayerShown({ ...ready, disputed: true }, false), false)
  assert.equal(skipPlayerShown({ ...ready, is_over: true }, false), false)
  assert.equal(skipPlayerShown({ ...ready, state: { can_skip: false } }, false), false)
  assert.equal(skipPlayerShown(ready, true), false)
})

test('Undo skip shows where Skip does, only while there is a skip to take back', () => {
  const after = { ...ready, state: { can_skip: true, can_undo_skip: true } }
  assert.equal(undoSkipShown(after, false), true)
  assert.equal(undoSkipShown({ ...after, state: { can_skip: false, can_undo_skip: true } }, false), true,
    'the switch for Skip player has no say in taking one back')
  assert.equal(undoSkipShown(ready, false), false)
  for (const no of [{ throw_in_visit: 1 }, { held: [{}] }, { disputed: true }, { is_over: true }]) {
    assert.equal(undoSkipShown({ ...after, ...no }, false), false, JSON.stringify(no))
  }
  assert.equal(undoSkipShown(after, true), false)
})

test('a player can sit out or come back when the game says so', () => {
  const s = { sitting_out: [1], can_sit_out: [1, 2] }
  assert.deepEqual(sitOutKey(s, 2, false), { text: 'Sit out', sitting: true })
  assert.deepEqual(sitOutKey(s, 1, false), { text: 'Back in', sitting: false })
  assert.equal(sitOutKey(s, 0, false), null, 'the player who throws')
  assert.equal(sitOutKey(s, 2, true), null, 'never in an online match')
  assert.equal(sitOutKey({}, 0, false), null, 'a game without it')
  assert.equal(sitOutKey(null, 0, false), null)
})

test('the line after a change says who is out, and who throws if that moved', () => {
  assert.equal(sitOutMsg('Bob', true, null), 'Bob sits out. Tap the card to come back.')
  assert.equal(sitOutMsg('Bob', true, 'Cat'), 'Bob sits out — Cat to throw')
  assert.equal(sitOutMsg('Bob', false, null), 'Bob is back in')
  assert.equal(sitOutMsg('Bob', false, 'Bob'), 'Bob is back in — Bob to throw')
})

test('somebody can join while the game says on which score, on a page that starts games', () => {
  assert.equal(canJoin({ join_on: 441 }, false, true), true)
  assert.equal(canJoin({ join_on: 441 }, true, true), false, 'an online match')
  assert.equal(canJoin({ join_on: 441 }, false, false), false, 'a hosted page')
  assert.equal(canJoin({}, false, true), false, 'somebody has finished, or another game')
  assert.equal(canJoin(null, false, true), false)
})

test('joining says the score, the turn and what it is not counted for', () => {
  assert.equal(joinNote(441), 'The new player starts on 441, the most anybody still has, and throws last in the round. '
    + 'This game does not count for their statistics.')
  assert.equal(joinedMsg('Dan', 441), 'Dan joins on 441 and throws last in the round')
  assert.equal(joinedMsg('Dan', 441, false), 'Dan joins on 441, straight out, and throws last in the round')
  assert.equal(joinedMsg('Dan', 441, true), 'Dan joins on 441, double out, and throws last in the round')
})

test('a new player finishes like the game, by their own rule, or as somebody taps for them', () => {
  const outs = (...o: string[]) => ({ per_player: o.map((out) => ({ out })) })
  assert.equal(joinOut(outs('straight', 'straight'), undefined, null), false)
  assert.equal(joinOut(outs('straight', 'double'), undefined, null), true, 'mixed: the usual one')
  assert.equal(joinOut(outs('double', 'double'), false, null), false, 'what they had last time')
  assert.equal(joinOut(outs('double', 'double'), false, true), true, 'a tap on the screen decides')
})
