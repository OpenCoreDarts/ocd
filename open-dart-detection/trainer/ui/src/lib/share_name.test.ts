import { test } from 'node:test'
import assert from 'node:assert/strict'
import { shareFileName, slugPart } from './share_name.ts'

const at = new Date(2026, 10, 9, 23, 45, 12)

test('a recap is named after the game, the player and the time', () => {
  assert.equal(shareFileName('501 · double-out', ['sam'], at), 'ocd-501-double-out-sam-20261109-234512.png')
})

test('a match names both players, in order', () => {
  assert.equal(shareFileName('501 match', ['mina', 'Zoë B.'], at), 'ocd-501-match-mina-zoe-b-20261109-234512.png')
})

test('more than three players are written as a count', () => {
  assert.equal(shareFileName('Cricket', ['a', 'b', 'c', 'd'], at), 'ocd-cricket-4-players-20261109-234512.png')
})

test('no player, or a name with nothing to slug, still gives a dated name', () => {
  assert.equal(shareFileName('Count-Up', [], at), 'ocd-count-up-20261109-234512.png')
  assert.equal(shareFileName('', ['🎯'], at), 'ocd-game-20261109-234512.png')
})

test('single digits are zero-padded so names sort by time', () => {
  assert.equal(shareFileName('x', [], new Date(2026, 0, 2, 3, 4, 5)), 'ocd-x-20260102-030405.png')
})

test('a long name is cut and never ends in a dash', () => {
  assert.equal(slugPart('abcdefghijklmnopqrstuvw xyz'), 'abcdefghijklmnopqrstuvw')
})

// --- what Share does when the browser cannot share the picture itself (plain-http board page) ---

test('a saved picture is the whole share: no text-only share sheet on top of it', async () => {
  const { shareFallback } = await import('./share_name.ts')
  //.
  assert.deepEqual(shareFallback({ hasFile: true, android: true, clipboard: true }),
    { save: true, then: 'none', label: '✓ saved to Downloads' })
  assert.deepEqual(shareFallback({ hasFile: true, android: false, clipboard: false }),
    { save: true, then: 'none', label: '✓ saved to Downloads' })
})

test('no picture: the text goes out, share sheet first, clipboard second', async () => {
  const { shareFallback } = await import('./share_name.ts')
  assert.deepEqual(shareFallback({ hasFile: false, android: true, clipboard: true }),
    { save: false, then: 'intent', label: null })
  assert.deepEqual(shareFallback({ hasFile: false, android: false, clipboard: true }),
    { save: false, then: 'copy', label: '✓ copied' })
  assert.deepEqual(shareFallback({ hasFile: false, android: false, clipboard: false }),
    { save: false, then: 'none', label: 'couldn’t share' })
})
