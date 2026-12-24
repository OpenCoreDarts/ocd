/**
 * boardFetch for a call the board may gate: the same pad and single retry as
 * lib/api boardJson, for the call sites that read the Response themselves. Throws as boardFetch
 * does. Its own file: lib/api calls the transport in exactly one place (test_transport_guard).
*/
import { boardFetch } from './transport.ts'
import { withAdmin } from './admin_session.ts'
import { withHeaders } from './api.ts'

export async function adminFetch(path: string, opts?: RequestInit): Promise<Response> {
  let last: Response | null = null
  await withAdmin(async (h) => {
    last = await boardFetch(path, withHeaders(opts, h))
    let body: any = undefined
    if (last.status === 409) { try { body = await last.clone().json() } catch { /* not JSON*/ } }
    return { ok: last.ok, status: last.status, body, detail: null }
  })
  return last as unknown as Response
}

