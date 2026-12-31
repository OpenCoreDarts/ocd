import { test } from 'node:test'
import assert from 'node:assert/strict'
import { accent, gameColors, setRemoteColors, PALETTE, PICKER_COLORS } from './colors.ts'

// The online match's colours apply to a game of exactly those seats, and are held
// between full envelopes until the match is left.
test('online, each seat takes the colour its player picked on their own board', () => {
  setRemoteColors(['ann', 'bob'], ['#00ffff', '#8000ff'])
  assert.deepEqual(gameColors(['ann', 'bob']), ['#00ffff', '#8000ff'])
  assert.deepEqual(gameColors(['Ann ', 'BOB']), ['#00ffff', '#8000ff'])
  setRemoteColors(null, null)
})

test('the same colour on both seats: seat 0 keeps it, seat 1 takes the first free default', () => {
  setRemoteColors(['ann', 'bob'], ['#ff5200', '#ff5200'])
  assert.deepEqual(gameColors(['ann', 'bob']), ['#ff5200', PALETTE[1]])
  setRemoteColors(null, null)
})

test('another game, or no match, is coloured as before', () => {
  setRemoteColors(['ann', 'bob'], ['#00ffff', '#8000ff'])
  assert.deepEqual(gameColors(['ann', 'cy']), [PALETTE[0], PALETTE[1]])
  assert.deepEqual(gameColors(['ann']), [PALETTE[0]])
  setRemoteColors(null, null)
  assert.deepEqual(gameColors(['ann', 'bob']), [PALETTE[0], PALETTE[1]])
})

test('a colour that is not #rrggbb never reaches a card', () => {
  setRemoteColors(['ann', 'bob'], ['red;background:url(x)', null])
  assert.deepEqual(gameColors(['ann', 'bob']), [PALETTE[0], PALETTE[1]])
  setRemoteColors(null, null)
})

test('ten players get ten colours, and the picker offers exactly these', () => {
  const ten = Array.from({ length: 10 }, (_x, i) => 'p' + i)
  setRemoteColors(null, null)
  assert.equal(new Set(gameColors(ten)).size, 10)
  assert.equal(accent('p9', 9), gameColors(ten)[9], 'the setup shows the colour the game will use')
  assert.deepEqual(PICKER_COLORS, PALETTE)
})
