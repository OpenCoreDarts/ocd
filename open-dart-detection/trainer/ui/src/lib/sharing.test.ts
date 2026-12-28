/**
 * The question before a player's games leave the board: what it says, and how a start waits for it.
 */
import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  type Asked,
  type Open,
  type Sending,
  answeredLine,
  globalAnsweredLine,
  globalQuestion,
  globalWaitingLine,
  noGroupsWhy,
  question,
  settingsLine,
  waitingLine,
  withAnswers,
} from './sharing.ts'
import type { BoardResult } from './api.ts'

const HERE: Sending = { host: 'ocdarts.com', photos: true }

const refused = (players: string[], global: string[] = []): BoardResult => ({
  ok: false, status: 409, detail: 'asks first', body: { code: 'needs_answer', players, global, sending: HERE },
})
const started: BoardResult = { ok: true, status: 200, detail: null, body: { mode: 'x01' } }

test('the question names the player and the place, and says what goes there', () => {
  const q = question('Ann', HERE, false)
  assert.equal(q.head, 'Ann, send your games to ocdarts.com?')
  assert.match(q.lead, /^Only Ann answers this\./)
  assert.equal(q.yes.label, 'Yes, send my games')
  assert.match(q.yes.lines.join(' '), /name, your Player ID, every dart and every score/)
  assert.match(q.yes.lines.join(' '), /camera pictures/)
  assert.match(q.yes.lines.join(' '), /a bit of the room/)
  assert.match(q.yes.lines.join(' '), /Groups/)
  assert.match(q.yes.lines.join(' '), /Global board and ranked matches ask you again/)
  assert.equal(q.no.label, 'No, keep them here')
  assert.match(q.no.lines.join(' '), /every game works/)
  assert.match(q.no.lines.join(' '), /No Groups, no ranked matches, no Global board/)
  assert.match(q.no.lines.join(' '), /still goes out carries no name: the board’s technical log, and your darts in the result of an opponent who said yes/)
  assert.match(q.foot, /Players → Settings/)
  assert.match(q.foot, /ask ocdarts\.com to delete it/)
})

test('Global is a question of its own: who sees what, and what a no keeps', () => {
  const q = globalQuestion('Ann', HERE)
  assert.equal(q.head, 'Ann, show your scores on the Global board?')
  assert.match(q.lead, /^Only Ann answers this\./)
  assert.match(q.lead, /Without a yes/)
  assert.equal(q.yes.label, 'Yes, show my scores')
  assert.match(q.yes.lines.join(' '), /name and your scores .* everyone/)
  assert.match(q.yes.lines.join(' '), /ranked matches/)
  assert.match(q.yes.lines.join(' '), /rating/)
  assert.equal(q.no.label, 'No, keep me off')
  assert.match(q.no.lines.join(' '), /Groups work/)
  assert.match(q.no.lines.join(' '), /no ranked matches/)
  assert.match(q.foot, /Players → Global/)
  assert.match(q.foot, /ask ocdarts\.com to delete/)
  for (const t of [q.head, q.lead, q.foot, ...q.yes.lines, ...q.no.lines]) assert.ok(t.length <= 220, t)
})

test('with dart photos switched off the question still names the pictures a yes covers', () => {
  const off = question('Ann', { host: 'ocdarts.com', photos: false }, false).yes.lines
  const said = off.join(' ')
  assert.match(said, /Dart photos are switched off on this board/)
  assert.match(said, /If they are switched on later, the camera pictures of your new darts go too/)
  assert.match(said, /can show a bit of the room/)
  assert.doesNotMatch(said, /No dart photos are sent/)
  for (const t of off) assert.ok(t.length <= 220, t)
})

test('a board that does not say whether photos go is not said to keep them', () => {
  assert.match(question('Ann', { host: 'ocdarts.com' }, false).yes.lines.join(' '), /camera pictures/)
})

test('a server without a known address is called the stats server', () => {
  const q = question('Ann', { host: '', photos: true }, false)
  assert.equal(q.head, 'Ann, send your games to the stats server?')
  assert.doesNotMatch(JSON.stringify(q), /ocdarts/)
})

test('the hosted page says the change is made at the board', () => {
  assert.match(question('Ann', HERE, true).foot, /on the board/)
})

test('no text block of the question is a wall of text', () => {
  const q = question('Ann', HERE, true)
  for (const t of [q.head, q.lead, q.foot, ...q.yes.lines, ...q.no.lines]) assert.ok(t.length <= 220, t)
})

test('a start waits for every open answer, then goes on', async () => {
  const sent: boolean[] = [], asked: string[][] = []
  const replies = [refused(['Ann', 'Bob']), started]
  const out = await withAnswers(async (can) => { sent.push(can); return replies.shift()! },
    async (open) => { asked.push(open.players); assert.deepEqual(open.sending, HERE); return 'answered' })
  assert.equal(out, started)
  assert.deepEqual(sent, [true, true])
  assert.deepEqual(asked, [['Ann', 'Bob']])
})

test('a start waits for the answers about Global too', async () => {
  const asked: Open[] = []
  const replies = [refused(['Ann']), refused([], ['Ann']), started]
  const out = await withAnswers(async () => replies.shift()!, async (open) => { asked.push(open); return 'answered' })
  assert.equal(out, started)
  assert.deepEqual(asked.map(o => [o.players, o.global]), [[['Ann'], []], [[], ['Ann']]])
})

test('Cancel starts nothing', async () => {
  let sends = 0
  const out = await withAnswers(async () => { sends++; return refused(['Ann']) }, async () => 'cancelled')
  assert.equal(out, null)
  assert.equal(sends, 1)
})

test('a page that may not give the answer starts the game, and it stays on the board', async () => {
  const sent: boolean[] = []
  const out = await withAnswers(async (can) => { sent.push(can); return can ? refused(['Ann']) : started },
    async (): Promise<Asked> => 'refused')
  assert.equal(out, started)
  assert.deepEqual(sent, [true, false])
})

test('a board that asks the same player again is not asked forever', async () => {
  const sent: boolean[] = []
  let asked = 0
  const out = await withAnswers(async (can) => { sent.push(can); return can ? refused(['Ann']) : started },
    async () => { asked++; return 'answered' })
  assert.equal(out, started)
  assert.equal(asked, 1)
  assert.deepEqual(sent, [true, true, false])
})

test('any other answer of the board goes through untouched', async () => {
  const full: BoardResult = { ok: false, status: 507, detail: 'frame storage is full', body: { detail: 'x' } }
  assert.equal(await withAnswers(async () => full, async () => { throw new Error('nobody is asked') }), full)
})

test('My settings says where the games go, and offers the question again', () => {
  assert.deepEqual(settingsLine('yes', HERE), { text: 'Your games are sent to ocdarts.com.', action: 'Change' })
  assert.deepEqual(settingsLine('no', HERE), { text: 'Your games stay on this board.', action: 'Change' })
  assert.deepEqual(settingsLine('ask', HERE),
    { text: 'Your games stay on this board until you answer one question.', action: 'Answer' })
  assert.equal(settingsLine(undefined, HERE), null, 'a board without a server has nothing to say')
})

test('after an answer the board says what happens from now on', () => {
  assert.equal(answeredLine('Ann', true, HERE), 'Ann’s next game is sent to ocdarts.com.')
  assert.equal(answeredLine('Ann', false, HERE), 'Ann’s games stay on this board from now on.')
})

test('the result names whose games stay, and where the next ones could go', () => {
  assert.equal(waitingLine(['Ann'], HERE), 'Ann’s games stay on this board. Send the next ones to ocdarts.com?')
  assert.equal(waitingLine(['Ann', 'Max'], HERE),
    'The games of Ann and Max stay on this board. Send the next ones to ocdarts.com?')
})

test('the result says whose scores are not on Global, and what an answer did', () => {
  assert.equal(globalWaitingLine(['Ann']), 'Ann’s scores are not on the Global board. Show the next ones there?')
  assert.equal(globalWaitingLine(['Ann', 'Max']),
    'The scores of Ann and Max are not on the Global board. Show the next ones there?')
  assert.equal(globalAnsweredLine('Ann', true), 'Ann’s next scores go on the Global board.')
  assert.equal(globalAnsweredLine('Ann', false), 'Ann’s scores stay off the Global board.')
})

test('a player whose games stay here is told why no group can be joined', () => {
  assert.equal(noGroupsWhy(false, 'yes'), 'Groups need a Player ID.')
  for (const s of ['no', 'ask'] as const) assert.match(noGroupsWhy(true, s), /stay on this board/)
  assert.equal(noGroupsWhy(true, 'yes'), '')
  assert.equal(noGroupsWhy(true, undefined), '', 'a board without a server is as before')
})
