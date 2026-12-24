/**
 * The admin session on this screen.
 *
 * A board where some admin has a PIN answers a gated call with 409 `admin_pin` (and the admins who
 * may approve). This module shows the PIN pad (a presenter the pad pane registers), gets a token from
 * the board (`/api/admin/v1/unlock`), and sends the call again ONCE with `X-OCD-Admin`. The token is
 * kept in memory only, never in localStorage.
 *
 * - Outside Settings a token is used for that one call and dropped (the board drops it too).
 * - In Settings one PIN opens a session for the visit: it ends when Settings closes, on Lock, or
 *   after 2 minutes without a tap; the board caps any token at 10 minutes.
 * - The hosted page never shows a pad: its gated calls answer 403 `at_board`, said as
 *   `Change this at the board.`
 *
 * DOM-free: node --test drives it. Explicit .ts extensions for the same reason.
*/
import { isHostedSession } from './online/hosted_player.ts'

export const ADMIN_HEADER = 'X-OCD-Admin'
export const AT_BOARD = 'Change this at the board.'
export const SESSION_IDLE_MS = 2 * 60 * 1000
/** A Play unlock of the screen lock lasts 10 minutes on this screen. */
export const LEAVE_PLAY_MS = 10 * 60 * 1000

export type AdminRow = { npub: string; name: string }
export type AdminState = {
  owner: { npub: string; since: number; how: string } | null
  admins: Array<{ npub: string; name: string; has_pin: boolean; owner: boolean; since: number }>
  protected: boolean
  damaged?: boolean
  damaged_detail?: string | null
  lock_on_play: boolean
  copied_from: { board: string; ts: number } | null
  players: AdminRow[]
  lines: Array<{ id: string; text: string }>
  you: { npub: string; name: string; owner: boolean } | null
}
export type PadAsk = {
  admins: AdminRow[]
  action: string
  purpose?: 'admin' | 'leave_play'
}
/** Shows the pad; resolves the token (or 'ok' for a leave_play unlock), or null when cancelled.*/
export type PadPresenter = (ask: PadAsk) => Promise<string | null>
type Result = { ok: boolean; status: number; body: any; detail: string | null }

/** What an approval is for, in words: the pad says it above the names.*/
export const ACTION_WORDS: Record<string, string> = {
  identity_new: 'Add a new Player ID',
  identity_import: 'Put a Player ID on this board',
  identity_approve: 'Add a Player ID',
  identity_free: 'Free this name',
  identity_rename: 'Rename a Player ID',
  identity_forget: 'Remove a Player ID from this board',
  identity_backup: "Show a Player ID's 12 words",
  identity_archive_key: "Show a Player ID's archive key",
  household_approve: 'Add someone who lives here',
  guest_same_person: 'Keep a name with the same person',
  household_end: 'Remove someone who lives here',
  model_channel: 'Change the model',
  groups: 'Change the groups',
  backup_folder: 'Change the backup folder',
  key_backup: 'Export the player keys',
  backup_restore: 'Restore a backup',
  online_pair: 'Change the link to the online room',
  online_takeover: 'Change who may seat this board online',
  screens_lock: "Lock the board's screens on Play",
  admin_copy: 'Copy admins and settings',
  caller_pi_user: 'Change who runs the speaker',
  feedback_mic: 'Use the board’s microphone',
  feedback_recent: 'See recent reports',
  feedback_send: 'Send a feedback report',
  calibrate: 'Calibrate the cameras',
  calibrate_orientation: 'Confirm the board orientation',
  power: 'Shut down or restart the board',
  admin_add: 'Add an admin',
  admin_remove: 'Remove an admin',
  admin_owner: 'Make someone the owner',
  admin_pin: 'Set a PIN',
  admin_pin_reset: "Reset an admin's PIN",
  protection_off: 'Turn off PIN protection',
  admin_session: 'Change the board settings',
  leave_play: 'Leave Play',
}

export function actionWords(action: string): string {
  return ACTION_WORDS[action] || 'An admin approves this'
}

let token: string | null = null
let tokenAdmin: { npub: string; name: string; owner: boolean } | null = null
let inSettings = false
let lastTap = 0
let presenter: PadPresenter | null = null
let state: AdminState | null = null
let leavePlayUntil = 0
let now: () => number = () => Date.now()
let lockCall: (tok: string) => void = () => {}

export function setPadPresenter(fn: PadPresenter | null): void { presenter = fn }
/** How a dropped token is told to the board (POST /api/admin/v1/lock); set by the app.*/
export function setLockCall(fn: (tok: string) => void): void { lockCall = fn }
export function setClockForTest(fn: () => number): void { now = fn }

export function adminState(): AdminState | null { return state }
export function setAdminState(s: AdminState | null): void { state = s }
export function boardProtected(): boolean { return !!(state && state.protected) }

/** The board locks its screens on Play: only with a PIN on the board, never hosted. */
export function boardLockOn(): boolean {
  if (isHostedSession()) return false
  return !!(state && state.protected && state.lock_on_play)
}
/** This screen was let off Play by an admin's PIN, for 10 minutes.*/
export function leavePlayOpen(): boolean { return now() < leavePlayUntil }
export function markLeavePlay(): void { leavePlayUntil = now() + LEAVE_PLAY_MS }

function idle(): boolean { return lastTap > 0 && now() - lastTap > SESSION_IDLE_MS }

/** The live token, if any (dropped after 2 minutes without a tap).*/
export function currentToken(): string | null {
  if (token && idle()) drop()
  return token
}
export function sessionAdmin(): { npub: string; name: string; owner: boolean } | null {
  return currentToken() ? tokenAdmin : null
}

/** Headers to add to a board call: the token while there is one.*/
export function adminHeaders(): Record<string, string> {
  const t = currentToken()
  return t ? { [ADMIN_HEADER]: t } : {}
}

export function touch(): void { if (token) lastTap = now() }

export function useToken(t: string, admin?: { npub: string; name: string; owner?: boolean } | null): void {
  token = t
  tokenAdmin = admin ? { npub: admin.npub, name: admin.name, owner: !!admin.owner } : null
  lastTap = now()
}

function drop(): void {
  const t = token
  token = null
  tokenAdmin = null
  lastTap = 0
  if (t) lockCall(t)
}

/** Settings opened: one PIN for the visit, once.*/
export function beginSettings(): void { inSettings = true }
/** Settings closed, or Lock: the session ends, here and on the board.*/
export function endSettings(): void {
  inSettings = false
  drop()
}
export function lock(): void { drop() }
export function inSettingsSession(): boolean { return inSettings }

export function isAdminPin(r: Result): boolean {
  return r.status === 409 && !!r.body && r.body.code === 'admin_pin'
}
export function isAtBoard(r: Result): boolean {
  return r.status === 403 && !!r.body && r.body.code === 'at_board'
}

/** Ask an admin for their PIN: the token, or null (cancelled, the hosted page, no pad).*/
export async function askPin(admins: AdminRow[], action: string): Promise<string | null> {
  if (isHostedSession() || !presenter || !admins.length) return null
  const t = await presenter({ admins, action, purpose: 'admin' })
  return t || null
}

/** The screen lock's Play unlock: approves nothing, opens this screen for 10 minutes. */
export async function askLeavePlay(admins: AdminRow[]): Promise<boolean> {
  if (isHostedSession() || !presenter || !admins.length) return false
  const ok = await presenter({ admins, action: 'leave_play', purpose: 'leave_play' })
  if (ok) markLeavePlay()
  return !!ok
}

/**
 * Send a board call; when the board asks for an admin's PIN, show the pad and send it again ONCE
 * with the token. Outside Settings the token is dropped afterwards (used once).
*/
export async function withAdmin(send: (headers: Record<string, string>) => Promise<Result>): Promise<Result> {
  const first = await send(adminHeaders())
  if (!isAdminPin(first) || isHostedSession() || !presenter) return first
  if (token) drop()                          // the board refused it: it is not live any more
  const t = await askPin((first.body && first.body.admins) || [], String((first.body && first.body.action) || ''))
  if (!t) return first
  if (inSettings) useToken(t)                // Settings: one PIN for the visit
  const again = await send({ [ADMIN_HEADER]: t })
  if (!inSettings) lockCall(t)               // elsewhere: used once, and the board drops it too
  return again
}

/** A gated control's line after a refusal: the hosted page says where to change it.*/
export function refusalText(r: Result, fallback: string): string {
  if (isAtBoard(r)) return AT_BOARD
  return String((r.body && r.body.detail) || r.detail || fallback)
}

export function resetAdminSessionForTest(): void {
  token = null
  tokenAdmin = null
  inSettings = false
  lastTap = 0
  presenter = null
  state = null
  leavePlayUntil = 0
  now = () => Date.now()
  lockCall = () => {}
}
