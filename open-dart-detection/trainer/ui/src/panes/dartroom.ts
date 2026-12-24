/**
 * ocdarts.com section of the Settings pane — pairing + the "Allow ocdarts.com to start
 * matches on this board" switch (the ONE name the hub uses for it too; code says "takeover").
 *
 * Consent to let the website seat this board lives HERE, on the board, because the
 * person it affects is standing in front of it. It is off until they turn it on.
 *
 * The section shows whenever the dart-room add-on is loaded, paired or not:
 * pairing used to be two curl commands on the Pi. Now it is the code
 * from ocdarts.com → Account typed here, Confirm on the site, the token pasted
 * here. Hub refusals are mapped to sentences in lib/online/pair_errors.
 */
import { boardPost, req } from '../lib/api'
import { $ } from '../lib/dom'
import {
  bridgeLoaded, normalizePairToken, pairErrorText, pairPaneParts, pairStatusLine, type PairStatus,
} from '../lib/online/pair_errors'

// A board updated from an older version can still hold a note that names the service's former address.
const staleTakeoverNote = /Allow (?:ocdarts\.com|dart-room\.com)|switch/

interface ChannelStatus {
  enabled?: boolean
  running?: boolean
  connected?: boolean
  state?: string
  last_error?: string
}

let pair: PairStatus | null = null
let chan: ChannelStatus | null = null
let loaded = false
let note = ''          // last action's outcome, shown until the next action
let noteIsError = false
let tokenProblem = false   // the note is about the pasted token — the status line should say so

/** What the player needs to know in one line: can the site reach this board right now.*/
function connectionLine(): string {
  if (!chan || !chan.enabled) return 'not connected to ocdarts.com'
  if (chan.connected) {
    const s = chan.state || ''
    if (s === 'idle') return 'connected · ready for a remote match'
    if (s === 'local_game') return 'connected · busy with a local game'
    if (s.startsWith('online:')) return 'connected · in an online match'
    return 'connected'
  }
  return chan.last_error ? 'reconnecting — ' + chan.last_error : 'reconnecting…'
}

function show(id: string, on: boolean): void {
  const el = $(id)
  if (el) el.classList.toggle('hidden', !on)
}

function render(): void {
  const wrap = $('dartroom-section')
  if (!wrap) return
  // Nothing to pair, nothing to consent to, without the add-on: the plain trainer is
  // offline only and says so nowhere else — so say it here, once.
  const paired = !!(pair && (pair.paired || pair.status === 'active'))
  wrap.classList.remove('hidden')
  if (!(loaded || paired)) {
    // The setup page tells people the tablet says "offline only" — this is where.
    show('dartroom-pair', false); show('dartroom-token', false); show('dartroom-takeover', false)
    const status = $('dartroom-status')
    if (status) status.textContent = 'offline only — online play is not installed on this board'
    const n = $('dartroom-msg'); if (n) n.textContent = ''
    const line = $('dartroom-note'); if (line) line.textContent = ''
    return
  }

  const parts = pairPaneParts(pair)
  show('dartroom-pair', parts.code)
  show('dartroom-token', parts.token)
  // The switch is gone: a granted control link arms seating (control API).
  show('dartroom-takeover', false)

  const status = $('dartroom-status')
  // The person already pressed Confirm on the site; "press Confirm on ocdarts.com" was the
  // wrong thing to keep telling them while the token they pasted was the problem.
  const showTokenError = tokenProblem && noteIsError && !!note && parts.token
  if (status) status.textContent = showTokenError ? note : pairStatusLine(pair)
  if (status) status.classList.toggle('text-danger-text', showTokenError)
  if (status) status.classList.toggle('text-ink', !showTokenError)

  const cb = $('set-takeover') as HTMLInputElement | null
  if (cb) cb.checked = !!(pair && pair.allow_takeover)

  const who = $('dartroom-who')
  if (who) who.textContent = (pair && pair.label) ? pair.label : 'this board'

  const line = $('dartroom-note')
  // Switch off: say THAT, in the hub's words — "not connected" read as a network fault.
  if (line) line.textContent = !paired ? ''
    : (pair && !pair.allow_takeover) ? 'not open to online matches yet — turn on the switch below'
    : connectionLine()

  const n = $('dartroom-msg')
  if (n) {
    n.textContent = showTokenError ? '' : note
    n.classList.toggle('text-danger-text', noteIsError)
    n.classList.toggle('text-ok-text', !noteIsError && !!note)
  }
}

/** Fold in the /status payload the poll loop already fetches — no extra request.*/
export function applyStatus(s: {
  board_pair?: PairStatus, board_channel?: ChannelStatus,
  plugins?: Record<string, unknown>, integrations?: { dart_room?: unknown },
} | null | undefined): void {
  if (!s) return
  if (s.board_pair) pair = s.board_pair
  // A note that told the person to do something they have since done is stale.
  if (!noteIsError && note && pair && pair.allow_takeover && staleTakeoverNote.test(note)) setNote('', false)
  if (s.board_channel) chan = s.board_channel
  if (s.plugins || s.integrations) loaded = bridgeLoaded(s)
  render()
}

export async function loadDartroom(): Promise<void> {
  applyStatus(await req('/status'))
}

/**
 * Keep the connection line true WHILE the pane is open: it used to be
 * read once, on open, so "not connected" stayed on screen after the channel came up. One
 * /status every 3 s, only while Settings is visible — no per-frame cost, and the timer stops
 * itself the moment the pane closes.
*/
const LIVE_MS = 3000
let liveTimer: ReturnType<typeof setInterval> | null = null
export function startDartroomLive(): void {
  if (liveTimer !== null) return
  liveTimer = setInterval(() => {
    const pane = $('settings-pane')
    if (!pane || pane.classList.contains('hidden')) { stopDartroomLive(); return }
    void loadDartroom()
  }, LIVE_MS)
}
export function stopDartroomLive(): void {
  if (liveTimer !== null) { clearInterval(liveTimer); liveTimer = null }
}

function setNote(text: string, isError: boolean, aboutToken = false): void {
  note = text; noteIsError = isError; tokenProblem = aboutToken
}

async function onPair(): Promise<void> {
  const inp = $('dartroom-code') as HTMLInputElement | null
  const btn = $('dartroom-pair-btn') as HTMLButtonElement | null
  const code = (inp?.value || '').replace(/\s+/g, '').toUpperCase()
  if (!code) { setNote(pairErrorText('code required'), true); render(); return }
  if (btn) btn.disabled = true
  const out = await boardPost('/online/pair', { code })
  if (btn) btn.disabled = false
  if (out.ok && out.body) {
    pair = out.body as PairStatus
    if (inp) inp.value = ''
    setNote('Code accepted. Open ocdarts.com/account, press Confirm next to this board, '
            + 'then paste the pair token it shows into the field below.', false)
  } else {
    setNote(pairErrorText(out.body?.detail, out.status), true)
  }
  render()
}

async function onComplete(): Promise<void> {
  const inp = $('dartroom-token-in') as HTMLInputElement | null
  const btn = $('dartroom-token-btn') as HTMLButtonElement | null
  // Pasted from a phone/laptop it often carries newlines, spaces or quotes — cleaned, and a
  // token that still cannot be one is named before any round trip.
  const norm = normalizePairToken(inp?.value || '')
  if (norm.error) { setNote(norm.error, true, true); render(); return }
  const tok = norm.token
  if (btn) btn.disabled = true
  const out = await boardPost('/online/pair/complete', { pair_token: tok })
  if (btn) btn.disabled = false
  if (inp) inp.value = ''            // a token is a secret; never leave it on screen
  if (out.ok && out.body) {
    pair = out.body as PairStatus
    setNote('Paired — this board is linked to ocdarts.com (Settings → Outside control).', false)
  } else {
    setNote(pairErrorText(out.body?.detail, out.status), true, true)
  }
  render()
}

async function onToggle(): Promise<void> {
  const cb = $('set-takeover') as HTMLInputElement | null
  if (!cb) return
  const want = cb.checked
  cb.disabled = true
  const out = await req('/online/takeover', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ allow: want }),
  })
  cb.disabled = false
  if (out) {
    pair = { ...(pair || {}), ...(out as PairStatus) }
    // The pairing instructions are done with once the switch is on — a stale "turn on the
    // switch" under a switch that IS on read as "still not working".
    if (pair.allow_takeover && !noteIsError) setNote('', false)
    void loadDartroom()                 // the channel (re)connects on the switch — show it, now
  } else {
    cb.checked = !want          // the board refused; do not show a lie
  }
  render()
}

export function init(): void {
  const cb = $('set-takeover') as HTMLInputElement | null
  if (cb) cb.onchange = onToggle
  const pairBtn = $('dartroom-pair-btn')
  if (pairBtn) pairBtn.onclick = () => { void onPair() }
  const tokBtn = $('dartroom-token-btn')
  if (tokBtn) tokBtn.onclick = () => { void onComplete() }
}
