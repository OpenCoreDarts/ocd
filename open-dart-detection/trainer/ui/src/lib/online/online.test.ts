import { test } from 'node:test'
import assert from 'node:assert/strict'
import { newGameAction, onlineSessionControls } from './online_session.ts'

test('a bound online match puts End match in the New game slot and hides Repeat', () => {
  const c = onlineSessionControls(true)
  assert.equal(c.newGameLabel, 'End match')
  assert.equal(c.repeatHidden, true)
  assert.equal(c.newGameColSpan, 4)
  assert.equal(c.endBarHidden, true)
})

test('free play keeps New game + Repeat and no extra End bar', () => {
  const c = onlineSessionControls(false)
  assert.equal(c.newGameLabel, 'New game')
  assert.equal(c.repeatHidden, false)
  assert.equal(c.newGameColSpan, 3)
  assert.equal(c.endBarHidden, true)
})

test('hosted ocdarts.com keeps one exit slot after the match unbinds — not LAN New game + Repeat', () => {
  const c = onlineSessionControls(false, true)
  assert.equal(c.newGameLabel, 'Back to room')
  assert.equal(c.repeatHidden, true)
  assert.equal(c.newGameColSpan, 4)
  assert.equal(c.endBarHidden, true)
})

test('hosted New match still hides Repeat while the match is live', () => {
  const c = onlineSessionControls(true, true)
  assert.equal(c.newGameLabel, 'End match')
  assert.equal(c.repeatHidden, true)
  assert.equal(c.newGameColSpan, 4)
})

test('New game on a live match ends it; hosted after unbind goes to the room, never the trainer picker', () => {
  assert.equal(newGameAction(true, false), 'end-match')
  assert.equal(newGameAction(true, true), 'end-match')
  assert.equal(newGameAction(false, true), 'room')
  assert.equal(newGameAction(false, false), 'start-picker')
})

test('the board\'s own screen says the opponent\'s darts are on the match page', async () => {
  // On a first online match played on the board's own page, which never
  // shows the opponent's close-ups, the bare address beside the banner did not say why to open it.
  const { bannerLinkText } = await import('./banner_link.ts')
  assert.equal(bannerLinkText('https://ocdarts.com/board/0123456789abcdef', false),
    'Opponent’s darts: ocdarts.com/board/0123456789abcdef')
  // The match page itself shows them already: there the link stays a plain address.
  assert.equal(bannerLinkText('https://ocdarts.com/board/0123456789abcdef', true),
    'ocdarts.com/board/0123456789abcdef')
  assert.equal(bannerLinkText('', false), '')
})
