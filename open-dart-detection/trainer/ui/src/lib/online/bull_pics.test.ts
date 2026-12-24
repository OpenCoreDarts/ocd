import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createBullPics } from './bull_pics.ts'

function make() {
  const revoked: string[] = []
  const p = createBullPics({ ownBoard: 'board-mine', revoke: (u) => revoked.push(u) })
  p.setSeat(0)
  return { p, revoked }
}
const meta = (over: Record<string, unknown> = {}) => ({ bull: 1, seat: 1, from: 'board-theirs', ...over })

test('the opponent’s bull dart is kept under its round', () => {
  const { p } = make()
  assert.equal(p.onCrop(meta(), 'blob:a'), true)
  assert.equal(p.get(1, 1), 'blob:a')
  assert.equal(p.get(1, 0), null)
  assert.equal(p.get(2, 1), null)
})

test('a close-up that is no bull dart is not this store’s', () => {
  const { p } = make()
  assert.equal(p.onCrop(meta({ bull: undefined }), 'blob:a'), false)
  assert.equal(p.onCrop(meta({ bull: 0 }), 'blob:a'), false)
  assert.equal(p.onCrop(meta({ bull: 1.5 }), 'blob:a'), false)
})

test('another board cannot claim my seat, and a sender that is no board is refused', () => {
  const { p } = make()
  assert.equal(p.onCrop(meta({ seat: 0 }), 'blob:a'), false)
  assert.equal(p.onCrop(meta({ from: 'spec.abc' }), 'blob:a'), false)
  assert.equal(p.onCrop(meta({ from: '' }), 'blob:b'), true)        // the SDK may name no sender
  // without a seat of my own nothing can be told apart
  const q = createBullPics({ ownBoard: 'board-mine', revoke: () => {} })
  assert.equal(q.onCrop(meta(), 'blob:a'), false)
})

test('my own board\'s picture is kept under MY seat: the reveal shows both darts', () => {
  const { p } = make()
  assert.equal(p.onCrop(meta({ from: 'board-mine', seat: 0 }), 'blob:mine'), true)
  assert.equal(p.onCrop(meta(), 'blob:theirs'), true)
  assert.equal(p.get(1, 0), 'blob:mine')
  assert.equal(p.get(1, 1), 'blob:theirs')
})

test('a corrected dart replaces its picture and the old one is let go', () => {
  const { p, revoked } = make()
  p.onCrop(meta(), 'blob:a')
  p.onCrop(meta(), 'blob:b')
  assert.equal(p.get(1, 1), 'blob:b')
  assert.deepEqual(revoked, ['blob:a'])
})

test('only the last rounds are kept, and leaving the match lets go of all', () => {
  const { p, revoked } = make()
  for (const r of [1, 2, 3, 4]) p.onCrop(meta({ bull: r }), 'blob:r' + r)
  assert.equal(p.get(1, 1), null)
  assert.equal(p.get(4, 1), 'blob:r4')
  assert.deepEqual(revoked, ['blob:r1'])
  p.clear()
  assert.equal(p.get(4, 1), null)
  assert.deepEqual(revoked.sort(), ['blob:r1', 'blob:r2', 'blob:r3', 'blob:r4'])
})

test('a picture with no sender name that names MY seat is mine', () => {
  const { p } = make()
  assert.equal(p.onCrop(meta({ from: '', seat: 0 }), 'blob:mine'), true)
  assert.equal(p.onCrop(meta({ from: '', seat: 1 }), 'blob:theirs'), true)
  assert.equal(p.get(1, 0), 'blob:mine')
  assert.equal(p.get(1, 1), 'blob:theirs')
})

// --- three seats: every seat keeps its own pictures ---------------------
test('three seats: the board in seat 2 keeps its own picture and both others’', () => {
  const p = createBullPics({ ownBoard: 'board-cam', revoke: () => {} })
  p.setSeat(2, 3)
  assert.equal(p.onCrop({ bull: 1, seat: 2, from: 'board-cam' }, 'blob:cam'), true)
  assert.equal(p.onCrop({ bull: 1, seat: 0, from: 'board-ann' }, 'blob:ann'), true)
  assert.equal(p.onCrop({ bull: 1, seat: 1, from: 'board-bob' }, 'blob:bob'), true)
  assert.deepEqual([0, 1, 2].map((s) => p.get(1, s)), ['blob:ann', 'blob:bob', 'blob:cam'])
})

test('three seats: a picture from another board that names no seat is not guessed onto one', () => {
  const p = createBullPics({ ownBoard: 'board-ann', revoke: () => {} })
  p.setSeat(0, 3)
  assert.equal(p.onCrop({ bull: 1, from: 'board-cam' }, 'blob:cam'), false)
  assert.equal(p.get(1, 1), null)
  assert.equal(p.onCrop({ bull: 1, seat: 0, from: 'board-cam' }, 'blob:x'), false)   // my seat
  assert.equal(p.onCrop({ bull: 1, seat: 3, from: 'board-cam' }, 'blob:y'), false)   // no such seat
  assert.equal(p.onCrop({ bull: 1, seat: 2, from: 'board-cam' }, 'blob:cam'), true)
  assert.equal(p.get(1, 2), 'blob:cam')
})

test('two seats keep today’s rule: a picture with no seat is the opponent’s', () => {
  const p = createBullPics({ ownBoard: 'board-mine', revoke: () => {} })
  p.setSeat(0, 2)
  assert.equal(p.onCrop({ bull: 1, from: 'board-theirs' }, 'blob:a'), true)
  assert.equal(p.get(1, 1), 'blob:a')
})
