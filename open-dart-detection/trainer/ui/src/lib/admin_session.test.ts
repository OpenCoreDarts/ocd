/**
 * The admin session.
 * Repo runner: node --experimental-strip-types --test (and npm test).
 */
import { test, beforeEach, afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { setHostedSession } from './online/hosted_player.ts'
import * as s from './admin_session.ts'

const ADMINS = [{ npub: 'npub1owner', name: 'tester' }]
const ASK = { ok: false, status: 409, detail: 'An admin approves this: enter your PIN.',
              body: { code: 'admin_pin', action: 'identity_free', admins: ADMINS } }
const OK = { ok: true, status: 200, detail: null, body: { ok: true } }

let t = 1_000_000
let locked: string[]
let asked: s.PadAsk[]

beforeEach(() => {
  s.resetAdminSessionForTest()
  setHostedSession(false)
  t = 1_000_000
  s.setClockForTest(() => t)
  locked = []
  asked = []
  s.setLockCall((tok) => { locked.push(tok) })
  s.setPadPresenter(async (ask) => { asked.push(ask); return 'tok-1' })
})
afterEach(() => { setHostedSession(false); s.resetAdminSessionForTest() })

test('a 409 admin_pin shows the pad and sends the call again once with the token ', async () => {
  const sent: Array<Record<string, string>> = []
  const out = await s.withAdmin(async (h) => { sent.push(h); return sent.length === 1 ? ASK : OK })
  assert.equal(out.ok, true)
  assert.deepEqual(sent, [{}, { 'X-OCD-Admin': 'tok-1' }])
  assert.deepEqual(asked, [{ admins: ADMINS, action: 'identity_free', purpose: 'admin' }])
  // and it stays: the next call goes out with it and asks nobody
  assert.equal(s.currentToken(), 'tok-1')
  await s.withAdmin(async (h) => { sent.push(h); return OK })
  assert.deepEqual(sent[2], { 'X-OCD-Admin': 'tok-1' })
  assert.equal(asked.length, 1)
  assert.deepEqual(locked, [])
})

test('one PIN lasts until 15 minutes pass without a tap', async () => {
  await s.withAdmin(async (h) => (h['X-OCD-Admin'] ? OK : ASK))
  for (let i = 0; i < 5; i++) { t += 14 * 60_000; s.touch() }
  t += 14 * 60_000
  assert.deepEqual(s.adminHeaders(), { 'X-OCD-Admin': 'tok-1' })
  t += 60_001
  assert.equal(s.currentToken(), null)
  assert.deepEqual(locked, ['tok-1'])                              // the board drops it too
})

test('the board says how long a PIN lasts', async () => {
  s.setAdminState({ owner: null, admins: [], protected: true, lock_on_play: false, copied_from: null,
                    players: [], lines: [], you: null, pin_keep_s: 60 })
  await s.withAdmin(async (h) => (h['X-OCD-Admin'] ? OK : ASK))
  t += 61_000
  assert.equal(s.currentToken(), null)
})

test('what asks every time shows the pad again, and Cancel leaves the session as it was', async () => {
  const AGAIN = { ...ASK, body: { ...ASK.body, action: 'identity_forget', again: true } }
  await s.withAdmin(async (h) => (h['X-OCD-Admin'] ? OK : ASK))
  s.setPadPresenter(async (ask) => { asked.push(ask); return null })
  const refused = await s.withAdmin(async () => AGAIN)
  assert.equal(refused.status, 409)
  assert.equal(asked[1].again, true)
  assert.equal(s.currentToken(), 'tok-1')
  s.setPadPresenter(async (ask) => { asked.push(ask); return 'tok-2' })
  const out = await s.withAdmin(async (h) => (h['X-OCD-Admin'] === 'tok-2' ? OK : AGAIN))
  assert.equal(out.ok, true)
  assert.equal(s.currentToken(), 'tok-2')                          // one session: the newer PIN's
  assert.deepEqual(locked, ['tok-1'])
})

test('while the screens are locked on Play a PIN approves one thing', async () => {
  s.setAdminState({ owner: null, admins: [], protected: true, lock_on_play: true, copied_from: null,
                    players: [], lines: [], you: null })
  await s.withAdmin(async (h) => (h['X-OCD-Admin'] ? OK : ASK))
  assert.equal(s.currentToken(), null)
  assert.deepEqual(locked, ['tok-1'])
  s.markLeavePlay()                                                // let off Play for 10 minutes
  await s.withAdmin(async (h) => (h['X-OCD-Admin'] ? OK : ASK))
  assert.equal(s.currentToken(), 'tok-1')
})

test('a cancelled pad sends nothing again', async () => {
  s.setPadPresenter(async () => null)
  let n = 0
  const out = await s.withAdmin(async () => { n += 1; return ASK })
  assert.equal(n, 1)
  assert.equal(out.status, 409)
})

test('closing Settings keeps the session, Lock ends it', async () => {
  s.beginSettings()
  await s.withAdmin(async (h) => (h['X-OCD-Admin'] ? OK : ASK))
  s.endSettings()
  assert.equal(s.currentToken(), 'tok-1')
  s.lock()
  assert.equal(s.currentToken(), null)
  assert.deepEqual(locked, ['tok-1'])
  s.beginSettings()
  s.useToken('tok-2')
  s.lock()
  assert.equal(s.currentToken(), null)
  assert.deepEqual(locked, ['tok-1', 'tok-2'])
})

test('the hosted page never shows a pad and says to change it at the board', async () => {
  setHostedSession(true)
  const refused = { ok: false, status: 403, detail: 'Change this at the board.', body: { code: 'at_board' } }
  const out = await s.withAdmin(async () => refused)
  assert.equal(asked.length, 0)
  assert.equal(s.refusalText(out, 'could not join'), 'Change this at the board.')
  assert.equal(await s.askPin(ADMINS, 'groups'), null)
  assert.equal(asked.length, 0)
})

test('an approval names the action in words', () => {
  assert.equal(s.actionWords('identity_new'), 'Add a new Player ID')
  assert.equal(s.actionWords('identity_archive_key'), "Show a Player ID's archive key")
  assert.equal(s.actionWords('household_approve'), 'Add someone who lives here')
  assert.equal(s.actionWords('something_new'), 'An admin approves this')
})

test("the screen lock is the board's only with a PIN on the board, and a Play unlock lasts 10 minutes", async () => {
  s.setAdminState({ owner: null, admins: [], protected: false, lock_on_play: true, copied_from: null,
                    players: [], lines: [], you: null })
  assert.equal(s.boardLockOn(), false)
  s.setAdminState({ ...s.adminState()!, protected: true })
  assert.equal(s.boardLockOn(), true)
  s.setPadPresenter(async (ask) => { asked.push(ask); return 'ok' })
  assert.equal(await s.askLeavePlay(ADMINS), true)
  assert.equal(asked[0].purpose, 'leave_play')
  assert.equal(s.leavePlayOpen(), true)
  assert.equal(s.currentToken(), null)                 // a Play unlock approves nothing
  t += 10 * 60 * 1000 + 1
  assert.equal(s.leavePlayOpen(), false)
  setHostedSession(true)
  assert.equal(s.boardLockOn(), false)
})
