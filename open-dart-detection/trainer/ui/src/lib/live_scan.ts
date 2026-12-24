/** A LIVE scan of a QR code on the board's own tablet.
 *
 * The board page runs on plain http, so the tablet's browser gives it no live camera: a code was
 * scanned by taking a photo, which the player found "would never pass good UX". The OCD Board
 * tablet app (`OCDBoard/` in its user agent) offers its own offline scanner through ONE bridge
 * method, only to the board's own page:
 *
 * window.OCDBoard.scanQr(requestId) the app opens its scanner
 * window.ocdBoardScanResult(requestId, result) the app hands back, once per request:
 * {ok: true, text: "<the QR's text>"} | {ok: false, reason: "cancel" | "denied" | "error"}
 *
 * The page then posts the TEXT to the board (`/guest/answer-text`, `/identity/scan-text`). Without
 * the bridge (a plain browser, or an older app) nothing here is used and the photo stays.
 * Contract on the app side: `open-dart-detection/android/.../web/ScanBridge.kt`.
*/

export type ScanOutcome = { ok: true; text: string } | { ok: false; reason: 'cancel' | 'denied' | 'error' }

/** The name of the page's function the app calls back (kept in step with ScanBridge.kt).*/
export const RESULT_HOOK = 'ocdBoardScanResult'

type Bridge = { scanQr?: unknown }
type Host = { OCDBoard?: Bridge } & Record<string, unknown>

let pending: { id: string; done: (o: ScanOutcome) => void } | null = null

/** The tablet app's live scanner is there.*/
export function liveScanAvailable(w: Host = window as unknown as Host): boolean {
  return typeof w.OCDBoard?.scanQr === 'function'
}

function outcome(r: unknown): ScanOutcome {
  if (r && typeof r === 'object') {
    const o = r as { ok?: unknown; text?: unknown; reason?: unknown }
    if (o.ok === true && typeof o.text === 'string') return { ok: true, text: o.text }
    if (o.ok === false && (o.reason === 'cancel' || o.reason === 'denied')) return { ok: false, reason: o.reason }
  }
  return { ok: false, reason: 'error' }
}

function newId(): string {
  const a = new Uint8Array(12)
  crypto.getRandomValues(a)
  return Array.from(a, b => b.toString(16).padStart(2, '0')).join('')
}

/** Ask the tablet app for one live scan. A second scan ends the first as cancelled.*/
export function scanLive(w: Host = window as unknown as Host): Promise<ScanOutcome> {
  if (pending) { const p = pending; pending = null; p.done({ ok: false, reason: 'cancel' }) }
  w[RESULT_HOOK] = (id: unknown, result: unknown) => {
    if (!pending || id !== pending.id) return                   // not the scan we asked for
    const p = pending; pending = null
    p.done(outcome(result))
  }
  return new Promise<ScanOutcome>((resolve) => {
    const id = newId()
    pending = { id, done: resolve }
    try {
      (w.OCDBoard!.scanQr as (id: string) => void)(id)
    } catch {
      if (pending?.id === id) pending = null
      resolve({ ok: false, reason: 'error' })
    }
  })
}

/** What the player reads when a live scan brought nothing.*/
export function scanFailedText(o: ScanOutcome): string {
  const reason = 'reason' in o ? o.reason : null
  if (!reason || reason === 'cancel') return ''
  return reason === 'denied' ? 'The camera is not allowed — allow it for the app in the tablet’s settings.'
    : 'The scanner did not start — try again.'
}
