/** The 3-block practice session: warm-up, focus, match.
 *
 * The board picks the three games (trainer/stats/practice.py `session_plan`); this tablet keeps
 * where the player is in them: `dt_practice_session` in localStorage, nothing on the board, no
 * schema. Pure except the three storage helpers at the bottom, which never throw.
 *
 * A block counts when a finished game's result opens for the session's player, in the mode of the
 * block it is on, and that game started within the idle gap after the last step (SESSION_IDLE_MS,
 * the session line's 30-minute gap, trainer/stats/session.py GAP_S). Counted by run id, so the same
 * result opened twice counts once. Thirty minutes without a step, another player, or End: over.
 *
 * Plain facts only: nothing here, or anywhere the session shows, says the player is tired or
 * should stop.
*/
import { newGameAction } from './online/online_session.ts'

export const SESSION_IDLE_MS = 30 * 60 * 1000
export const STORAGE_KEY = 'dt_practice_session'

export type SessionBlock = {
  key: string
  title: string
  mode: string
  label: string
  config: Record<string, unknown>
}
export type DoneBlock = { key: string; mode: string; label: string; runId: string }
export type PracticeSession = {
  player: string
  startedAt: number
  updatedAt: number
  blocks: SessionBlock[]
  step: number
  done: DoneBlock[]
}

const norm = (n: unknown) => String(n || '').trim().toLowerCase()

/** The board's three blocks, checked; null unless there are exactly three well-formed ones.*/
export function planBlocks(plan: unknown): SessionBlock[] | null {
  if (!Array.isArray(plan) || plan.length !== 3) return null
  const out: SessionBlock[] = []
  for (const b of plan) {
    const r = b as Partial<SessionBlock> | null
    if (!r || typeof r.mode !== 'string' || !r.mode || typeof r.label !== 'string' || !r.label) return null
    out.push({
      key: String(r.key || ''), title: String(r.title || ''), mode: r.mode, label: r.label,
      config: { ...((r.config && typeof r.config === 'object') ? r.config : {}) },
    })
  }
  return out
}

/** A session is offered only where a game may start from here — the practice rule.*/
export function sessionOffered(bound: boolean, hosted: boolean): boolean {
  return newGameAction(bound, hosted) === 'start-picker'
}

export function startSession(player: string, blocks: SessionBlock[], now: number): PracticeSession {
  return { player: norm(player), startedAt: now, updatedAt: now, blocks: blocks.map(b => ({ ...b, config: { ...b.config } })), step: 0, done: [] }
}

/** `s` while it is this player's and not idle longer than SESSION_IDLE_MS since its last step.*/
export function activeSession(s: PracticeSession | null | undefined, player: string, now: number): PracticeSession | null {
  if (!s || !Array.isArray(s.blocks) || !s.blocks.length) return null
  if (norm(player) !== s.player) return null
  if (now - s.updatedAt > SESSION_IDLE_MS) return null
  return s
}

export function isComplete(s: PracticeSession): boolean {
  return s.step >= s.blocks.length
}

export function nextBlock(s: PracticeSession): SessionBlock | null {
  return isComplete(s) ? null : s.blocks[s.step] || null
}

/** The block the result of `runId` finished, counted once. `startedAt` (ms) is when that game began:
 *  a game started more than SESSION_IDLE_MS after the last step does not continue the session.
 *  Anything that is not the current block's game leaves the session as it was.*/
export function recordCompletion(s: PracticeSession, runId: string, mode: string, now: number,
  startedAt: number = now): PracticeSession {
  const b = nextBlock(s)
  if (!b || !runId || s.done.some(d => d.runId === runId)) return s
  if (b.mode !== mode || startedAt - s.updatedAt > SESSION_IDLE_MS) return s
  return {
    ...s, step: s.step + 1, updatedAt: Math.max(now, s.updatedAt),
    done: [...s.done, { key: b.key, mode: b.mode, label: b.label, runId }],
  }
}

/** A launch of the next block: the gap is measured from here, so walking to the board is not idle.*/
export function touch(s: PracticeSession, now: number): PracticeSession {
  return { ...s, updatedAt: Math.max(now, s.updatedAt) }
}

/** What Home shows: a start key with the three games, or where the running session is.*/
export type HomeSessionView =
  | { kind: 'start'; preview: string }
  | { kind: 'continue'; line: string; next: SessionBlock }

export function homeSessionView(plan: SessionBlock[] | null, s: PracticeSession | null): HomeSessionView | null {
  if (s && !isComplete(s)) {
    const n = nextBlock(s)!
    return { kind: 'continue', next: n, line: 'Session ' + (s.step + 1) + '/' + s.blocks.length + ' · Next: ' + n.label }
  }
  if (!plan) return null
  return { kind: 'start', preview: plan.map(b => b.label).join(' → ') }
}

/** What the result shows: the next block's key, or the finished session.*/
export type RecapSessionView =
  | { kind: 'next'; label: string; block: SessionBlock }
  | { kind: 'complete'; line: string; done: string[] }

export function recapSessionView(s: PracticeSession | null): RecapSessionView | null {
  if (!s || !s.done.length) return null
  if (isComplete(s)) {
    return { kind: 'complete', line: 'Practice session complete (' + s.done.length + '/' + s.blocks.length + ')',
      done: s.done.map(d => d.label) }
  }
  const b = nextBlock(s)!
  return { kind: 'next', block: b, label: 'Next block (' + (s.step + 1) + '/' + s.blocks.length + '): ' + b.title + ' — ' + b.label }
}

// ── storage: never throws (private mode, a full or missing localStorage) ─────────────────────
type Store = { getItem(k: string): string | null; setItem(k: string, v: string): void; removeItem(k: string): void }

function storage(): Store | null {
  try { return (globalThis as { localStorage?: Store }).localStorage || null } catch { return null }
}

export function loadSession(store: Store | null = storage()): PracticeSession | null {
  try {
    const raw = store ? store.getItem(STORAGE_KEY) : null
    const s = raw ? JSON.parse(raw) as PracticeSession : null
    return s && typeof s.player === 'string' && Array.isArray(s.blocks) && Array.isArray(s.done)
      && Number.isFinite(s.step) && Number.isFinite(s.updatedAt) ? s : null
  } catch { return null }
}

export function saveSession(s: PracticeSession, store: Store | null = storage()): void {
  try { store?.setItem(STORAGE_KEY, JSON.stringify(s)) } catch { /* no storage: the session lives as long as the page*/ }
}

export function endSession(store: Store | null = storage()): void {
  try { store?.removeItem(STORAGE_KEY) } catch { /* nothing to clear*/ }
}
