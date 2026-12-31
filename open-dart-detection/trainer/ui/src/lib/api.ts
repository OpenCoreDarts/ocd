// Explicit .ts extensions: node --test drives this file (api.test.ts) and ESM
// has no extension guessing. Vite resolves the same file id either way.
import { $ } from './dom.ts'
import { st } from './state.ts'
import { boardFetch, isRelay } from './transport.ts'
import { isTunnelDown } from './online/hub_errors.ts'
import { pressBegin, pressEnd } from './press.ts'
import { withAdmin } from './admin_session.ts'
import type { GameView, RosterEntry } from './types.ts'

/** Called on every successful round-trip to the rig, from req() AND from the poll
 *  loop's raw fetch. The watchdog (app/contact) reads st.LAST_CONTACT_TS; it must
 *  never be written from inside the poll loop alone, or a poll that short-circuits
 *  on one of its guards would look like a dead board.*/
export function markContact(): void { st.LAST_CONTACT_TS = performance.now() }

/** Did THIS response come from the board? On the LAN every response did. Hosted, a
 *  502/504 is the hub's tunnel timing out on a silent Pi — stamping contact on those
 *  meant the no-contact banner could never fire while the board was gone.*/
export function provesContact(r: { status: number }): boolean {
  return !(isRelay() && isTunnelDown(r.status))
}

/** One board call's outcome, read in full. status 0 = no response at all (network /
 *  transport failure). body = the parsed JSON reply (any status), undefined when the
 *  reply was not JSON. detail = the server's `detail` on a refusal (FastAPI's
 *  HTTPException shape), else null.*/
export type BoardResult<T = any> = {
  ok: boolean
  status: number
  body: T | undefined
  detail: string | null
}

/** THE board-call primitive: never throws, never writes the DOM, stamps contact when the
 *  board (not a hub tunnel) answered. Callers decide what to show. req() is this plus
 *  the #msg line; use boardJson directly when the caller owns its own error copy.*/
export async function boardJson<T = any>(path: string, opts?: RequestInit): Promise<BoardResult<T>> {
  // A board where an admin has a PIN may answer 409 admin_pin: the pad, then the same call once
  // more with the token (lib/admin_session). The unlock itself never goes round again.
  const send = (o?: RequestInit) => readBoard<T>(path, o, () => boardFetch(path, o))
  if (path.startsWith('/api/admin/v1/unlock')) return send(opts)
  return withAdmin((h) => send(withHeaders(opts, h))) as Promise<BoardResult<T>>
}

/** opts with extra headers; opts itself when there are none (a call's options stay as written).*/
export function withHeaders(opts: RequestInit | undefined, extra: Record<string, string>): RequestInit | undefined {
  const keys = Object.keys(extra)
  if (!keys.length) return opts
  const h: Record<string, string> = {}
  const given = opts && opts.headers
  if (given && typeof (given as Headers).forEach === 'function' && !(Array.isArray(given))) {
    (given as Headers).forEach((v, k) => { h[k] = v })
  } else if (Array.isArray(given)) {
    for (const [k, v] of given) h[k] = v
  } else if (given) Object.assign(h, given as Record<string, string>)
  for (const k of keys) h[k] = extra[k]
  return { ...(opts || {}), headers: h }
}

async function readBoard<T = any>(_path: string, opts: RequestInit | undefined,
                                  call: () => Promise<Response>): Promise<BoardResult<T>> {
  // A WRITE keeps the pressed button's frame up until it is answered (lib/press, v60).
  const write = String((opts && opts.method) || 'GET').toUpperCase() !== 'GET'
  const press = write ? pressBegin() : null       // the press this write belongs to, if any
  try {
    let r: Response
    try { r = await call() }
    catch { return { ok: false, status: 0, body: undefined, detail: null } }
    if (provesContact(r)) markContact()              // the board answered (incl. 4xx)
    let body: any = undefined
    try { body = await r.json() } catch { /* not JSON*/ }
    const detail = (!r.ok && body && body.detail) ? body.detail : null
    return { ok: r.ok, status: r.status, body, detail }
  } finally {
    if (write) pressEnd(press)
  }
}

/** POST a JSON body through boardJson.*/
export function boardPost<T = any>(path: string, body: unknown): Promise<BoardResult<T>> {
  return boardJson<T>(path, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })
}

/** boardJson + the game-status line: on any failure #msg says why and this returns null.
 *  Name the reply type at the call site (req<GameView>('/status')). The default stays
 *  `any` only because app/actions.ts and app/poll.ts still read throw/poll-only fields
 *  off untyped replies; flip it to GameView once those call sites name their types.*/
export async function req<T = GameView>(url: string, opts?: RequestInit): Promise<T | null> {
  return said(await boardJson<T>(url, opts))
}

/** req()'s second half, for a caller that made the call itself: the reply, or null with #msg
 *  saying why.*/
export function said<T>(out: BoardResult<T>): T | null {
  if (!usable(out)) { $('msg').textContent = boardErrorText(out); return null }
  return out.body as T
}

/** A board that does not know a question yet answers one of these; any other refusal has a reason. */
export const UNKNOWN = [403, 404, 405]

/** A reply req() would hand back: ok, and actually JSON.*/
export function usable(out: BoardResult): boolean {
  return out.ok && out.body !== undefined
}

/** The #msg sentence req() writes for a result usable() rejects. Any !ok JSON detail wins:
 *  403/413 from the live lane (not relayed / oversize) as well as the LAN 400/409s.*/
export function boardErrorText(out: BoardResult): string {
  if (out.status === 0 || out.ok) return 'network/camera error — retry'
  return out.detail
    || ((out.status === 409 || out.status === 400) ? 'not allowed now' : 'server error ' + out.status)
}

/** GET /roster's players, or null when the board did not answer with a roster — so a
 *  caller can tell "no players yet" ([]) from "could not ask" (null) and keep what it has.*/
export async function rosterPlayers(): Promise<RosterEntry[] | null> {
  const got = await rosterAnswer()
  return got && (got.players || [])
}

export interface RosterAnswer {
  players?: RosterEntry[]
  sending?: { host?: string; photos?: boolean }
  /** players who are not on the list any more while games of theirs wait to be sent */
  still_sends?: string[]
}
export async function rosterAnswer(): Promise<RosterAnswer | null> {
  const out = await boardJson<RosterAnswer>('/roster')
  return (out.ok && out.body) ? out.body : null
}
