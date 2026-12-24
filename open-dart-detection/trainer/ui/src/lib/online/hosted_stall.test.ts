import { test } from 'node:test'
import assert from 'node:assert/strict'
import { endedSentence, hostedHubStall, hostedStall } from './hosted_stall.ts'

const both = [{ board_identity: 'board-a' }, { board_identity: 'board-b' }]

test('opponent has no board: name them and keep waiting — never "your board did not start" (7)', () => {
  const s = hostedStall({ status: 'open', players: ['Ann', 'Bob'], seats: [{ board_identity: 'board-a' }, null] }, 0)
  assert.equal(s.kind, 'wait')
  assert.match(s.msg, /Waiting for Bob’s board/)
  assert.doesNotMatch(s.msg, /Your board/)
})

test('my seat has no board: that IS the problem, said plainly', () => {
  const s = hostedStall({ status: 'live', players: ['Ann', 'Bob'], seats: [null, { board_identity: 'board-b' }] }, 0)
  assert.equal(s.kind, 'error')
  assert.match(s.msg, /Your board is not in this match/)
})

test('ended by the opponent: who ended it, no Try again, no End match (12)', () => {
  const s = hostedStall({ status: 'voided', players: ['Ann', 'Bob'], seats: both, voided_by_seat: 1 }, 0)
  assert.equal(s.msg, 'Bob ended the match')
  assert.equal(s.retry, false)
  assert.equal(s.end, false)
  assert.equal(s.over, true)
})

test('ended, nobody named: still not a board fault', () => {
  assert.equal(endedSentence({ status: 'voided' }, 0), 'This match was ended')
  assert.equal(endedSentence({ status: 'voided', voided_by_seat: 0 }, 0), 'You ended this match')
  assert.equal(endedSentence({ status: 'voided', voided_by: 'Bob' }, 0), 'Bob ended the match')
})

test('finished match names the winner', () => {
  assert.equal(hostedStall({ status: 'done', winner: 'Ann', seats: both }, 1).msg, 'This match is over — Ann won')
})

test('both seated, live, still no game: point at the board itself', () => {
  const s = hostedStall({ status: 'live', players: ['Ann', 'Bob'], seats: both }, 0)
  assert.equal(s.kind, 'error')
  assert.match(s.msg, /Outside control/)             // 0.10.31: the link replaced the switch
  assert.doesNotMatch(s.msg, /Allow ocdarts\.com/)
  assert.doesNotMatch(s.msg, new RegExp("Allow " + ["dart-", "room.com"].join("").replace(".", "\\.")))
  assert.equal(hostedStall(null, 0).retry, true)
})

test('rejoining a done match stalls — leftover board state is never revealed', () => {
  assert.equal(hostedHubStall('done', false), true)
  const s = hostedStall({ status: 'done', winner: 'Ann', seats: both }, 1)
  assert.equal(s.msg, 'This match is over — Ann won')
  assert.equal(s.retry, false)
  assert.equal(s.over, true)
  assert.equal(hostedStall({ status: 'done', seats: both }, 0).msg, 'This match is over')
})

test('a live match finishing in-session keeps the game-over summary, not the stall', () => {
  assert.equal(hostedHubStall('done', true), false)
  assert.equal(hostedHubStall('live', true), false)
  assert.equal(hostedHubStall('live', false), false)
})

test('a voided match still tears down to the overlay, revealed or not', () => {
  assert.equal(hostedHubStall('voided', false), true)
  assert.equal(hostedHubStall('voided', true), true)
  const s = hostedStall({ status: 'voided', players: ['Ann', 'Bob'], seats: both, voided_by_seat: 1 }, 0)
  assert.equal(s.msg, 'Bob ended the match')
  assert.equal(s.over, true)
})

test('an unknown hub status does not stall the page', () => {
  assert.equal(hostedHubStall(null, false), false)
  assert.equal(hostedHubStall(undefined, false), false)
  assert.equal(hostedHubStall('', false), false)
  assert.equal(hostedHubStall('open', false), false)
})
