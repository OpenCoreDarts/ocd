import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  hostedPlayer, hostedRoomHref, mergeHostedPlayer, nameFromMe, roomHref,
  setHostedPlayer, setHostedRoomId,
} from './hosted_player.ts'

test('nameFromMe uses the ocdarts.com display name, never the reserved "player"', () => {
  assert.equal(nameFromMe({ display_name: 'mina' }), 'mina')
  assert.equal(nameFromMe({ display_name: '  Ann  ' }), 'Ann')
  assert.equal(nameFromMe({ display_name: 'player' }), '')
  assert.equal(nameFromMe({ display_name: 'Player' }), '')
  assert.equal(nameFromMe({ display_name: 'ab' }), '')
  assert.equal(nameFromMe({ npub: 'npub1abc' }), '')
  assert.equal(nameFromMe(null), '')
})

test('mergeHostedPlayer prepends the signed-in name when the Pi roster is empty', () => {
  setHostedPlayer('mina')
  assert.deepEqual(mergeHostedPlayer([]), [{ name: 'mina' }])
  assert.deepEqual(mergeHostedPlayer([{ name: 'mina' }, { name: 'Ann' }]),
    [{ name: 'mina' }, { name: 'Ann' }])
  assert.deepEqual(mergeHostedPlayer([{ name: 'Ann' }]),
    [{ name: 'mina' }, { name: 'Ann' }])
  setHostedPlayer('')
  assert.deepEqual(mergeHostedPlayer([{ name: 'Ann' }]), [{ name: 'Ann' }])
})

test('hostedPlayer round-trips the name boot() reads for the user chip', () => {
  setHostedPlayer('  Zoë  ')
  assert.equal(hostedPlayer(), 'Zoë')
  setHostedPlayer('')
  assert.equal(hostedPlayer(), '')
})

test('roomHref goes to the match’s room, else My rooms', () => {
  assert.equal(roomHref('club-1'), '/r/club-1')
  assert.equal(roomHref('a/b'), '/r/a%2Fb')
  assert.equal(roomHref(''), '/my-rooms')
  assert.equal(roomHref(undefined), '/my-rooms')
})

test('hostedRoomHref remembers the room relayBoot saw, then falls back to My rooms', () => {
  setHostedRoomId('club-1')
  assert.equal(hostedRoomHref(), '/r/club-1')
  setHostedRoomId('')
  assert.equal(hostedRoomHref(), '/my-rooms')
  setHostedRoomId(undefined)
  assert.equal(hostedRoomHref(), '/my-rooms')
})
