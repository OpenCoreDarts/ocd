/**
 * PIN pad screen (#pin-pane).
 *
 * Two kinds of PIN share it:
 * - the old tablet-only lock: 4 digits, checked in the browser, unchanged while the
 *   board has no admin PIN;
 * - an admin's PIN, checked by the board: 4 to 6 digits with an explicit
 *   OK, the admins to pick from, the action in words, and the wait after five wrong
 *   tries said plainly. It hands back the board's token (or, for the screen lock's
 *   Play unlock, just "ok").
 * Hosted never shows this pane — init is a no-op there.
*/
import { $, esc } from '../lib/dom.ts'
import { hideScreen, showScreen } from '../app/panes.ts'
import {
  isValidPin,
  setUnlockPresenter,
  verifyPin,
} from '../lib/guest_lock.ts'
import { isHostedSession } from '../lib/online/hosted_player.ts'
import { type AdminRow, type PadAsk, actionWords, setPadPresenter, useToken } from '../lib/admin_session.ts'
import { boardFetch } from '../lib/transport.ts'

type Mode =
  | { kind: 'verify'; reason: string; onOk: (pin: string) => void; onCancel: () => void }
  | { kind: 'set'; onOk: (pin: string) => void; onCancel: () => void }
  | { kind: 'confirm'; first: string; onOk: (pin: string) => void; onCancel: () => void }
  // an admin's PIN, checked by the board
  | { kind: 'board'; ask: PadAsk; pick: AdminRow | null; onOk: (tok: string) => void; onCancel: () => void }
  // a new admin PIN, typed twice (4 to 6 digits)
  | { kind: 'bset'; who: string; first: string | null; onOk: (pin: string) => void; onCancel: () => void }

const BOARD_MAX = 6
function boardMode(): boolean { return !!mode && (mode.kind === 'board' || mode.kind === 'bset') }

let mode: Mode | null = null
let digits = ''

const TITLES: Record<string, string> = {
  'leave-play': 'Enter PIN to leave Play',
  settings: 'Enter PIN for Settings',
  calib: 'Enter PIN for Calibration',
  'remove-key': 'Enter PIN to remove a key',
  disarm: 'Enter PIN to turn off Guest lock',
  'change-pin': 'Enter current PIN',
  'set-pin': 'Choose a 4-digit PIN',
  migrate: 'Enter the old lock PIN',
}

function titleFor(reason: string): string {
  return TITLES[reason] || 'Enter PIN'
}

function paint(): void {
  const dots = $('pin-dots')
  const width = boardMode() ? Math.max(4, digits.length) : 4
  if (dots) dots.textContent = '•'.repeat(digits.length).padEnd(width, '·').split('').join(' ')
  const ok = $('pin-ok') as HTMLButtonElement | null
  if (ok) {
    ok.classList.toggle('hidden', !boardMode())
    ok.disabled = digits.length < 4 || (!!mode && mode.kind === 'board' && !mode.pick)
  }
  const msg = $('pin-msg')
  if (!msg || !mode) return
  if (boardMode()) return
  if (mode.kind === 'set') msg.textContent = 'Choose a 4-digit PIN'
  else if (mode.kind === 'confirm') msg.textContent = 'Enter the same PIN again'
  else msg.textContent = ''
}

function closePad(): void {
  digits = ''
  for (const id of ['pin-who', 'pin-action']) { const el = $(id); if (el) el.classList.add('hidden') }
  const ok = $('pin-ok'); if (ok) ok.classList.add('hidden')
  hideScreen('pin-pane')
}

function say(text: string): void {
  const msg = $('pin-msg')
  if (msg) msg.textContent = text
}

/** The admins to pick from; one admin is picked already.*/
function paintWho(): void {
  const box = $('pin-who')
  if (!box || !mode || mode.kind !== 'board') return
  const m = mode
  box.innerHTML = ''
  box.classList.toggle('hidden', false)
  for (const a of m.ask.admins) {
    const b = document.createElement('button')
    b.type = 'button'
    b.className = 'pin-who-btn' + (m.pick && m.pick.npub === a.npub ? ' on' : '')
    b.dataset.npub = a.npub
    b.innerHTML = esc(a.name)
    b.onclick = () => { m.pick = a; digits = ''; say('Enter ' + a.name + "'s PIN"); paintWho(); paint() }
    box.appendChild(b)
  }
}

async function submitBoard(): Promise<void> {
  if (!mode || mode.kind !== 'board' || !mode.pick || digits.length < 4) return
  const m = mode
  const pin = digits
  digits = ''
  paint()
  const purpose = m.ask.purpose || 'admin'
  let r: Response | null = null
  let body: any = null
  try {
    // straight to the board: the unlock is never itself sent round the admin retry
    r = await boardFetch('/api/admin/v1/unlock', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ npub: m.pick!.npub, pin, for: purpose, action: m.ask.action }),
    })
    try { body = await r.json() } catch { body = null }
  } catch { r = null }
  if (mode !== m) return
  if (r && r.ok) {
    mode = null
    closePad()
    if (purpose === 'leave_play') { m.onOk('ok'); return }
    const tok = String((body && body.token) || '')
    if (tok) useToken(tok, body.admin || m.pick)
    m.onOk(tok)
    return
  }
  if (r && r.status === 429) { say(String((body && body.detail) || 'Wrong PIN. Try again in 1 minute.')); return }
  if (r && r.status === 403) { say('Wrong PIN. Try again.'); return }
  say(String((body && body.detail) || 'The board did not answer. Try again.'))
}

function submitBoardSet(): void {
  if (!mode || mode.kind !== 'bset' || digits.length < 4) return
  const m = mode
  const entered = digits
  digits = ''
  if (m.first === null) {
    m.first = entered
    const t = $('pin-title'); if (t) t.textContent = 'Enter the same PIN again'
    say('')
    paint()
    return
  }
  if (entered !== m.first) {
    m.first = null
    const t = $('pin-title'); if (t) t.textContent = m.who + ': choose a PIN'
    say('The PINs did not match. Start again.')
    paint()
    return
  }
  mode = null
  closePad()
  m.onOk(entered)
}

function openBoard(ask: PadAsk, onOk: (tok: string) => void, onCancel: () => void): void {
  mode = { kind: 'board', ask, pick: ask.admins.length === 1 ? ask.admins[0] : null, onOk, onCancel }
  digits = ''
  const t = $('pin-title'); if (t) t.textContent = 'Enter your PIN'
  const act = $('pin-action')
  if (act) { act.textContent = actionWords(ask.action); act.classList.remove('hidden') }
  say((ask.again ? 'This asks for a PIN every time. ' : '')
    + (mode.pick ? 'Enter ' + mode.pick.name + "'s PIN" : 'An admin approves this: tap your name.'))
  paintWho()
  paint()
  showScreen('pin-pane')
}

/** An admin's PIN, checked by the board: the token ('ok' for a Play unlock), or null.*/
export function askBoardPin(ask: PadAsk): Promise<string | null> {
  if (isHostedSession()) return Promise.resolve(null)
  return new Promise((resolve) => openBoard(ask, (tok) => resolve(tok || null), () => resolve(null)))
}

/** A new admin PIN for `who`, typed twice: the PIN, or null when cancelled.*/
export function askNewPin(who: string): Promise<string | null> {
  if (isHostedSession()) return Promise.resolve(null)
  return new Promise((resolve) => {
    mode = { kind: 'bset', who, first: null, onOk: (p) => resolve(p), onCancel: () => resolve(null) }
    digits = ''
    const t = $('pin-title'); if (t) t.textContent = who + ': choose a PIN'
    const act = $('pin-action')
    if (act) { act.textContent = '4 to 6 digits'; act.classList.remove('hidden') }
    const who_ = $('pin-who'); if (who_) who_.classList.add('hidden')
    say('')
    paint()
    showScreen('pin-pane')
  })
}

function fail(note: string): void {
  digits = ''
  const msg = $('pin-msg')
  if (msg) msg.textContent = note
  paint()
}

function submit(): void {
  if (!mode || !isValidPin(digits)) return
  const entered = digits
  if (mode.kind === 'verify') {
    if (!verifyPin(entered)) {
      fail('Wrong PIN — try again')
      return
    }
    const { onOk } = mode
    mode = null
    closePad()
    onOk(entered)
    return
  }
  if (mode.kind === 'set') {
    const first = entered
    digits = ''
    mode = { kind: 'confirm', first, onOk: mode.onOk, onCancel: mode.onCancel }
    const t = $('pin-title')
    if (t) t.textContent = 'Confirm PIN'
    paint()
    return
  }
  if (mode.kind !== 'confirm') return       // the board's modes have their own OK
  if (entered !== mode.first) {
    fail('PINs did not match — start again')
    mode = { kind: 'set', onOk: mode.onOk, onCancel: mode.onCancel }
    const t = $('pin-title')
    if (t) t.textContent = titleFor('set-pin')
    return
  }
  const { onOk } = mode
  mode = null
  closePad()
  onOk(entered)
}

function pushDigit(d: string): void {
  if (!mode) return
  if (boardMode()) {
    if (digits.length >= BOARD_MAX) return
    digits += d
    paint()
    return
  }
  if (digits.length >= 4) return
  digits += d
  paint()
  if (digits.length === 4) submit()
}

function pressOk(): void {
  if (!mode) return
  if (mode.kind === 'board') void submitBoard()
  else if (mode.kind === 'bset') submitBoardSet()
}

function backspace(): void {
  if (!digits) return
  digits = digits.slice(0, -1)
  paint()
}

function openVerify(
  reason: string,
  onOk: (pin: string) => void,
  onCancel: () => void,
): void {
  mode = { kind: 'verify', reason, onOk, onCancel }
  digits = ''
  const t = $('pin-title')
  if (t) t.textContent = titleFor(reason)
  paint()
  showScreen('pin-pane')
}

/** Prompt for a new PIN (enter + confirm). Used when arming Guest lock.*/
export function requestSetPin(
  onOk: (pin: string) => void,
  onCancel?: () => void,
): void {
  if (isHostedSession()) {
    onCancel?.()
    return
  }
  mode = { kind: 'set', onOk, onCancel: onCancel || (() => {}) }
  digits = ''
  const t = $('pin-title')
  if (t) t.textContent = titleFor('set-pin')
  paint()
  showScreen('pin-pane')
}

export function init(): void {
  if (isHostedSession()) return

  setUnlockPresenter((reason, onOk, onCancel) => {
    openVerify(String(reason), (pin) => onOk(pin), onCancel)
  })
  setPadPresenter(askBoardPin)
  const ok = $('pin-ok')
  if (ok) ok.onclick = pressOk

  const close = $('pin-close')
  if (close) {
    close.onclick = () => {
      const cancel = mode?.onCancel
      mode = null
      closePad()
      cancel?.()
    }
  }

  const pad = $('pin-pad')
  if (pad) {
    pad.querySelectorAll('[data-pin]').forEach((btn) => {
      const el = btn as HTMLElement
      el.onclick = () => {
        const v = el.dataset.pin || ''
        if (v === 'del') backspace()
        else if (/^\d$/.test(v)) pushDigit(v)
      }
    })
  }
}
