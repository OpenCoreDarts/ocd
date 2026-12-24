// The viewer's hint line left the board for the ? help.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { inGameRulesHtml, VISIT_PICTURES_HELP } from './visit_help.ts'

test('the hint left the board for the ? help: a tap on the picture shows the drawn board', () => {
  const html = inGameRulesHtml('<p>501</p>', true)
  assert.ok(html.startsWith('<p>501</p>'), 'the game\'s own rules come first')
  assert.match(html, /Tap the picture, or <b>Board<\/b> at the top, to see the drawn board/)
  assert.match(html, /◀ ▶/)
  assert.match(html, /dart 1, 2, 3 and their whole board/)
})

test('the LAN page never shows the pictures, so its ? help does not talk about them', () => {
  assert.equal(inGameRulesHtml('<p>501</p>', false), '<p>501</p>')
  assert.ok(!VISIT_PICTURES_HELP.includes('·'), 'plain sentences, not the old hint line')
})

test('the board\'s own screen says where the opponent\'s darts are: the match page, in the game\'s ? help', () => {
  // The line beside the online banner went with the banner; the turn is said once, by the status cell
  const html = inGameRulesHtml('<p>501</p>', false, 'https://ocdarts.com/match/m-1')
  assert.ok(html.startsWith('<p>501</p>'))
  assert.match(html, /Opponent’s darts/)
  assert.match(html, /<a [^>]*href="https:\/\/ocdarts\.com\/match\/m-1"[^>]*>ocdarts\.com\/match\/m-1<\/a>/)
  assert.equal(inGameRulesHtml('<p>501</p>', false, ''), '<p>501</p>', 'no match, no line')
  assert.doesNotMatch(inGameRulesHtml('<p>501</p>', true, 'https://ocdarts.com/match/m-1'), /Opponent’s darts/,
    'the hosted page shows the pictures itself')
})
