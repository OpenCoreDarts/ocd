/**
 * What a failed hub call means to the person at the tablet.
 *
 * The hub answers every refusal with {error, code} (routes/matches.py::_match_error)
 * and the board-http tunnel turns a silent Pi into a 504 and a garbled reply into a
 * 502. Before this the page threw `new Error(String(r.status))` and the tablet read
 * "504" — a number, on a dartboard. DOM-free: node --test drives this file.
*/

export class HubRequestError extends Error {
  status: number
  code: string | null
  constructor(message: string, status: number, code: string | null = null) {
    super(message)
    this.name = 'HubRequestError'
    this.status = status
    this.code = code
  }
}

/** The hub's own words for a refusal, or a sentence — never a bare status number.*/
export function hubErrorMessage(status: number, body: unknown): string {
  const b = (body && typeof body === 'object') ? body as Record<string, unknown> : {}
  const said = [b.detail, b.error].find(v => typeof v === 'string' && (v as string).trim())
  if (said) return String(said).trim()
  if (isTunnelDown(status)) return BOARD_NOT_ANSWERING
  if (status === 401 || status === 403) return 'sign in on ocdarts.com again'
  if (status === 404) return 'this match no longer exists on ocdarts.com'
  return 'ocdarts.com refused the request (' + status + ')'
}

export function hubCode(body: unknown): string | null {
  const b = (body && typeof body === 'object') ? body as Record<string, unknown> : {}
  return typeof b.code === 'string' && b.code ? b.code : null
}

/** 504 = the Pi did not answer the tunnel in 8 s; 502 = it answered garbage. Neither is
 *  the board saying anything, so neither may count as contact (app/contact watchdog).*/
export function isTunnelDown(status: number): boolean {
  return status === 502 || status === 504
}

export function statusOf(e: unknown): number | null {
  const s = (e as { status?: unknown } | null)?.status
  return typeof s === 'number' ? s : null
}

export const BOARD_NOT_ANSWERING = 'Your board is not answering'
export const TUNNEL_RECONNECTING = 'reconnecting — your board is not answering'

/** Consecutive tunnel failures before the page stops pretending (each one is an 8 s hub wait).*/
export const TUNNEL_DEAD_AFTER = 3

/**
 * Counts consecutive tunnel failures. 'dead' fires ONCE per outage, on the Nth
 * failure; a success resets so the next outage can fire again.
*/
export function tunnelWatch(deadAfter = TUNNEL_DEAD_AFTER): {
  note(ok: boolean): 'ok' | 'reconnecting' | 'dead' | 'recovered'
  failures(): number
} {
  let n = 0
  let announced = false
  return {
    note(ok) {
      if (ok) {
        const was = announced
        n = 0; announced = false
        return was ? 'recovered' : 'ok'
      }
      n++
      if (n >= deadAfter && !announced) { announced = true; return 'dead' }
      return 'reconnecting'
    },
    failures: () => n,
  }
}
