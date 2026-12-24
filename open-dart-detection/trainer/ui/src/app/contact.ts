/**
 * "Is the board still there?" — a watchdog independent of the poll loop.
 *
 * It must NOT live inside pollOnce: that function returns early on several guards
 * (!st.AUTO, start screen visible, drag in progress), and the whole point is to
 * notice when the poll loop itself is not running. A separate 1s interval is the
 * only thing that survives a wedged or frozen poller.
 *
 * Hysteresis: show above THRESH, clear only on a fresh success. The tablet's WiFi
 * power-save produces 80-160ms RTT spikes; a symmetric threshold strobes.
 *
 * A silent client also means the BOARD has stopped
 * scoring (GET /poll drives the pipeline), so every dart thrown while the banner
 * shows is lost.
*/
import { $ } from '../lib/dom'
import { req } from '../lib/api'
import { st } from '../lib/state'
import { boardFetch } from '../lib/transport'

const THRESH_MS = 3000

/** Observe-only: every camera sat under ~20 fps. A tick that omits `cameras`
 *  is no information, never a clear (same lean-response rule as `disputed`).*/
export function syncLowGlobalBanner(v: { cameras?: Record<string, { status?: string } | undefined> } | null | undefined): void {
  if (!v || v.cameras == null) return
  const show = v.cameras._global?.status === 'low_global'
  $('low-global-banner').classList.toggle('hidden', !show)
}

export function startContactWatchdog(): void {
  st.LAST_CONTACT_TS = performance.now()   // seed — else banner flashes on load
  window.setInterval(() => {
    const age = performance.now() - st.LAST_CONTACT_TS
    const show = age > THRESH_MS
    if (show === st.BANNER_ON) return
    st.BANNER_ON = show
    $('offline-banner').classList.toggle('hidden', !show)
  }, 1000)
}

/** Wake from a frozen/hidden tab: the held view is stale by an unknown amount, so
 *  fetch full state before anything renders, and tell the rig how long we were gone
 *  (it logs it — see POST /client/resume).*/
export function startResumeResync(resync: (v: any) => void): void {
  document.addEventListener('visibilitychange', async () => {
    if (document.visibilityState !== 'visible') return
    const gap = (performance.now() - st.LAST_CONTACT_TS) / 1000
    const s = await req('/status')
    if (s) resync(s)
    if (gap > 3) {
      boardFetch('/client/resume', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ gap_s: gap }),
      }).catch(() => {})
    }
  })
}
