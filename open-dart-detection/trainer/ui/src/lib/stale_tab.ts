/**
 * Stale-tab version watch.
 *
 * Compare THIS tab's FE_BUILD to /status.version. Start screen still
 * auto-reloads. Mid-game (the daily beta timer restarted under an open
 * match) shows a tap-to-reload banner — never force-reload a live visit.
*/
// Explicit .ts extensions: node --test drives this file (stale_tab.test.ts).
import { $ } from './dom.ts'
import { st } from './state.ts'
import { boardFetch, isRelay } from './transport.ts'
import { noteClock, paintClockLine } from './clock_line.ts'

// __FE_BUILD__: declared once in src/globals.d.ts

function startScreenVisible(){
  const s=$('start')
  return !!s && getComputedStyle(s).display!=='none'
}
function staleBanner(){ return $('stale-tab-banner') }
function hideStaleBanner(){ const b=staleBanner(); if(b) b.classList.add('hidden') }
function showStaleBanner(){
  const b=staleBanner(); if(!b) return
  b.classList.remove('hidden')
  if(!(b as HTMLElement).dataset.bound){
    (b as HTMLElement).dataset.bound='1'
    b.addEventListener('click', ()=>location.reload())
  }
}

/** Compare the board's version with this bundle's. On the start screen a mismatch RELOADS the
 *  page; mid-game it shows the tap-to-reload banner. Also seeds st.BACKEND_VER on first sight.*/
export function reloadIfStale(v: string | null | undefined): void {
  // Hosted (the hosted board page): FE_BUILD is the HUB bundle's build and `version`
  // is the RIG's deb — two release trains that only coincide by accident. Comparing
  // them painted a permanent "Board updated — tap to reload" on every hosted tab.
  // The hub redeploys its own bundle; nothing here to watch.
  if(isRelay()) return
  if(!v || v === 'dev') return  // desk / tests: telemetry.deb_version() → "dev"
  if(st.BACKEND_VER===null) st.BACKEND_VER=v
  if(v===__FE_BUILD__){ hideStaleBanner(); return }
  if(startScreenVisible()){ location.reload(); return }
  showStaleBanner()
}

/** The hashed main script a served page loads (`index-<hash>.js`), or null. Vite renames it
 *  whenever the bundle's bytes change, so it identifies the page's code exactly — the version
 *  number does not (a fix for a failed release is cut again under the SAME number).*/
export function bundleOf(html: string): string | null {
  const m = /assets\/(index-[^"'/]+\.js)/.exec(html)
  return m ? m[1] : null
}

function ownBundle(): string | null {
  const s = typeof document !== 'undefined' && document.querySelector
    ? document.querySelector('script[src*="/assets/index-"]') : null
  return s ? bundleOf('assets/' + (s.getAttribute('src') || '').split('/assets/')[1]) : null
}

const HOSTED_PEEK_MS = 60_000
let lastHostedPeek = 0

/** Hosted (the hosted board page): has the hub deployed a newer page than this tab runs?
 *  A tab left open across a deploy keeps running the code it loaded — one ran a
 *  bundle from before the crop fix and silently dropped every close-up from the
 *  opponent's board. Same answer as the LAN check: the start screen reloads, mid-game the
 *  tap-to-reload banner shows. Fails closed: no answer, no banner.
 *  cache 'no-cache' = a conditional request: the hub answers 304 on its ETag and the browser hands
 *  back its stored copy, so a minute's check costs a few bytes until a deploy actually lands.*/
export async function peekHostedBundle(
  get: () => Promise<Response> = () => fetch(location.pathname, { cache: 'no-cache', credentials: 'same-origin' }), // not-a-board-path: the hub's own page for this tab, to see if it was redeployed
  mine: string | null = ownBundle(),
  minGapMs = HOSTED_PEEK_MS,
): Promise<void> {
  if (!isRelay() || !mine) return
  const now = Date.now()
  if (minGapMs > 0 && now - lastHostedPeek < minGapMs) return
  lastHostedPeek = now
  let served: string | null = null
  try {
    const r = await get()
    if (!r.ok) return
    served = bundleOf(await r.text())
  } catch {
    return
  }
  if (!served) return
  if (served === mine) { hideStaleBanner(); return }
  if (startScreenVisible()) { location.reload(); return }
  showStaleBanner()
}

/** Version peek that must NOT stamp LAST_CONTACT_TS. /poll is what proves
 *  the board is scoring; a successful /status while /poll is dead would
 *  hide the offline banner (test_banner_clears_when_the_board_answers_again).*/
export async function peekBoardVersion(): Promise<void> {
  if (isRelay()) { await peekHostedBundle(); return }
  try {
    const r = await boardFetch('/status')
    if (!r.ok) return
    const body = await r.json() as { version?: string, clock_synced?: boolean }
    reloadIfStale(body.version)
    noteClock(body.clock_synced)
    paintClockLine()
  } catch {
    /* offline — the contact watchdog owns that banner*/
  }
}
