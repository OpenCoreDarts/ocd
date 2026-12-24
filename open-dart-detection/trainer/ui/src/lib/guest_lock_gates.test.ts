/**
 * Guest-lock Calibration / arm-landing gates.
 * Repo runner: node --experimental-strip-types --test (and npm test).
 *
 * Imports the shared guest_lock singleton (same instance guest_lock_gates binds)
 * — do not cache-bust guest_lock separately or the presenter/arm state diverge.
 */
import { test, beforeEach, afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { setHostedSession } from './online/hosted_player.ts'
import {
  armLock, isGuestLocked, resetGuestLockForTest, setUnlockPresenterForTest,
} from './guest_lock.ts'
import {
  landOnLockedPlay, openCamerasGated, recalibrateGated,
} from './guest_lock_gates.ts'

let store: Record<string, string>
let prevLS: unknown

beforeEach(() => {
  store = {}
  const g = globalThis as any
  prevLS = g.localStorage
  g.localStorage = {
    getItem: (k: string) => (k in store ? store[k] : null),
    setItem: (k: string, v: string) => { store[k] = String(v) },
    removeItem: (k: string) => { delete store[k] },
  }
  setHostedSession(false)
  resetGuestLockForTest()
})

afterEach(() => {
  resetGuestLockForTest()
  const g = globalThis as any
  g.localStorage = prevLS
  setHostedSession(false)
})

test('openCamerasGated defers open until PIN unlock succeeds', () => {
  assert.equal(armLock('4242'), true)
  let opened: number | undefined
  let pendingOk: ((digits?: string) => void) | null = null
  setUnlockPresenterForTest((_reason, onOk) => { pendingOk = onOk })

  openCamerasGated((focus) => { opened = focus }, 1)
  assert.equal(opened, undefined, 'cameras stay closed while PIN pending')
  assert.ok(pendingOk)

  pendingOk!()
  assert.equal(opened, 1)
})

test('openCamerasGated opens immediately when unlocked', () => {
  assert.equal(isGuestLocked(), false)
  let opened = false
  openCamerasGated(() => { opened = true })
  assert.equal(opened, true)
})

test('recalibrateGated asks for PIN even if cameras already open', () => {
  assert.equal(armLock('1357'), true)
  let ran = false
  let pendingOk: ((digits?: string) => void) | null = null
  setUnlockPresenterForTest((_reason, onOk) => { pendingOk = onOk })

  recalibrateGated(() => { ran = true })
  assert.equal(ran, false)
  assert.ok(pendingOk)
  pendingOk!()
  assert.equal(ran, true)
})

test('landOnLockedPlay closes admin then goes to Play', () => {
  const steps: string[] = []
  landOnLockedPlay(
    () => { steps.push('close-admin') },
    () => { steps.push('play') },
  )
  assert.deepEqual(steps, ['close-admin', 'play'])
})

test("under the board's lock, Calibration waits for an admin's PIN checked by the board", async () => {
  const admin = await import('./admin_session.ts')
  admin.resetAdminSessionForTest()
  admin.setAdminState({ owner: { npub: 'npub1owner', since: 1, how: 'first_id' },
    admins: [{ npub: 'npub1owner', name: 'tester', has_pin: true, owner: true, since: 1 }],
    protected: true, lock_on_play: true, copied_from: null, players: [], lines: [], you: null })
  let answer: string | null = null
  admin.setPadPresenter(async () => answer)
  const opened: number[] = []
  openCamerasGated((f) => { opened.push(f ?? -1) }, 2)
  await new Promise((r) => setTimeout(r, 0))
  assert.deepEqual(opened, [])                       // a wrong or cancelled PIN opens nothing
  answer = 'ok'
  openCamerasGated((f) => { opened.push(f ?? -1) }, 2)
  await new Promise((r) => setTimeout(r, 0))
  assert.deepEqual(opened, [2])
  admin.resetAdminSessionForTest()
})
