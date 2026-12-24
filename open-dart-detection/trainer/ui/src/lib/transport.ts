/**
 * The ONE way trainer UI code reaches its board.
 *
 * On the LAN the board IS the origin, so this is plain fetch(). Hosted on
 * ocdarts.com the origin is the hub, so a relative fetch would hit the hub
 * instead of the Pi — every board call therefore goes through here and the
 * transport is swapped once at boot (app/relay_boot).
 *
 * DOM-free on purpose: node --test drives this file directly.
 *
 * Absolute URLs are refused. Offline-first is non-negotiable, and a board client
 * that can address another host is one typo away from breaking it.
*/

export interface BoardTransport {
  fetch(path: string, opts?: RequestInit): Promise<Response>
  /** True when calls leave this machine (hosted). Read via isRelay().*/
  relay?: boolean
}

export function lanTransport(): BoardTransport {
  return { relay: false, fetch: (p, o) => fetch(p, o) }
}

/**
 * Hosted, before relay_boot has seated this tab: there is no board to talk to yet. Calls
 * fail locally instead of going out as a same-origin fetch — which on ocdarts.com is the
 * HUB, so every module-level heartbeat (stale-tab's 3 s /status peek, a pane's refresh)
 * printed a 404 per tick while the page waited on a seat. `relay: true`
 * because that is what this tab IS; relay_boot swaps in the real relay transport.
*/
export function pendingTransport(): BoardTransport {
  return {
    relay: true,
    fetch: () => Promise.reject(new Error('board not seated yet')),
  }
}

let current: BoardTransport = lanTransport()

export function setBoardTransport(t: BoardTransport): void { current = t }

export function isRelay(): boolean { return current.relay === true }

// Unroutable sentinel origin used only to ask the URL parser "where would this
// path actually go?" Never dereferenced.
const SENTINEL = 'http://board.invalid/'
const SENTINEL_ORIGIN = new URL(SENTINEL).origin

const MUTATING = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])

function headerRecord(h: HeadersInit | undefined): Record<string, string> {
  const out: Record<string, string> = {}
  if (!h) return out
  if (typeof Headers !== 'undefined' && h instanceof Headers) {
    h.forEach((v, k) => { out[k] = v })
    return out
  }
  if (Array.isArray(h)) {
    for (const [k, v] of h) out[k] = v
    return out
  }
  for (const [k, v] of Object.entries(h as Record<string, unknown>)) {
    if (v != null) out[k] = String(v)
  }
  return out
}

function hasContentType(h: Record<string, string>): boolean {
  return Object.keys(h).some((k) => k.toLowerCase() === 'content-type')
}

// A cross-site form cannot send application/json or a custom header. State-changing
// calls grow that content type when the caller did not set one. The archive import
// is raw bytes and keeps its body; every other call with no body sends {}.
function withMutatingType(path: string, opts?: RequestInit): RequestInit | undefined {
  const method = (opts?.method || 'GET').toUpperCase()
  if (!MUTATING.has(method)) return opts
  const headers = headerRecord(opts?.headers)
  if (hasContentType(headers)) return opts
  const pathOnly = path.replace(/[\t\n\r]/g, '').split('?')[0]
  if (pathOnly === '/identity/archive/import') {
    return { ...opts, headers: { ...headers, 'Content-Type': 'application/octet-stream' } }
  }
  return {
    ...opts,
    headers: { ...headers, 'Content-Type': 'application/json' },
    body: opts?.body == null ? '{}' : opts.body,
  }
}

export function boardFetch(path: string, opts?: RequestInit): Promise<Response> {
  // The WHATWG basic URL parser removes every ASCII tab, LF and CR from ANYWHERE
  // in the input as a preprocessing step, before it looks at any structure. Mirror
  // that first: a check that reads the raw string is reading something the parser
  // never sees, which is how '/<tab>//evil.example' slipped past earlier guards.
  const stripped = path.replace(/[\t\n\r]/g, '')

  // 1. Absolute-path reference only — must start with '/'. This is the property
  //    that matters once this page is hosted at a sub-path (ocdarts.com serves
  //    it at /board/<match_id>): '/status' is anchored at the origin root, while
  //    'status', '', '?x=1', '#frag' and '../../status' resolve against wherever
  //    the document happens to live and silently hit the wrong URL.
  if (!stripped.startsWith('/')) {
    return Promise.reject(new Error('board path must be relative: ' + path))
  }

  // 2. Same origin. '//host' and '/\host' both start with '/' yet the parser reads
  //    them as authority-start and they leave the origin, so step 1 alone is not
  //    enough. Ask the same parser fetch() uses instead of matching characters.
  let u: URL
  try {
    u = new URL(path, SENTINEL)
  } catch {
    return Promise.reject(new Error('board path must be relative: ' + path))
  }
  if (u.origin !== SENTINEL_ORIGIN) {
    return Promise.reject(new Error('board path must be relative: ' + path))
  }

  // Forward the ORIGINAL path, not the stripped form: fetch() applies the same
  // preprocessing, so the two resolve identically, and a relay transport may need
  // the exact string it was handed.
  return current.fetch(path, withMutatingType(stripped, opts))
}
