import { test } from 'node:test'
import assert from 'node:assert/strict'
import { skipPlayerShown } from './skip_player.ts'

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
