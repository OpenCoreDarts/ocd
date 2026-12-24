/**
 * Lock the screens on Play.
 *
 * Two locks, one gate list:
 * - the board's lock (`lock_on_play` in admins.json): only on a board with an admin PIN; it locks
 *   every screen of the board on the LAN and unlocks one screen for 10 minutes with an admin's PIN,
 *   checked by the board (lib/admin_session).
 * - the old tablet lock: plain 4 digits in localStorage, checked here. It keeps working as it was
 *   while the board has no admin PIN, and says it is on this tablet only.
 * Hosted sessions never arm or show either.
 *
 * When armed, leaving Play / opening Settings / Calibration / deleting keys
 * goes through `requestUnlock`. Guests may still add players, scan Guest
 * Passes, toggle Stats, and play freely.
*/
import { isHostedSession } from './online/hosted_player.ts'
import { adminState, askLeavePlay, boardLockOn, leavePlayOpen } from './admin_session.ts'

export const GUEST_LOCK_KEY = 'dt_guest_lock'
export const GUEST_PIN_KEY = 'dt_guest_pin'

export type UnlockReason =
  | 'leave-play'
  | 'settings'
  | 'calib'
  | 'remove-key'
  | 'disarm'
  | 'change-pin'
  | 'set-pin'
  | 'migrate'

type UnlockPresenter = (
  reason: UnlockReason | string,
  onOk: (digits?: string) => void,
  onCancel: () => void,
) => void

let presenter: UnlockPresenter | null = null

function read(key: string): string | null {
  try { return localStorage.getItem(key) } catch { return null }
}

function write(key: string, value: string): void {
  try { localStorage.setItem(key, value) } catch { /* storage blocked*/ }
}

function clear(key: string): void {
  try { localStorage.removeItem(key) } catch { /* storage blocked*/ }
}

export function isValidPin(digits: string): boolean {
  return /^\d{4}$/.test(digits)
}

/** The old tablet-only lock is armed on this tablet.*/
export function isTabletLockArmed(): boolean {
  if (isHostedSession()) return false
  return read(GUEST_LOCK_KEY) === '1' && isValidPin(read(GUEST_PIN_KEY) || '')
}

export function isGuestLocked(): boolean {
  if (isHostedSession()) return false
  if (boardLockOn()) return !leavePlayOpen()
  return isTabletLockArmed()
}

/** The tablet's own lock moved to the board: cleared only after the board confirmed. */
export function clearTabletLock(): void {
  clear(GUEST_LOCK_KEY)
  clear(GUEST_PIN_KEY)
}

/** The old 4-digit lock PIN, asked once and checked here (never sent to the board): it, or null.*/
export function askTabletPin(): Promise<string | null> {
  if (!isTabletLockArmed() || !presenter) return Promise.resolve(null)
  const p = presenter
  return new Promise((resolve) => {
    p('migrate', (digits) => resolve(digits && verifyPin(digits) ? digits : null), () => resolve(null))
  })
}

export function verifyPin(digits: string): boolean {
  if (!isValidPin(digits)) return false
  return digits === (read(GUEST_PIN_KEY) || '')
}

/** Arm the lock with a new 4-digit PIN. Hosted always refuses.*/
export function armLock(pin: string): boolean {
  if (isHostedSession()) return false
  if (!isValidPin(pin)) return false
  write(GUEST_PIN_KEY, pin)
  write(GUEST_LOCK_KEY, '1')
  return true
}

/** Disarm only when the current PIN matches.*/
export function disarmLock(pin: string): boolean {
  if (!verifyPin(pin)) return false
  clear(GUEST_LOCK_KEY)
  clear(GUEST_PIN_KEY)
  return true
}

export function changePin(oldPin: string, newPin: string): boolean {
  if (!verifyPin(oldPin)) return false
  if (!isValidPin(newPin)) return false
  write(GUEST_PIN_KEY, newPin)
  write(GUEST_LOCK_KEY, '1')
  return true
}

/**
 * Run `onOk` immediately when unlocked / hosted; otherwise hand off to the
 * PIN pad presenter (wired by `initGuestLockUi` / test seam).
*/
export function requestUnlock(
  reason: UnlockReason | string,
  onOk: (digits?: string) => void,
  onCancel?: () => void,
): void {
  if (!isGuestLocked()) {
    onOk()
    return
  }
  if (boardLockOn()) {
    // the board's lock: an admin's PIN, checked by the board, lets this screen off for 10 minutes
    const st = adminState()
    const admins = st ? st.admins.filter(a => a.has_pin).map(a => ({ npub: a.npub, name: a.name })) : []
    void askLeavePlay(admins).then((ok) => { if (ok) onOk(); else onCancel?.() })
    return
  }
  if (!presenter) {
    // Fail closed: no pad registered → do not run the privileged action.
    onCancel?.()
    return
  }
  presenter(reason, onOk, onCancel || (() => {}))
}

/** Production + tests register how the PIN pad is shown.*/
export function setUnlockPresenter(fn: UnlockPresenter | null): void {
  presenter = fn
}

export function setUnlockPresenterForTest(fn: UnlockPresenter | null): void {
  presenter = fn
}

export function resetGuestLockForTest(): void {
  presenter = null
  clear(GUEST_LOCK_KEY)
  clear(GUEST_PIN_KEY)
}
