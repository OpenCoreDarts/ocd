/**
 * BoardTransport over the hosted RPC lane — the hosted tablet's line to its own Pi.
 *
 * Every boardFetch is one board.http RPC: {m, p, q, b, h}. The Pi answers with
 * the real route's response as {s, h, b}. Oversize bodies are
 * refused locally; an RPC throw becomes a 409 whose detail req() already prints.
*/
import type { BoardTransport } from '../transport'
import { TUNNEL_RECONNECTING, isTunnelDown, statusOf } from './hub_errors.ts'

export type RpcPort = (dest: string, method: string, payload: string) => Promise<string>

export type StillWait = { promise: Promise<Response>; cancel: () => void }

export type StillPort = {
  rpc: RpcPort
  /** Wait for the next still named `key` (the board streams `<cam>.jpg`);
   *  rejects after `ms`. A timed-out or cancelled wait leaves nothing behind.*/
  waitStill: (key: string, ms: number) => StillWait
}

/**
 * Stills keyed by stream name, one waiter per request. FIFO-by-arrival with a
 * resolver that outlived its request handed every later frame to the wrong
 * caller: one lost still left the calibrate view "timed out" until reload
 *.
*/
export function stillQueue(): {
  push: (key: string, r: Response) => void
  waitStill: (key: string, ms: number) => StillWait
} {
  const waiters = new Map<string, Array<(r: Response) => void>>()
  const ready = new Map<string, Response[]>()
  return {
    push(key, r) {
      const w = waiters.get(key)?.shift()
      if (w) { w(r); return }
      const q = ready.get(key) ?? []
      q.push(r); ready.set(key, q)
    },
    waitStill(key, ms) {
      const next = ready.get(key)?.shift()
      if (next) return { promise: Promise.resolve(next), cancel() {} }
      const list = waiters.get(key) ?? []
      waiters.set(key, list)
      let done: (r: Response) => void = () => {}
      const drop = () => { const i = list.indexOf(done); if (i >= 0) list.splice(i, 1) }
      let timer: ReturnType<typeof setTimeout> | undefined
      const promise = new Promise<Response>((resolve, reject) => {
        timer = setTimeout(() => { drop(); reject(new Error('still timed out')) }, ms)
        done = (r: Response) => { clearTimeout(timer); resolve(r) }
        list.push(done)
      })
      return { promise, cancel() { clearTimeout(timer); drop() } }
    },
  }
}

/**
 * Board paths whose answer is camera bytes, and the byte-stream name the board
 * gives each one. MIRROR of `stills.still_name` on the board — the key is derived
 * from the path on both sides so no id has to travel with the request.
 *
 * All of these are refused by the tunnel allowlist on purpose: the tunnel caps a
 * reply at 15 KB of JSON and one camera frame is 60-200 KB. They ride the byte
 * lane instead, seat-gated by the board exactly as `board.http` is.
 *
 *  `/calibrate/live/<n>.jpg` keeps its bare `<n>.jpg` key. This page is always
 * the freshly deployed bundle while the board is whatever the rig has installed,
 * so a renamed key would break calibrate-live against every older board.
*/
export function stillKeyFor(path: string, method: string): string | null {
  if (method !== 'GET') return null
  let m = /^\/calibrate\/live\/(\d{1,2})\.jpg$/.exec(path)
  if (m) return m[1] + '.jpg'
  m = /^\/camera\/(\d{1,2})\.jpg$/.exec(path)
  if (m) return 'camera-' + m[1] + '.jpg'
  m = /^\/camera\/(\d{1,2})\/overlay\.jpg$/.exec(path)
  if (m) return 'camera-' + m[1] + '-overlay.jpg'
  m = /^\/calibrate\/overlay\/(\d{1,2})\/(stage1_rings|stage2_wires|stage3_blueprint)$/.exec(path)
  if (m) return 'overlay-' + m[1] + '-' + m[2] + '.png'
  if (path === '/calibrate/orientation/preview') return 'orientation-preview.json'
  return null
}

const MAX = 15 * 1024
const STILL_MS = 8000

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

function split(p: string): [string, string] {
  const i = p.indexOf('?'); return i === -1 ? [p, ''] : [p.slice(0, i), p.slice(i + 1)]
}
function headersOf(h: HeadersInit | undefined): Record<string, string> {
  const out: Record<string, string> = {}
  if (!h) return out
  new Headers(h).forEach((v, k) => { out[k.toLowerCase()] = v })
  return out
}

/** Every board call, one RPC. The Pi answers with the real route's response.*/
export function relayTransport(rpc: RpcPort, boardIdentity: string, stills?: StillPort): BoardTransport {
  return {
    relay: true,
    async fetch(path, opts) {
      const [p, q] = split(path)
      const m = String(opts?.method ?? 'GET').toUpperCase()
      const stillKey = stillKeyFor(p, m)
      if (stills && stillKey) {
        const wait = stills.waitStill(stillKey, STILL_MS)
        wait.promise.catch(() => { /* surfaced below; never unhandled*/ })
        try {
          // `q` travels: the orientation preview's ?k0=&k1=&k2= IS the request, so
          // dropping it would answer with the current rotation every time and the
          // ◀▶ preview would never move. A cache-buster (?t=) rides along harmlessly.
          await stills.rpc(boardIdentity, 'board.still', JSON.stringify({ p, q }))
          return await wait.promise
        } catch (e) {
          wait.cancel()   // a refused RPC must not leave a waiter for the next frame
          return json({ detail: e instanceof Error ? e.message : String(e) }, 409)
        }
      }
      const b = opts?.body == null ? null : String(opts.body)
      if (b !== null && new TextEncoder().encode(b).length > MAX) return json({ detail: 'request too large for the live lane' }, 413)
      let raw: string
      try { raw = await rpc(boardIdentity, 'board.http', JSON.stringify({ m, p, q, b, h: headersOf(opts?.headers) })) }
      catch (e) {
        // A tunnel 502/504 is the Pi NOT answering — not a refusal. Keep the status so
        // req()/poll can withhold markContact() and the no-contact banner can fire.
        const s = statusOf(e)
        if (s !== null && isTunnelDown(s)) return json({ detail: TUNNEL_RECONNECTING }, 504)
        return json({ detail: e instanceof Error ? e.message : String(e) }, 409)
      }
      let r: { s: number; h: Record<string, string>; b: string }
      try { r = JSON.parse(raw) } catch { return json({ detail: 'bad board reply' }, 409) }
      return new Response(r.b, { status: r.s, headers: r.h })
    },
  }
}
