/**
 * Relay-mode startup for the hosted page at the hosted board page.
 *
 * Seat first, then swap the transport, then let main.ts boot the ordinary game
 * loop. Nothing here scores or renders — it only decides which Pi this tab is
 * talking to and how packets reach it.
*/
// Explicit .ts extensions: node --test/--experimental-strip-types resolves this
// module directly (relay_boot.test.ts drives the two-board seat pick and the tick
// damper), and ESM resolution has no extension guessing. Vite resolves the same
// file id either way, so the bundle is unchanged.
import { setBoardTransport } from '../lib/transport.ts'
import { relayTransport, stillQueue, type RpcPort } from '../lib/online/relay_transport.ts'
import { setHostedRoomId } from '../lib/online/hosted_player.ts'
import { BOARD_NOT_ANSWERING, isTunnelDown, statusOf, tunnelWatch } from '../lib/online/hub_errors.ts'
import { initCropStrip, noteBoardTick, noteVisitWarp, offerCrop, type VisitPictures } from './dart_crop_strip.ts'
import { initBullPics, offerBullCrop } from './bull_screen.ts'
// The MatchView's pure crop-wire parser, by path: relay_boot.test.ts runs under bare node, which
// cannot resolve the @ocd/matchview alias (vite and tsc can). The module has no imports.
import { parseCropAttrs } from '../matchview/crop_wire.ts'
import { isBullCrop } from '../lib/online/bull_pics.ts'
import { noteRematchRing, setLaneMembers, setViewerNpub } from '../lib/online/rematch.ts'
import { notePic, picStats, readDone, readStart } from '../lib/online/pic_stats.ts'

// The picture report, readable from the browser console: what this
// page did with every opponent picture — the same object the Feedback report attaches.
;(globalThis as Record<string, unknown>).__ocdPictures = picStats

const STILL_TOPIC = 'board.still'
const WARP_TOPIC = 'board.still/visit.warp'
/** One camera close-up per dart the OPPONENT holds.*/
const CROP_TOPIC = 'board.still/dart.crop'

function concatChunks(chunks: Uint8Array[]): Uint8Array {
  const n = chunks.reduce((a, c) => a + c.byteLength, 0)
  const out = new Uint8Array(n)
  let o = 0
  for (const c of chunks) { out.set(c, o); o += c.byteLength }
  return out
}

function bytesToResponse(chunks: Uint8Array[], headers: Record<string, string>): Response {
  const u8 = concatChunks(chunks)
  const copy = new Uint8Array(u8.byteLength)
  copy.set(u8)
  return new Response(copy.buffer, { headers })
}

function jpegBlobUrl(chunks: Uint8Array[]): string {
  const u8 = concatChunks(chunks)
  const copy = new Uint8Array(u8.byteLength)
  copy.set(u8)
  return URL.createObjectURL(new Blob([copy.buffer], { type: 'image/jpeg' }))
}

let recapWarpUrl: string | null = null

function attachRecapWarp(chunks: Uint8Array[]): void {
  const fig = document.getElementById('recap-warp')
  const img = document.getElementById('recap-warp-img') as HTMLImageElement | null
  if (!fig || !img) return
  if (recapWarpUrl) URL.revokeObjectURL(recapWarpUrl)
  recapWarpUrl = jpegBlobUrl(chunks)
  img.src = recapWarpUrl
  const pane = document.getElementById('summary-pane')
  if (pane && !pane.classList.contains('hidden')) fig.classList.remove('hidden')
}

let recapPaneWatched = false

function watchRecapPane(): void {
  if (typeof document === 'undefined' || recapPaneWatched) return
  const pane = document.getElementById('summary-pane')
  if (!pane) return
  recapPaneWatched = true          // the lane can restart; the observer must not stack
  const sync = () => {
    const fig = document.getElementById('recap-warp')
    if (!fig || !recapWarpUrl) return
    fig.classList.toggle('hidden', pane.classList.contains('hidden'))
  }
  new MutationObserver(sync).observe(pane, { attributes: true, attributeFilter: ['class'] })
}

/** The opponent's whole-board photo for the end-of-match recap. The live view of it is the
 *  #dart-crops cover (dart_crop_strip.noteVisitWarp): the small corner card
 *  and its enlarged view that used to show it here are gone.*/
export function showVisitWarp(chunks: Uint8Array[]): void {
  attachRecapWarp(chunks)
}

/** Safety re-read when no tick arrives — the hosted equivalent of the poll floor.*/
const SAFETY_MS = 5000

/**
 * The live lane going down and coming back.
 *
 * `onDown` used to be an empty function. A dropped lane therefore left this tab
 * holding a dead `performRpc`, so every calibrate still turned into a raw 409 that
 * said nothing, the visit warp stopped arriving, and NOTHING on screen said the
 * live view had gone — the game kept playing over the tunnel, which is exactly what
 * made it invisible. The lane is now a restartable unit: mint a fresh token, close
 * the old room object, reconnect, and say so while it is down.
 *
 * Capped at 10 s: the board is seated for the whole match, so there is no long
 * outage worth backing off past a few seconds of the opponent not seeing the board.
*/
export const LANE_RETRY_CAP_MS = 10000
export const LANE_RETRY_START_MS = 1000

/** attempt 0 = the first retry after a drop. Pure, so the schedule is testable.*/
export function laneBackoffMs(attempt: number): number {
  const n = Math.max(0, Math.floor(attempt))
  return Math.min(LANE_RETRY_START_MS * Math.pow(2, n), LANE_RETRY_CAP_MS)
}

export const LANE_DOWN_MSG = 'live view reconnecting…'

/**
 * A health rebuild (LaneConn.watchHealth) backs off on its own streak: a successful reconnect
 * resets the drop retry's `attempt`, so without this a room that keeps sticking would be rebuilt
 * at the 1 s floor forever. The streak is forgotten after this long without a health rebuild.
*/
export const HEALTH_STREAK_RESET_MS = 60000

/**
 * The one thing a player must be able to see: the live view is gone.
 *
 * A strip, not the #relay-error overlay — scoring still works over the tunnel while
 * the lane is down, and blanking the board over a lost picture would be the worse
 * failure. Built here rather than in index.html so the LAN build carries no dead
 * markup for a lane it does not have.
*/
export function setLaneStatus(down: boolean, msg = LANE_DOWN_MSG): void {
  // createElement, not just `document`: node --test stubs a getElementById-only
  // document, and a status strip must never be able to throw into the boot path.
  if (typeof document === 'undefined' || typeof document.createElement !== 'function') return
  let el = document.getElementById('relay-lane-status')
  if (!down) { el?.remove(); return }
  if (!el) {
    el = document.createElement('div')
    el.id = 'relay-lane-status'
    el.className = 'fixed top-0 left-1/2 -translate-x-1/2 z-[70] mt-1 px-3 py-1 '
      + 'rounded-b-theme text-xs font-bold bg-warn text-warn-contrast'
    document.body.appendChild(el)
  }
  el.textContent = msg
}

/**
 * Hosts this page's Content-Security-Policy refused to connect to.
 *
 * The token-bearing console lines left after the SDK's own loggers were silenced are not
 * script output at all: they are Chrome's CSP violation reports ("Connecting to 'ws://…
 * ?access_token=…' violates … connect-src", "Fetch API cannot load …/validate?access_token=…"),
 * printed by the browser for every attempt — 6 per attempt, and the lane retried forever
 * (666 lines in one session). No script can suppress those, but a host the page's own
 * policy refuses will refuse every retry too: stop asking. Fixing the policy (connect-src
 * must list the live-lane URL) is the hub's side.
*/
const cspBlocked = new Set<string>()
let cspWatching = false
function watchCsp(): void {
  if (cspWatching || typeof document === 'undefined' || typeof document.addEventListener !== 'function') return
  cspWatching = true
  document.addEventListener('securitypolicyviolation', (e: any) => noteCspViolation(e && e.blockedURI))
}
/** One CSP violation report. Non-URL reports ('inline', 'eval') name no host — ignored.*/
export function noteCspViolation(blockedURI: unknown): void {
  try { cspBlocked.add(new URL(String(blockedURI || '')).host) } catch { /* not a URL*/ }
}
export function cspRefuses(url: string): boolean {
  try { return cspBlocked.has(new URL(url).host) } catch { return false }
}
export const LANE_CSP_MSG = 'live view unavailable on this page'

/** What the relay adapter hands back. One room, closeable, maybe with an RPC port.*/
export type LaneConn = {
  close(): void
  performRpc?: RpcPort
  /** Hosted pages currently in this live room. Missing on a lane that cannot list them.*/
  watchMembers?: (onChange: (npubs: string[]) => void) => void
  /** Calls back ONCE when the room is alive but unhealthy — stuck between reconnecting and
   *  connected, or resumed while the tab was hidden (live report v79). The page rebuilds the lane.*/
  watchHealth?: (onUnhealthy: (reason: string) => void) => void
  registerByteStreamHandler?: (topic: string, cb: (reader: any, info: { identity: string }) => void) => void
}

export type RelayDeps = {
  /** Hub fetch — NOT boardFetch: these are hub paths, on this origin.*/
  hubJson: (url: string, init?: { method?: string; body?: string }) => Promise<any>
  /** Relay-lane adapter. Same shape hub_bootstrap's connect() returns.*/
  connect: (url: string, token: string, onData: (topic: string, payload: any, from?: string) => void,
            onDown: () => void) => Promise<LaneConn>
  matchId: string
  connId: string
  /** Pictures for a visit that has no camera.*/
  visitPictures?: VisitPictures | null
  /** Called when rev moves (or on the safety interval) so the UI re-reads.*/
  onTick: () => void
  onError: (msg: string, extra?: RelayErrorInfo) => void
  /** The tunnel answered again after onError(BOARD_NOT_ANSWERING) — take the overlay down.*/
  onRecovered?: () => void
  /** This viewer's seat, once known — the hosted page names the OTHER seat when it waits.*/
  onSeated?: (slot: number) => void
}

/** What the build injects as `virtual:relay-provider` (null on LAN): the lane adapter
 *  plus the per-tab connection id. Declared once here; relay_none.ts and env.d.ts use it.*/
export type RelayProvider = {
  connect: RelayDeps['connect']
  connIdFromStorage(s: Storage): string
  visitPictures?: VisitPictures | null
}

/** Extra chrome for the hosted error overlay (leave / retry / end).*/
export type RelayErrorInfo = {
  roomId?: string
  retryable?: boolean
  /** false = this viewer holds no seat here: no End match (it 403s), offer the room's
   *  "Play seat 2 on my board" card instead.*/
  seated?: boolean
}

function roomIdOf(state: any): string | undefined {
  const id = state && typeof state.room_id === 'string' ? state.room_id.trim() : ''
  return id || undefined
}

function fail(d: RelayDeps, msg: string, extra?: RelayErrorInfo): false {
  d.onError(msg, extra)
  return false
}

/**
 * The viewer's own npub, from the live-token reply.
 *
 * A member identity is `<npub>.<conn>` (hub routes/matches.py::live_token); a
 * spectator's is `spec.<conn>` and carries no npub at all, which is why role is
 * checked rather than the string shape. Neither an npub nor a conn id can contain
 * a '.', so the split is unambiguous.
*/
export function viewerNpub(tok: any): string {
  if (!tok || tok.role !== 'member') return ''
  const id = String(tok.identity || '')
  const dot = id.lastIndexOf('.')
  return (dot === -1 ? id : id.slice(0, dot)).trim().toLowerCase()
}

/**
 * Which seat is THIS viewer's, in the hub's index-addressed [slot0, slot1] arrays.
 *
 * Taking the first non-null board_identity handed seat 1's player seat 0's board:
 * the Pi then answered "not your seat" for every read and that tab never painted.
 * Two real boards is the whole point of the product, so the seat has to be the
 * viewer's own, or nothing.
*/
export function seatIndexFor(npubs: any, npub: string): number {
  if (!npub || !Array.isArray(npubs)) return -1
  return npubs.findIndex(
    (p: any) => typeof p === 'string' && p.trim().toLowerCase() === npub)
}

/**
 * Tick damper. board.tick is a nudge carrying only `rev` (live_lane.tick_payload);
 * kicking the poll on ANY tick re-read the board, and while reads used to publish
 * a tick of their own that closed a self-sustaining loop at round-trip rate. Both
 * halves are fixed: the Pi no longer ticks on a read, and a tick whose rev has not
 * moved (or which carries no rev at all) is ignored here. `last` is per publisher:
 * two boards in one room each have their own rev and must not defeat each other.
*/
export function revGate(): (payload: any, from?: string) => boolean {
  const last = new Map<string, number>()
  return (payload: any, from = '') => {
    const rev = payload == null ? undefined : payload.rev
    if (typeof rev !== 'number' || !Number.isFinite(rev)) return false
    if (last.get(from) === rev) return false
    last.set(from, rev); return true
  }
}

/**
 * Which participants may paint the visit warp: this seat's board and the
 * opponent's board — never a tablet or a spectator.
 *
 * ANY board passes, not only the one seated when this tab booted. Go seats both
 * boards at once, so this page often opens before the opponent's board has
 * reported in: `seats[1 - slot].board_identity` was null, the filter was fixed
 * with it, and every still from the opponent was dropped for the whole match —
 * the recap then showed this board's own last visit, not the opponent's checkout.
 * The hub names boards `board-<rig_id>` (match_service.py) and only the two seated
 * boards hold a token for this match's room, so "a board" is already "one of the two".
 *
 * FAILS OPEN when the relay SDK gives us no identity at all. The python side of
 * that SDK hands its byte-stream callback an EMPTY participant identity (measured
 * in the two-board suite) — if the browser side can do the same, a gate
 * that fails closed drops every still and the feature silently does nothing. That
 * is the exact failure mode that hid the missing `await` and the unjoined room for
 * months. The filter is anti-noise, not a security boundary: the room is already
 * seat-scoped by the hub's token, so accepting an unattributable stream costs a
 * wrong picture at worst, while rejecting one costs the whole feature.
*/
/** The hub's board identities (match_service.py `board_identity`).*/
export const BOARD_IDENTITY_PREFIX = 'board-'
let warnedNoIdentity = false
export function warpSourceFilter(own: string, opponent: unknown): (info: { identity?: string } | undefined) => boolean {
  const opp = typeof opponent === 'string' && opponent ? opponent : null
  return (info) => {
    const id = info && info.identity
    if (!id) {
      // Once per page, not per stream: one match once printed 26 identical warnings.
      if (!warnedNoIdentity) {
        warnedNoIdentity = true
        console.debug('[relay] byte streams arrive with no participant identity — accepting; ' +
                      'the source filter cannot attribute them')
      }
      return true
    }
    return id === own || id === opp || id.startsWith(BOARD_IDENTITY_PREFIX)
  }
}

/**
 * Tears down the running boot (if any): fences its callbacks, closes its room,
 * cancels its lane retry and its safety tick. The hosted overlay's Try again
 * re-runs relayBoot() on the same tab, and the first boot's room and 5 s poll
 * floor used to survive that — two rooms on one identity (the server kicks one)
 * and two safety ticks. relayBoot calls this on entry, so re-entry is idempotent.
*/
let stopActive: (() => void) | null = null
let bootGen = 0
export function stopRelay(): void {
  bootGen++                         // a boot still awaiting the hub is superseded too
  const s = stopActive
  stopActive = null
  s?.()
}

const SIGN_IN_TO_SEE = 'sign in as one of this match’s players to see the board'

export async function relayBoot(d: RelayDeps): Promise<boolean> {
  stopRelay()
  const gen = bootGen
  watchCsp()
  let state: any
  try {
    state = await d.hubJson(`/api/matches/${encodeURIComponent(d.matchId)}/state`)
  } catch (e) {
    if (gen !== bootGen) return false
    // A refusal carries the hub's own words (HubRequestError); a network throw does not.
    return fail(d, statusOf(e) !== null && e instanceof Error && e.message
      ? e.message : 'cannot reach ocdarts.com')
  }
  // Superseded while awaiting (a newer boot or stopRelay ran): say nothing, touch nothing.
  if (gen !== bootGen) return false
  const roomId = roomIdOf(state)
  if (roomId) setHostedRoomId(roomId)
  const seats: any[] = Array.isArray(state?.seats) ? state.seats : []
  if (!seats.some((s: any) => s?.board_identity)) {
    // Say where the fix is: the room's "Play on my board" — the overlay's Back
    // to room button goes straight there (/r/<room_id>).
    return fail(d, 'No board is playing this match yet — back in the room, pick your board and press “Play on my board”', { roomId, retryable: true })
  }
  let tok: any
  try {
    tok = await d.hubJson(
      `/api/matches/${encodeURIComponent(d.matchId)}/live-token?conn=${encodeURIComponent(d.connId)}`)
  } catch (e) {
    if (gen !== bootGen) return false
    // 403 watch_auth_required: the viewer is not signed in as a player (or a room member).
    // Trying again will not change that; say what will.
    if (statusOf(e) === 403) return fail(d, SIGN_IN_TO_SEE, { roomId, seated: false })
    return fail(d, 'live lane unavailable', { roomId, retryable: true })
  }
  if (gen !== bootGen) return false
  // Seat AFTER the token: the token reply is the only place the hub tells this page
  // who it is (the /state envelope is public and names both players, not the viewer).
  const me = viewerNpub(tok)
  if (me) setViewerNpub(me)
  if (!me) {
    return fail(d, SIGN_IN_TO_SEE, { roomId, seated: false })
  }
  const slot = seatIndexFor(state?.player_npubs, me)
  if (slot < 0) {
    return fail(d, 'you are not seated in this match', { roomId, seated: false })
  }
  d.onSeated?.(slot)
  const identity = seats[slot]?.board_identity
  if (!identity) {
    return fail(d, 'Your board is not in this match yet — back in the room, pick it and press “Play on my board”', { roomId, retryable: true })
  }
  // Tunnel health: every board.http is one hub round-trip that ends in a 504 when
  // the Pi is silent. One is a blip; TUNNEL_DEAD_AFTER in a row is "your board is
  // not answering" — said once, on #relay-error, with Try again / Back to room
  // Success after that takes the overlay down again.
  const tunnel = tunnelWatch()
  const hubRpc: RpcPort = async (_dest, _method, payload) => {
    let out: any
    try {
      out = await d.hubJson(
        `/api/matches/${encodeURIComponent(d.matchId)}/board-http`,
        { method: 'POST', body: payload },
      )
    } catch (e) {
      const s = statusOf(e)
      // gen: a torn-down boot's transport may still answer a poll until the next boot
      // installs its own — its outage verdict is not this page's any more.
      if (s !== null && isTunnelDown(s) && tunnel.note(false) === 'dead' && gen === bootGen) {
        d.onError(BOARD_NOT_ANSWERING, { roomId, retryable: true })
      }
      throw e
    }
    if (tunnel.note(true) === 'recovered' && gen === bootGen) d.onRecovered?.()
    return typeof out === 'string' ? out : JSON.stringify(out)
  }
  // JSON writes stay on the takeover tunnel (play must not wait on Pi ICE).
  // Calibrate stills ride the live-lane byte stream once this tab AND the board
  // are in the room.
  // Tunnel-only transport from here on. It is also what the page falls BACK to
  // whenever the live lane is down: play keeps working over board.http, and a
  // still asks the board through the tunnel (which refuses it) instead of being
  // handed to a `performRpc` belonging to a room that no longer exists.
  const tunnelOnly = () => relayTransport(hubRpc, identity)
  setBoardTransport(tunnelOnly())
  const moved = revGate()
  // Calibrate stills: only this board's bytes — any room participant can publish
  // on these topics, and the board.http path this replaced was a seat-gated
  // reply from the board identity.
  // Same fail-open rule as warpSourceFilter, and for the same reason.
  const fromBoard = (info: { identity?: string } | undefined) =>
    !info || !info.identity ? true : info.identity === identity
  // The visit warp is the OTHER seat's view of a board it cannot see: a board
  // publishes its own 178 mm still on pull, so the opponent's board is the one
  // whose warp this tab wants. Own board too — recap on a checkout.
  const fromEitherBoard = warpSourceFilter(identity, seats[1 - slot]?.board_identity)
  // Close-ups do NOT use that filter: it passes this page's own board, and the thrower
  // must never see their own darts. Who may paint is decided in lib/online/dart_crops.ts
  // (own board refused, own seat refused, opponent's visit only).
  initCropStrip(identity, { visitPictures: d.visitPictures })
  initBullPics(identity)

  // One lane at a time. `epoch` fences a dead connection's callbacks: a room that
  // drops AFTER we have already replaced it must not take the new one down with it.
  let conn: LaneConn | null = null
  let epoch = 0
  let attempt = 0
  let retryTimer: ReturnType<typeof setTimeout> | undefined
  let firstToken: any = tok         // already minted for the seat check — spend it once
  let healthStreak = 0
  let lastHealthAt = 0

  const closeConn = (c: LaneConn | null) => { try { c?.close() } catch { /* already gone*/ } }

  const scheduleLaneRetry = () => {
    if (retryTimer) return
    const wait = laneBackoffMs(attempt++)
    retryTimer = setTimeout(() => { retryTimer = undefined; void startLane() }, wait)
    // A pending retry must not be the reason a process stays alive. In a browser
    // this is a no-op (setTimeout returns a number); under node --test it is what
    // keeps a suite that boots a doomed lane from hanging on its own backoff.
    ;(retryTimer as any)?.unref?.()
  }

  const laneDown = () => {
    setLaneMembers([])
    setLaneStatus(true)
    // Drop back to the tunnel: a stale performRpc answers every still with a raw
    // 409 that names nothing, which is what "it just stopped working" looked like.
    setBoardTransport(tunnelOnly())
    scheduleLaneRetry()
  }

  // The room is up but unhealthy: the SDK holds byte streams (the close-ups) until it is
  // `connected` again, while ticks keep flowing — play went on and the pictures stopped until a
  // reload (live report v79). Rebuild exactly as a drop does: laneDown → one retry in flight →
  // startLane closes the room, mints a fresh token and reconnects.
  const laneUnhealthy = (reason: string) => {
    const now = Date.now()
    if (now - lastHealthAt > HEALTH_STREAK_RESET_MS) healthStreak = 0
    attempt = Math.max(attempt, healthStreak)
    healthStreak++
    lastHealthAt = now
    notePic('lane', 'rebuild', { reason })
    laneDown()
  }

  async function startLane(): Promise<void> {
    const mine = ++epoch
    // Close the PREVIOUS room object FIRST — before the token round trip, not
    // after it. The SDK keeps a signal socket and its own reconnect timers alive
    // until it is told not to, and two rooms on one identity means the server
    // kicks one of them. Closing up front also means a run of failed token mints
    // cannot leave a dead room object alive for the rest of the match; the only
    // way back into here is a retry, and a retry only happens once the lane is
    // already down.
    const prev = conn
    conn = null
    closeConn(prev)
    // A FRESH token every attempt. The one this tab came up with is short-lived,
    // and an expired token is among the likelier reasons the lane went down.
    let t: any = firstToken
    firstToken = null
    if (!t) {
      try {
        t = await d.hubJson(
          `/api/matches/${encodeURIComponent(d.matchId)}/live-token?conn=${encodeURIComponent(d.connId)}`)
      } catch {
        if (mine === epoch) laneDown()
        return
      }
    }
    if (mine !== epoch) return
    if (t && typeof t.url === 'string' && cspRefuses(t.url)) {
      // This page's policy refused that host already: every retry is refused the same way
      // and only prints the token again. Play continues over the tunnel.
      setBoardTransport(tunnelOnly())
      setLaneStatus(true, LANE_CSP_MSG)
      return
    }
    let c: LaneConn
    try {
      c = await d.connect(t.url, t.token,
        (topic, payload, from) => {
          if (mine !== epoch) return
          if (topic === 'match.rematch') {
            const id = payload && payload.match_id
            if (!id || id === d.matchId) noteRematchRing()
            return
          }
          if (topic === 'board.tick' && moved(payload, from)) { noteBoardTick(); d.onTick() }
        },
        () => { if (mine === epoch) laneDown() })
    } catch {
      if (mine === epoch) laneDown()
      return
    }
    if (mine !== epoch) { closeConn(c); return }
    conn = c
    c.watchHealth?.(reason => { if (mine === epoch && !retryTimer) laneUnhealthy(reason) })
    // A rebuilt lane: re-read the match now, as a fresh load would, instead of on the next tick.
    if (mine > 1) d.onTick()
    // Before the no-RPC return: a lane that only carries ticks still knows who is here,
    // and Same game again is hidden until the opponent's page is one of them.
    c.watchMembers?.(npubs => { if (mine === epoch) setLaneMembers(npubs) })
    if (!c.performRpc || !c.registerByteStreamHandler) {
      // A lane with no RPC port carries ticks and nothing else. That is the poll
      // floor with extra steps, not an outage — do not nag about it.
      setLaneStatus(false)
      attempt = 0
      return
    }
    const q = stillQueue()
    c.registerByteStreamHandler(STILL_TOPIC, (reader, info) => {
      if (mine !== epoch || !fromBoard(info)) return
      void reader.readAll().then((chunks: Uint8Array[]) => {
        const attrs = (reader.info && reader.info.attributes) || {}
        const h: Record<string, string> = { 'content-type': reader.info?.mimeType || 'image/jpeg' }
        for (const [k, v] of Object.entries(attrs)) h[k] = String(v)
        q.push(String(reader.info?.name || ''), bytesToResponse(chunks, h))
      })
    })
    c.registerByteStreamHandler(WARP_TOPIC, (reader, info) => {
      if (mine !== epoch) { notePic('warp', 'stale_lane'); return }
      const from = String((info && info.identity) || '')
      if (!fromEitherBoard(info)) { notePic('warp', 'not_a_seated_board', { from }); return }
      // Which board's view the page shows last matters for the end-of-match picture: a page
      // that kept its own board instead of the checkout is recorded with the sender.
      notePic('warp', from && from === identity ? 'kept_own_board' : 'kept', { from })
      const ticket = readStart('warp')
      void reader.readAll().then((chunks: Uint8Array[]) => {
        readDone(ticket)
        showVisitWarp(chunks)
        // The opponent's board — never this page's own — for the "checking their darts" view.
        if (!(from && from === identity)) noteVisitWarp(jpegBlobUrl(chunks))
      }, () => readDone(ticket, true))
    })
    c.registerByteStreamHandler(CROP_TOPIC, (reader, info) => {
      // Counted on ARRIVAL, before the read: a crop used to be noted only after its read
      // finished, so one that hung or was dropped here left no trace.
      if (mine !== epoch) { notePic('crop', 'stale_lane'); return }
      notePic('crop', 'arrived')
      const ticket = readStart('crop')
      void reader.readAll().then((chunks: Uint8Array[]) => {
        readDone(ticket)
        if (mine !== epoch) { notePic('crop', 'stale_lane'); return }
        const a = (reader.info && reader.info.attributes) || {}
        const c = parseCropAttrs(a)
        // A bull-off dart names its round: it waits for that round's reveal on the bull
        // screen and never reaches the leg's strip.
        if (c.bull !== null) {
          if (isBullCrop({ bull: c.bull })) {
            offerBullCrop({ bull: c.bull, seat: c.seat,
              from: String((info && info.identity) || '') }, chunks)
          }
          return
        }
        offerCrop({
          visit: c.visit,
          idx: c.idx,
          from: String((info && info.identity) || ''),
          seat: c.seat,
          tHoldMs: c.tHoldMs,
          tSentMs: c.tSentMs,
          score: c.score,
        }, chunks)
      }, () => readDone(ticket, true))
    })
    setBoardTransport(relayTransport(hubRpc, identity, {
      rpc: c.performRpc, waitStill: (k, ms) => q.waitStill(k, ms),
    }))
    watchRecapPane()
    setLaneStatus(false)
    attempt = 0
  }

  void startLane()
  const safety = setInterval(d.onTick, SAFETY_MS)
  stopActive = () => {
    epoch++                         // every in-flight callback of this boot is now stale
    if (retryTimer) { clearTimeout(retryTimer); retryTimer = undefined }
    clearInterval(safety)
    const c = conn
    conn = null
    closeConn(c)
  }
  return true
}
