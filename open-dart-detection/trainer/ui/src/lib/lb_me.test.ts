import { test } from 'node:test'
import assert from 'node:assert/strict'
import { isMine, whoHtml } from './lb_me.ts'

const K = 'p_00112233aabbccdd'

test('a keyed row is mine only by key: a namesake with another ID is not me', () => {
  const keys = { alex: K }
  assert.equal(isMine({ player: 'Ali', player_key: K }, 'alex', keys), true)        // renamed, same ID
  assert.equal(isMine({ player: 'Alex', player_key: 'p_ffffffffffffffff' }, 'alex', keys), false)
  assert.equal(isMine({ player: 'Alex', player_key: K }, 'bob', keys), false)
})

test('a row without a key is mine by name, as before the switch', () => {
  assert.equal(isMine({ player: ' Alex ' }, 'alex', {}), true)
  assert.equal(isMine({ player: 'Alex', pending: true }, 'alex', { alex: K }), true)
  assert.equal(isMine({ player: 'Bob' }, 'alex', {}), false)
  assert.equal(isMine({ player: 'Alex', player_key: K }, 'alex', {}), false)       // I hold no ID here
})

test('the tag is drawn beside the name, escaped, and never added to the name itself', () => {
  assert.equal(whoHtml({ player: 'Alex', player_tag: '#0011' }), 'Alex <small class="lb-tag">#0011</small>')
  assert.equal(whoHtml({ player: '<b>x</b>' }), '&lt;b&gt;x&lt;/b&gt;')
})
