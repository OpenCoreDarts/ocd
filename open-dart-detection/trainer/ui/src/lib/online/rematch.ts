/**
 * "Same game again" on the hosted game-over screen.
 *
 * The hub record decides (rematch_service). This module paints that record and
 * posts the player's answer. The live room is only the doorbell: a ring re-reads the
 * record. The LAN build never installs the hooks, so the keys stay hidden.
 *
 * Dart-room adapter. The open-core summary pane only calls the hooks hosted_boot
 * installs; this file must not import the summary pane or relay_boot.
*/

export type RematchOffer = {
  id?: string
  status?: string
  from_npub?: string | null
  to_npub?: string | null
  from_name?: string | null
  to_name?: string | null
  expires_at?: string | null
  accepted_at?: string | null
  new_match_id?: string | null
  reason?: string | null
}

export type RematchBlock = {
  can_offer?: boolean
  computer?: boolean
  players?: string[]
  settings?: string
  waiting?: string | null
  offer?: RematchOffer | null
}

export type RematchPaint = {
  show: boolean
  line: string
  go: boolean
  accept: boolean
  no: boolean
  cancel: boolean
  counting: boolean
  incoming: boolean
  navigate: string | null
}

const REASON_LINE: Record<string, string> = {
  board_not_ready: 'A board is not ready',
  room_busy: 'This room already has a match on',
  not_member: 'Someone left the room',
  someone_ready: 'Someone is waiting to play',
  seating: 'The same game did not start',
}

function norm(v: unknown): string {
  return String(v ?? '').trim().toLowerCase()
}

function none(navigate: string | null = null): RematchPaint {
  return {
    show: false, line: '', go: false, accept: false, no: false, cancel: false,
    counting: false, incoming: false, navigate,
  }
}

function opponentNpub(players: unknown, me: string): string {
  const mine = norm(me)
  if (!Array.isArray(players)) return ''
  for (const p of players) {
    const n = norm(p)
    if (n && n !== mine) return n
  }
  return ''
}

/** The other player's hosted page is in the room, or this match is against the Computer.*/
export function opponentPresent(block: RematchBlock, me: string, members: readonly string[]): boolean {
  if (block.computer) return true
  const opp = opponentNpub(block.players, me)
  if (!opp) return false
  return members.some(m => norm(m) === opp)
}

/** Whole seconds left on an offer. 0 once expires_at has passed; the hub expires the row.*/
export function secondsLeft(expiresAt: unknown, now: number): number {
  const t = typeof expiresAt === 'string' ? Date.parse(expiresAt) : Number.NaN
  if (!Number.isFinite(t)) return 0
  return Math.max(0, Math.ceil((t - now) / 1000))
}

function terminalLine(reason: unknown): string {
  const key = typeof reason === 'string' ? reason : ''
  return REASON_LINE[key] || 'The same game did not start'
}

function playerHere(block: RematchBlock | null | undefined, me: string): boolean {
  const mine = norm(me)
  if (!mine || !Array.isArray(block?.players)) return false
  return block.players.some(p => norm(p) === mine)
}

/**
 * What the summary keys should show. Pure: the DOM apply and the countdown
 * interval both call this. `navigate` is set even when this page has not learned
 * who it is yet — both players leave for the new match.
*/
export function paintRematch(
  block: RematchBlock | null | undefined,
  ctx: { me: string; members: readonly string[]; now: number },
): RematchPaint {
  const nav = block?.offer?.new_match_id
  if (typeof nav === 'string' && nav.trim()) return none(nav.trim())
  const me = norm(ctx.me)
  if (!block || !me) return none()

  const waiting = typeof block.waiting === 'string' ? block.waiting.trim() : ''
  if (waiting) return { ...none(), show: true, line: waiting }

  const offer = block.offer
  const from = norm(offer?.from_npub)
  const to = norm(offer?.to_npub)
  if (offer?.status === 'open' && from === me) {
    const name = (offer.to_name || '').trim() || 'them'
    const secs = secondsLeft(offer.expires_at, ctx.now)
    return {
      ...none(), show: true, cancel: true, counting: true,
      line: `Waiting for ${name}… · ${secs}s`,
    }
  }
  if (offer?.status === 'open' && to === me) {
    const name = (offer.from_name || '').trim() || 'Someone'
    return {
      ...none(), show: true, accept: true, no: true, incoming: true,
      line: `${name} wants the same game again`,
    }
  }
  if (offer?.status === 'accepted') {
    return { ...none(), show: true, line: 'Waiting for the boards…' }
  }
  if (offer && (offer.status === 'unready' || offer.status === 'withdrawn')) {
    const go = block.can_offer === true && opponentPresent(block, me, ctx.members)
    return { ...none(), show: true, line: terminalLine(offer.reason), go }
  }
  if (block.can_offer === true && opponentPresent(block, me, ctx.members)) {
    return { ...none(), show: true, go: true, line: (block.settings || '').trim() }
  }
  return none()
}

/** What Back to room should tell the hub before this page leaves.*/
export function leaveAction(
  block: RematchBlock | null | undefined,
  me: string,
): 'cancel' | 'decline' | null {
  const offer = block?.offer
  if (!offer || offer.new_match_id) return null
  const mine = norm(me)
  if (!mine) return null
  const from = norm(offer.from_npub)
  const to = norm(offer.to_npub)
  if (offer.status === 'open' && from === mine) return 'cancel'
  if (offer.status === 'open' && to === mine) return 'decline'
  if (offer.status === 'accepted' && (from === mine || to === mine || playerHere(block, mine))) {
    return 'cancel'
  }
  return null
}

let meNpub = ''
let members: string[] = []
let block: RematchBlock | null = null
let matchId = ''
/** Opens the summary; false when there is nothing to show yet (this page has not drawn game over).*/
let opener: (() => boolean | void) | null = null
let openedFor = ''              // the offer that already opened the summary
let wired = false
let clock: ReturnType<typeof setInterval> | undefined
let leftFor: string | null = null

export function setViewerNpub(npub: string): void {
  meNpub = norm(npub)
  repaint()
}

export function setLaneMembers(npubs: readonly string[]): void {
  members = []
  const seen = new Set<string>()
  for (const raw of npubs || []) {
    const n = norm(raw)
    if (!n || seen.has(n)) continue
    seen.add(n)
    members.push(n)
  }
  repaint()
}

/** hosted_boot passes the summary opener so an incoming offer can show Accept.*/
export function setSummaryOpener(fn: (() => boolean | void) | null): void {
  opener = fn
}

function isBlock(v: unknown): v is RematchBlock {
  if (!v || typeof v !== 'object') return false
  const o = v as Record<string, unknown>
  return 'can_offer' in o || 'offer' in o || 'waiting' in o || 'computer' in o
}

/** A hub /state body, or the rematch block a POST returns on its own.*/
export function noteHubState(body: unknown): void {
  if (!body || typeof body !== 'object') return
  const b = body as Record<string, unknown>
  if (typeof b.match_id === 'string' && b.match_id.trim()) matchId = b.match_id.trim()
  if ('rematch' in b) block = isBlock(b.rematch) ? b.rematch : null
  else if (typeof b.status === 'string') block = null
  else if (isBlock(b)) block = b
  repaint()
}

function page(): { pathname: string; href: string } | null {
  const loc = (globalThis as { location?: { pathname?: string; href: string } }).location
  if (!loc || typeof loc.pathname !== 'string') return null
  return loc as { pathname: string; href: string }
}

function doc(): { getElementById(id: string): { classList: DOMTokenList; textContent: string | null; addEventListener?: (...args: unknown[]) => unknown } | null } | null {
  const d = (globalThis as { document?: { getElementById(id: string): unknown } }).document
  if (!d || typeof d.getElementById !== 'function') return null
  return d as ReturnType<typeof doc>
}

function currentMatchId(): string {
  if (matchId) return matchId
  const loc = page()
  if (!loc) return ''
  return loc.pathname.split('/').filter(Boolean).pop() || ''
}

async function refreshFromHub(): Promise<void> {
  const id = currentMatchId()
  if (!id || typeof fetch !== 'function') return
  try {
    const r = await fetch('/api/matches/' + encodeURIComponent(id) + '/state', { // not-a-board-path: dart-room hub match state, same-origin, not the board
      credentials: 'same-origin', headers: { Accept: 'application/json' },
    })
    if (!r.ok) return
    noteHubState(await r.json())
  } catch { /* the 5 s hub watch reads the record again*/ }
}

/** The live room's match.rematch topic. The packet is not the record.*/
export function noteRematchRing(): void {
  void refreshFromHub()
}

function goBoard(id: string): void {
  const loc = page()
  if (!loc || leftFor === id) return
  const path = '/board/' + encodeURIComponent(id)
  if (loc.pathname.replace(/\/+$/, '') === path) return
  leftFor = id
  loc.href = path
}

function repaint(): void {
  const paint = paintRematch(block, { me: meNpub, members, now: Date.now() })
  apply(paint)
  syncClock(paint.counting)
  // An incoming offer opens the summary ONCE. The countdown repaints every second and the
  // hub watch every 5 s: reopening on each made a closed summary pop back up.
  const incomingId = paint.incoming ? String(block?.offer?.id || '') : ''
  // The offer counts as opened only once the pane is really open: an offer that arrives before
  // this page drew game over has nothing to show yet, and the next repaint (the 5 s hub watch at
  // the latest) tries again (Accept stayed inside a closed pane).
  if (incomingId && opener && openedFor !== incomingId) {
    const pane = doc()?.getElementById('summary-pane')
    if (pane && pane.classList.contains('hidden')) {
      if (opener() !== false && !pane.classList.contains('hidden')) openedFor = incomingId
    } else if (pane) {
      openedFor = incomingId
    }
  }
  if (paint.navigate) goBoard(paint.navigate)
}

function syncClock(on: boolean): void {
  if (on) {
    if (clock) return
    clock = setInterval(() => repaint(), 1000)
    ;(clock as { unref?: () => void }).unref?.()
    return
  }
  if (clock) { clearInterval(clock); clock = undefined }
}

function setBox(on: boolean): void {
  const box = doc()?.getElementById('summary-rematch')
  if (!box) return
  box.classList.toggle('hidden', !on)
  box.classList.toggle('flex', on)
}

function setBtn(id: string, on: boolean): void {
  const el = doc()?.getElementById(id)
  if (!el) return
  el.classList.toggle('hidden', !on)
}

function apply(paint: RematchPaint): void {
  const d = doc()
  if (!d) return
  setBox(paint.show)
  const line = d.getElementById('summary-rematch-line')
  if (line) line.textContent = paint.line
  setBtn('summary-rematch-go', paint.go)
  setBtn('summary-rematch-accept', paint.accept)
  setBtn('summary-rematch-no', paint.no)
  setBtn('summary-rematch-cancel', paint.cancel)
}

async function postJson(url: string, body: string): Promise<void> {
  try {
    const r = await fetch(url, { // not-a-board-path: dart-room hub rematch offer, same-origin, not the board
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body,
    })
    let parsed: unknown = null
    try { parsed = await r.json() } catch { parsed = null }
    if (r.ok) noteHubState(parsed)
    else await refreshFromHub()
  } catch { /* the 5 s hub watch reads the record again*/ }
}

async function postOffer(): Promise<void> {
  const id = currentMatchId()
  if (!id) return
  await postJson('/api/matches/' + encodeURIComponent(id) + '/rematch', '{}')
}

async function postAnswer(action: 'accept' | 'decline' | 'cancel'): Promise<void> {
  const id = currentMatchId()
  const offerId = block?.offer?.id
  if (!id || !offerId) return
  await postJson(
    '/api/matches/' + encodeURIComponent(id) + '/rematch/' + encodeURIComponent(offerId),
    JSON.stringify({ action }),
  )
}

/** The summary pane just opened. Paint with the record we already hold.*/
export function onRematchSummary(): void {
  repaint()
}

/** Back to room: withdraw our offer, then the summary pane navigates.*/
export async function leaveRematch(): Promise<void> {
  const action = leaveAction(block, meNpub)
  if (action === 'cancel') await postAnswer('cancel')
  else if (action === 'decline') await postAnswer('decline')
}

export function installRematch(): void {
  if (wired) return
  const d = doc()
  const go = d?.getElementById('summary-rematch-go')
  if (!d || !go || typeof go.addEventListener !== 'function') return
  wired = true
  go.addEventListener('click', () => { void postOffer() })
  d.getElementById('summary-rematch-accept')?.addEventListener?.('click', () => { void postAnswer('accept') })
  d.getElementById('summary-rematch-no')?.addEventListener?.('click', () => { void postAnswer('decline') })
  d.getElementById('summary-rematch-cancel')?.addEventListener?.('click', () => { void postAnswer('cancel') })
}
