/**
 * The hosted page's boot (the hosted board page): seat through relay_boot,
 * paint the #relay-error overlay while that is not done, then start the ordinary core
 * loop exactly once and watch the hub for what the board cannot say.
 *
 * main.ts calls it behind the build-time `__DT_RELAY__`, so the LAN build tree-shakes
 * all of it. Every fetch here is a same-origin HUB path, never the board.
*/
import { relayProvider } from 'virtual:relay-provider'
import { kickPoll } from './poll'
import { refreshOnlineTurn } from './online_turn'
import {
  applyHostedBootChrome,
  hostedAutoRetryMs,
  hostedPaintKind,
  HOSTED_WAIT_MSG,
  waitForHostedGame,
  type HostedExtra,
} from '../lib/online/hosted_boot_chrome'
import { boardFetch } from '../lib/transport'
import { setHubFacts, type HubFacts } from '../lib/turn_view'
import { hostedHubStall, hostedStall } from '../lib/online/hosted_stall'
import { HubRequestError, hubCode, hubErrorMessage } from '../lib/online/hub_errors'
import { hostedRoomHref, nameFromMe, roomHref, setHostedPlayer, setHostedRoomId } from '../lib/online/hosted_player'
import { installRematch, leaveRematch, noteHubState, onRematchSummary, setSummaryOpener } from '../lib/online/rematch'
import { openSummary, setRematchHooks } from '../panes/summary'

let startCore: () => void = () => { throw new Error('startHosted() not called') }
let retryTimer: ReturnType<typeof setTimeout> | undefined
let coreStarted = false
let errorWired = false
/** Start of the current seat attempt's wait window (auto-retries share it; Try again restarts it).*/
let waitStarted: number | null = null
/** Seated: relay_boot succeeded. An error after that is a real outage, never a "still starting".*/
let seated = false
let mySlot: number | null = null
let hubWatchStarted = false
let hubEnded = false
/** True once this page session has shown a live game. A `done` hub status after
 *  that keeps the game-over summary; before that it is a rejoin of a finished match.*/
let liveRevealed = false

const matchId = (): string => location.pathname.split('/').filter(Boolean).pop() || ''

function cancelRetry(): void {
  if (retryTimer) { clearTimeout(retryTimer); retryTimer = undefined }
}

function hostedEls() {
  return {
    start: document.getElementById('start'),
    overlay: document.getElementById('relay-error'),
    msg: document.getElementById('relay-error-msg'),
    retry: document.getElementById('relay-error-retry'),
    end: document.getElementById('relay-error-void'),
    claim: document.getElementById('relay-error-claim') as HTMLAnchorElement | null,
  }
}

function hideRelayError(): void {
  applyHostedBootChrome(hostedEls(), 'ready')
}

/** End the match on the hub, then leave — a failed void still leaves (a stuck page is worse).*/
async function voidMatchAndLeave(href: string): Promise<void> {
  try {
    await fetch('/api/matches/' + encodeURIComponent(matchId()) + '/void', {  // not-a-board-path: dart-room hub void, same-origin, not the board
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: '{}',
    })
  } catch { /* leave anyway*/ }
  location.href = href
}

function paintRelayError(msg: string, extra: (HostedExtra & { ended?: boolean }) | undefined, kind: 'error' | 'wait' = 'error'): void {
  const back = document.getElementById('relay-error-back') as HTMLAnchorElement | null
  applyHostedBootChrome(hostedEls(), kind === 'wait' ? 'connecting' : 'error', extra, msg)
  // The room the match belongs to: the hub's /state always names it (relay_boot / the hub
  // watch store it), so "Back to room" returns there rather than to /my-rooms.
  if (back) back.href = extra?.roomId ? roomHref(extra.roomId) : hostedRoomHref()
  if (errorWired) return
  errorWired = true
  document.getElementById('relay-error-retry')?.addEventListener('click', () => {
    cancelRetry()
    waitStarted = null                  // a fresh wait window for the new attempt
    void startRelayThenBoot()
  })
  document.getElementById('relay-error-void')?.addEventListener('click', () => {
    cancelRetry()
    void voidMatchAndLeave(back?.href || hostedRoomHref())
  })
}

/** The hub's public match state — same-origin hub API, not the board.*/
async function readHubFacts(): Promise<HubFacts | null> {
  try {
    const r = await fetch('/api/matches/' + encodeURIComponent(matchId()) + '/state', {  // not-a-board-path: dart-room hub public match state, same-origin, not the board
      credentials: 'same-origin', headers: { Accept: 'application/json' },
    })
    if (!r.ok) return null
    const b = await r.json()
    noteHubState(b)
    if (typeof b.room_id === 'string' && b.room_id.trim()) setHostedRoomId(b.room_id)
    return {
      status: b.status, players: b.players, seats: b.seats, holder: b.holder,
      holder_player: b.holder_player, last_visit_busted: b.last_visit_busted,
      leg_just_won: b.leg_just_won, winner: b.winner,
      voided_by: b.voided_by, voided_by_seat: b.voided_by_seat,
      cfg: b.cfg && typeof b.cfg === 'object' ? b.cfg : null,
    }
  } catch { return null }
}

/**
 * What the board cannot tell us — the opponent's seat, a board that dropped, a match the
 * OTHER player ended. One read every 5 s; the LAN tablet never does
 * this (offline-first). A voided match takes the page down to an overlay that says who
 * ended it, instead of leaving a stale board on screen.
*/
const HUB_WATCH_MS = 5000
function startHubWatch(roomId?: string): void {
  if (hubWatchStarted) return
  hubWatchStarted = true
  const tick = async () => {
    const f = await readHubFacts()
    if (!f) return
    setHubFacts(f)
    refreshOnlineTurn()
    if (hostedHubStall(f.status, liveRevealed) && !hubEnded) {
      hubEnded = true
      paintRelayError(hostedStall(f, mySlot).msg, { roomId, retryable: false, ended: true })
    }
  }
  void tick()
  setInterval(() => { void tick() }, HUB_WATCH_MS)
}

/** Hub fetch for relay_boot — hub paths on THIS origin, deliberately not boardFetch.*/
async function hubJson(u: string, init?: { method?: string; body?: string }): Promise<any> {
  const r = await fetch(u, {  // not-a-board-path: dart-room hub API (matches/state, live-token, board-http), same-origin, not the board
    method: init?.method || 'GET',
    credentials: 'same-origin',
    headers: init?.body
      ? { 'Content-Type': 'application/json', Accept: 'application/json' }
      : { Accept: 'application/json' },
    body: init?.body,
  })
  if (!r.ok) {
    // The hub's {error, code} is the message; a bare "504" on a dartboard is not.
    let body: unknown = null
    try { body = await r.json() } catch { /* not JSON — hubErrorMessage falls back*/ }
    throw new HubRequestError(hubErrorMessage(r.status, body), r.status, hubCode(body))
  }
  return r.json()
}

function startCoreOnce(): void {
  if (coreStarted) return
  coreStarted = true
  installRematch()
  setSummaryOpener(() => openSummary({ onlyIfOver: true }))
  setRematchHooks({ onSummary: onRematchSummary, onLeave: leaveRematch })
  document.getElementById('online-end')?.addEventListener('click', () => {
    if (!confirm('End this match?')) return
    void voidMatchAndLeave(hostedRoomHref())
  })
  startCore()
}

async function startRelayThenBoot(): Promise<void> {
  if (!relayProvider) { startCoreOnce(); return }
  const { relayBoot } = await import('./relay_boot')
  seated = false
  if (waitStarted == null) waitStarted = Date.now()
  paintRelayError(HOSTED_WAIT_MSG, { retryable: false }, 'wait')
  const meP = fetch('/api/auth/me', { credentials: 'same-origin' })  // not-a-board-path: dart-room session identity, same-origin, not the board
    .then(r => r.ok ? r.json() : null).catch(() => null)
  let lastExtra: HostedExtra | undefined
  let lastMsg = ''
  // relayBoot tears down any previous boot (Try again) before it starts this one.
  const ok = await relayBoot({
    hubJson,
    connect: relayProvider.connect,
    matchId: matchId(),
    connId: relayProvider.connIdFromStorage(localStorage),
    visitPictures: relayProvider.visitPictures,
    onTick: () => kickPoll(),
    onRecovered: () => { if (!hubEnded) hideRelayError() },
    onSeated: (slot) => { mySlot = slot },
    // #start (dismissed only by boot(), which never runs on a failed seat) is an opaque
    // full-screen overlay ABOVE #msg — writing #msg alone leaves the user staring at a blank
    // start picker. #relay-error sits above #start (index.html) and is reused for a later
    // live-lane drop too (that onDown fires after startCore(), when the ordinary #msg would
    // just get overwritten by the next poll tick). Leave / End match / Try again sit on that
    // overlay so a match with no board seated is not a dead end.
    onError: (m, extra) => {
      lastExtra = extra
      lastMsg = m
      const waited = seated || waitStarted == null ? Infinity : Date.now() - waitStarted
      const kind = hostedPaintKind(extra, waited)
      paintRelayError(kind === 'wait' ? HOSTED_WAIT_MSG : m, extra, kind)
    },
  })
  const n = nameFromMe(await meP)
  if (n) setHostedPlayer(n)
  if (!ok) {
    const delay = hostedAutoRetryMs(lastExtra, Date.now() - (waitStarted ?? Date.now()))
    if (delay != null) {
      cancelRetry()
      retryTimer = setTimeout(() => { void startRelayThenBoot() }, delay)
    }
    return
  }
  cancelRetry()
  seated = true
  waitStarted = null
  startCoreOnce()
  startHubWatch(lastExtra?.roomId)
  // A reload of /board/<id> after the match is already done still finds leftover
  // game-over state on the board. Check the hub BEFORE waiting: leftover `/status.state`
  // would otherwise look ready and paint that leftover board instead of the stall.
  {
    const bootFacts = await readHubFacts()
    if (bootFacts) setHubFacts(bootFacts)
    if (hubEnded || hostedHubStall(bootFacts?.status, liveRevealed)) {
      hubEnded = true
      const why = hostedStall(bootFacts, mySlot)
      paintRelayError(why.msg, { retryable: false, roomId: lastExtra?.roomId, ended: true })
      return
    }
  }
  // Wait for the board's game. When it does not come, ask the hub WHY and say that — the
  // opponent's missing board is a wait, an ended match is the end, only a stuck board of
  // our own is an error ("Your board did not start the match" for all three).
  for (;;) {
    const outcome = await waitForHostedGame(
      () => boardFetch('/status').then(r => r.json()),
    )
    if (outcome === 'ready') {
      // Hub watch may have stalled while we waited (match already done/voided on boot).
      if (hubEnded) return
      const facts = await readHubFacts()
      if (facts) setHubFacts(facts)
      if (hostedHubStall(facts?.status, liveRevealed)) {
        hubEnded = true
        const why = hostedStall(facts, mySlot)
        paintRelayError(why.msg, { retryable: false, roomId: lastExtra?.roomId, ended: true })
        return
      }
      liveRevealed = true
      hideRelayError()
      return
    }
    const facts = await readHubFacts()
    if (facts) setHubFacts(facts)
    const why = hostedStall(facts, mySlot)
    const roomId = lastExtra?.roomId
    if (why.kind === 'wait') {
      paintRelayError(why.msg, { retryable: false, roomId }, 'wait')
      continue                                  // it resolves on its own — keep checking
    }
    if (why.over) hubEnded = true
    paintRelayError(why.msg || lastMsg, { retryable: why.retry, roomId, ended: why.over })
    return
  }
}

/**
 * Boot the hosted page. `core` starts the ordinary loop (/poll + /status + resume all go
 * through boardFetch), so it runs only after relayBoot has swapped the transport —
 * earlier would send a destructive /poll at the HUB's origin before any board is known.
*/
export function startHosted(core: () => void): void {
  startCore = core
  void startRelayThenBoot()
}
