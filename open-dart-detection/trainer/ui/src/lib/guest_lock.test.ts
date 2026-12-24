/**
 * Guest PIN lock — local tablet convenience.
 * Repo runner: node --experimental-strip-types --test (and npm test).
 */
import { test, beforeEach, afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { setHostedSession } from './online/hosted_player.ts'
import * as admin from './admin_session.ts'

let store: Record<string, string>
let prevLS: unknown
let lock: typeof import('./guest_lock.ts')

async function load(): Promise<typeof import('./guest_lock.ts')> {
  const url = new URL('./guest_lock.ts', import.meta.url)
  url.searchParams.set('t', String(Math.random()))
  return import(url.href)
}

beforeEach(async () => {
  store = {}
  const g = globalThis as any
  prevLS = g.localStorage
  g.localStorage = {
    getItem: (k: string) => (k in store ? store[k] : null),
    setItem: (k: string, v: string) => { store[k] = String(v) },
    removeItem: (k: string) => { delete store[k] },
  }
  setHostedSession(false)
  admin.resetAdminSessionForTest()
  lock = await load()
  lock.resetGuestLockForTest()
})

afterEach(() => {
  const g = globalThis as any
  g.localStorage = prevLS
  setHostedSession(false)
})

test('isGuestLocked is false until armed with a 4-digit PIN', () => {
  assert.equal(lock.isGuestLocked(), false)
  assert.equal(lock.armLock('12'), false)
  assert.equal(lock.isGuestLocked(), false)
  assert.equal(lock.armLock('12ab'), false)
  assert.equal(lock.armLock('12345'), false)
  assert.equal(lock.armLock('1234'), true)
  assert.equal(lock.isGuestLocked(), true)
  assert.equal(store['dt_guest_lock'], '1')
  assert.equal(store['dt_guest_pin'], '1234')
})

test('verifyPin / disarmLock require the current PIN', () => {
  assert.equal(lock.armLock('9876'), true)
  assert.equal(lock.verifyPin('0000'), false)
  assert.equal(lock.verifyPin('9876'), true)
  assert.equal(lock.disarmLock('0000'), false)
  assert.equal(lock.isGuestLocked(), true)
  assert.equal(lock.disarmLock('9876'), true)
  assert.equal(lock.isGuestLocked(), false)
  assert.equal(store['dt_guest_lock'], undefined)
  assert.equal(store['dt_guest_pin'], undefined)
})

test('changePin swaps the stored digits only when the old PIN matches', () => {
  assert.equal(lock.armLock('1111'), true)
  assert.equal(lock.changePin('0000', '2222'), false)
  assert.equal(lock.verifyPin('1111'), true)
  assert.equal(lock.changePin('1111', '22'), false)
  assert.equal(lock.changePin('1111', '2222'), true)
  assert.equal(lock.verifyPin('2222'), true)
  assert.equal(lock.verifyPin('1111'), false)
})

test('hosted session never reports locked and refuses to arm', () => {
  setHostedSession(true)
  assert.equal(lock.armLock('1234'), false)
  assert.equal(lock.isGuestLocked(), false)
  store['dt_guest_lock'] = '1'
  store['dt_guest_pin'] = '1234'
  assert.equal(lock.isGuestLocked(), false)
})

test('requestUnlock runs onOk immediately when unlocked', () => {
  let n = 0
  lock.requestUnlock('settings', () => { n++ })
  assert.equal(n, 1)
})

test('requestUnlock defers onOk until the injected unlock succeeds', () => {
  assert.equal(lock.armLock('4242'), true)
  const calls: string[] = []
  lock.setUnlockPresenterForTest((reason, onOk, onCancel) => {
    calls.push('present:' + reason)
    // cancel path first
    onCancel()
  })
  lock.requestUnlock('leave-play', () => { calls.push('ok') })
  assert.deepEqual(calls, ['present:leave-play'])

  lock.setUnlockPresenterForTest((reason, onOk) => {
    calls.push('present2:' + reason)
    onOk()
  })
  lock.requestUnlock('settings', () => { calls.push('ok') })
  assert.deepEqual(calls, ['present:leave-play', 'present2:settings', 'ok'])
})

test('isValidPin accepts exactly four digits', () => {
  assert.equal(lock.isValidPin('0000'), true)
  assert.equal(lock.isValidPin('9999'), true)
  assert.equal(lock.isValidPin('123'), false)
  assert.equal(lock.isValidPin('12345'), false)
  assert.equal(lock.isValidPin('12a4'), false)
  assert.equal(lock.isValidPin(''), false)
})


function boardState(over: Partial<admin.AdminState> = {}): admin.AdminState {
  return { owner: { npub: 'npub1owner', since: 1, how: 'first_id' },
           admins: [{ npub: 'npub1owner', name: 'tester', has_pin: true, owner: true, since: 1 }],
           protected: true, lock_on_play: true, copied_from: null, players: [], lines: [], you: null, ...over }
}

test("the board's lock asks an admin's PIN through the board and lets this screen off for 10 minutes", async () => {
  admin.setAdminState(boardState())
  assert.equal(lock.isGuestLocked(), true)
  const asked: admin.PadAsk[] = []
  admin.setPadPresenter(async (ask) => { asked.push(ask); return 'ok' })
  let n = 0
  lock.requestUnlock('leave-play', () => { n++ })
  await new Promise((r) => setTimeout(r, 0))
  assert.equal(n, 1)
  assert.deepEqual(asked, [{ admins: [{ npub: 'npub1owner', name: 'tester' }], action: 'leave_play', purpose: 'leave_play' }])
  assert.equal(lock.isGuestLocked(), false)          // 10 minutes on this screen
})

test('without a PIN on the board the old tablet lock works as before and only here', () => {
  admin.setAdminState(boardState({ protected: false }))
  assert.equal(lock.isGuestLocked(), false)
  assert.equal(lock.armLock('4242'), true)
  assert.equal(lock.isTabletLockArmed(), true)
  assert.equal(lock.isGuestLocked(), true)
})

test('the old lock PIN is asked once, checked here, and cleared only on purpose', async () => {
  assert.equal(lock.armLock('4242'), true)
  lock.setUnlockPresenterForTest((reason, onOk) => { assert.equal(reason, 'migrate'); onOk('0000') })
  assert.equal(await lock.askTabletPin(), null)
  lock.setUnlockPresenterForTest((_reason, onOk) => { onOk('4242') })
  assert.equal(await lock.askTabletPin(), '4242')
  assert.equal(lock.isTabletLockArmed(), true)
  lock.clearTabletLock()
  assert.equal(lock.isTabletLockArmed(), false)
})
