/**
 * Settings → Admins.
 *
 * The board's owner and admins, their PINs, the copy to another board, and the one-time owner line
 * (also on the Players screen). Hidden on the hosted page: admin routes are the
 * board's own screens only. The admin session (one PIN per Settings visit) is lib/admin_session.
*/
import { $, esc } from '../lib/dom'
import { boardJson, type BoardResult } from '../lib/api'
import { isHostedSession } from '../lib/online/hosted_player'
import { boardFetch } from '../lib/transport'
import {
  type AdminRow, type AdminState, askPin, adminHeaders, adminState, boardLockOn, currentToken, leavePlayOpen,
  lock as lockSession,
  pinKeepMs, sessionAdmin, setAdminState, setLockCall, touch,
} from '../lib/admin_session'
import { addable, codeInWords, openLine, ownerLine, parseCopyUrl, pinWord, protectionLine, rowActions, ROW_WORDS } from '../lib/admin_view'
import { liveScanAvailable, scanFailedText, scanLive } from '../lib/live_scan'
import { askNewPin } from './pin'
import { getView, setView } from '../app/views'
import { st } from '../lib/state'
import { askTabletPin, clearTabletLock, isTabletLockArmed } from '../lib/guest_lock'

const A = '/api/admin/v1'
let onChange: () => void = () => {}
let previewId = ''

function msg(text: string): void { const m = $('admins-msg'); if (m) m.textContent = text }

function post<T = any>(path: string, body: unknown = {}): Promise<BoardResult<T>> {
  return boardJson<T>(A + path, { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                  body: JSON.stringify(body) })
}

/** Whether a PIN is set, after a fetch when the state is not loaded yet.
 *  null on the hosted page and when the board did not answer: the Player ID
 *  screen must not claim the board is open.*/
export async function boardPinForNudge(): Promise<boolean | null> {
  if (isHostedSession()) return null
  let s = adminState()
  if (!s) s = await refreshAdmins()
  if (!s || typeof s.protected !== 'boolean') return null
  return s.protected
}

/** Fetch the admin state (LAN only) and repaint whatever shows it.*/
export async function refreshAdmins(): Promise<AdminState | null> {
  if (isHostedSession()) return null
  const r = await boardJson<AdminState>(A + '/state', { headers: adminHeaders() })
  if (!r.ok || !r.body) return adminState()
  setAdminState(r.body)
  // the board's lock keeps every screen on Play, as the tablet lock does at boot: a screen
  // that reloads, or one that was elsewhere when the lock went on, lands on Play (not mid-game)
  const locked = boardLockOn() && !leavePlayOpen()
  if (locked && !wasLocked && getView() !== 'play' && !st.MODE) setView('play')
  wasLocked = locked
  paint()
  onChange()
  return r.body
}
let wasLocked = false

function pinAdmins(s: AdminState, except?: string): AdminRow[] {
  return s.admins.filter(a => a.has_pin && a.npub !== except).map(a => ({ npub: a.npub, name: a.name }))
}

/** This screen's admin session: the one there is, or a PIN now. `fresh`: a PIN now in any case. */
async function session(action: string, opts: { except?: string, fresh?: boolean } = {}): Promise<string | null> {
  const s = adminState()
  if (s && s.damaged) {
    msg(s.damaged_detail || 'The admins file is damaged. On the Pi run: sudo ocd-core admin-reset --clear')
    return null
  }
  if (!s || !s.protected) return null
  const have = currentToken()
  if (have && !opts.fresh) return have
  const tok = await askPin(pinAdmins(s, opts.except), action, !!have)
  if (!tok) return null
  await refreshAdmins()
  return tok
}

/** The owner's first PIN (open on the board's own screen), then the old tablet lock moves over.*/
async function setFirstPin(): Promise<void> {
  const s = adminState()
  if (!s || !s.owner) return
  const row = s.admins.find(a => a.owner)
  const pin = await askNewPin(row ? row.name : 'Owner')
  if (!pin) return
  const r = await post('/pin', { npub: s.owner.npub, pin })
  if (!r.ok) { msg(String(r.detail || 'Could not set the PIN.')); return }
  msg('PIN set. Adding a Player ID and the board settings now ask for an admin\'s PIN.')
  await refreshAdmins()
  if (isTabletLockArmed()) await migrateTabletLock(s.owner.npub, pin)
}

/** A tablet whose old lock is armed: the old 4-digit PIN is asked once (it never goes
 *  to the board), then Lock on Play goes on with the new PIN, and only after the board says so the
 *  tablet's own lock is cleared.*/
async function migrateTabletLock(npub: string, pin: string): Promise<void> {
  const old = await askTabletPin()
  if (!old) { msg('The old lock stays on this tablet only.'); return }
  let tok = ''
  try {
    const u = await boardFetch(A + '/unlock', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                 body: JSON.stringify({ npub, pin }) })
    tok = String(((await u.json()) || {}).token || '')
  } catch { tok = '' }
  if (!tok) { msg('The old lock stays on this tablet only.'); return }
  const r = await boardJson(A + '/lock_on_play', { method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-OCD-Admin': tok }, body: JSON.stringify({ on: true }) })
  void boardFetch(A + '/lock', { method: 'POST', headers: { 'X-OCD-Admin': tok } }).catch(() => {})
  if (!r.ok) { msg('The old lock stays on this tablet only.'); return }
  clearTabletLock()
  msg("Lock on Play is on for every screen of this board. It unlocks with an admin's PIN.")
  await refreshAdmins()
}

async function setPinFor(row: AdminState['admins'][number]): Promise<void> {
  const s = adminState()
  if (!s) return
  if (!s.protected) { if (row.owner) await setFirstPin(); return }
  if (!(await session('admin_pin'))) return
  const pin = await askNewPin(row.name)
  if (!pin) return
  const r = await post('/pin', { npub: row.npub, pin })
  msg(r.ok ? row.name + "'s PIN is set." : String(r.detail || 'Could not set the PIN.'))
  await refreshAdmins()
}

async function resetPinFor(row: AdminState['admins'][number]): Promise<void> {
  if (!(await session('admin_pin_reset', { except: row.npub, fresh: true }))) return
  const pin = await askNewPin(row.name)
  if (!pin) return
  const r = await post('/pin/reset', { npub: row.npub, pin })
  msg(r.ok ? row.name + "'s PIN is new." : String(r.detail || 'Could not reset the PIN.'))
  await refreshAdmins()
}

async function changeMyPin(): Promise<void> {
  const s = adminState()
  if (!s || !s.protected) return
  // the old PIN is typed first: whoever types it changes their own
  if (!(await session('admin_pin', { fresh: true }))) return
  const me = adminState() && adminState()!.you
  if (!me) return
  const pin = await askNewPin(me.name)
  if (!pin) return
  const r = await post('/pin', { npub: me.npub, pin })
  msg(r.ok ? 'Your PIN is changed.' : String(r.detail || 'Could not change the PIN.'))
  await refreshAdmins()
}

async function rowAct(row: AdminState['admins'][number], act: string): Promise<void> {
  if (act === 'set_pin') return setPinFor(row)
  if (act === 'reset_pin') return resetPinFor(row)
  if (act === 'make_owner') {
    if (!confirm('Make ' + row.name + ' the owner of this board?')) return
    const r = await post('/owner', { npub: row.npub })
    msg(r.ok ? row.name + ' owns this board now.' : String(r.detail || 'Could not change the owner.'))
  } else if (act === 'remove') {
    if (!confirm('Remove ' + row.name + ' as an admin?')) return
    const r = await post('/admins/remove', { npub: row.npub })
    msg(r.ok ? row.name + ' is not an admin any more.' : String(r.detail || 'Could not remove the admin.'))
  }
  await refreshAdmins()
}

function pick(rows: AdminRow[], say: string, then: (p: AdminRow) => void): void {
  const box = $('admins-pick')
  if (!box) return
  box.innerHTML = ''
  box.classList.remove('hidden')
  const head = document.createElement('div')
  head.className = 'w-full text-sm text-ink-muted'
  head.textContent = rows.length ? say : 'Nobody else has a Player ID on this board yet.'
  box.appendChild(head)
  for (const p of rows) {
    const b = document.createElement('button')
    b.type = 'button'
    b.className = 'admins-btn'
    b.dataset.npub = p.npub
    b.textContent = p.name
    b.onclick = () => { box.classList.add('hidden'); then(p) }
    box.appendChild(b)
  }
}

async function addAdmin(): Promise<void> {
  const s = adminState()
  if (!s) return
  pick(addable(s), 'Who becomes an admin? They type their own PIN next.', async (p) => {
    const r = await post('/admins/add', { npub: p.npub })
    if (!r.ok) { msg(String(r.detail || 'Could not add the admin.')); return }
    await refreshAdmins()
    const now = adminState()
    if (!now || !now.protected) { msg(p.name + ' is an admin. The owner sets the first PIN.'); return }
    const pin = await askNewPin(p.name)
    if (!pin) { msg(p.name + ' is an admin, with no PIN yet.'); return }
    const set = await post('/pin', { npub: p.npub, pin })
    msg(set.ok ? p.name + ' is an admin, with a PIN.' : String(set.detail || 'Could not set the PIN.'))
    await refreshAdmins()
  })
}

async function claim(p: AdminRow): Promise<void> {
  const r = await post('/claim', { npub: p.npub })
  msg(r.ok ? p.name + ' owns this board.' : String(r.detail || 'Could not set the owner.'))
  await refreshAdmins()
}

async function protectionOff(): Promise<void> {
  if (!confirm('Turn off PIN protection? Every PIN is cleared; the owner and the admins stay.')) return
  const r = await post('/protection/off')
  msg(r.ok ? 'PIN protection is off. The board is open again.' : String(r.detail || 'Could not turn it off.'))
  await refreshAdmins()
}

async function copyTo(): Promise<void> {
  const r = await post<{ code: string, address: string, qr_png: string | null, expires_s: number }>('/copy')
  const out = $('admins-copy-out')
  if (!r.ok || !r.body) { msg(String(r.detail || 'Could not make a code.')); return }
  const b = r.body
  const img = $('admins-copy-qr') as HTMLImageElement | null
  if (img) { if (b.qr_png) { img.src = b.qr_png; img.classList.remove('hidden') } else img.classList.add('hidden') }
  $('admins-copy-words').textContent = 'On the other board: Settings → Admins → Copy from another board. '
    + 'Address ' + b.address + ' · Code ' + codeInWords(b.code) + ' · for 10 minutes, once.'
  if (out) out.classList.remove('hidden')
}

function copyFromOpen(): void {
  $('admins-copy-in').classList.remove('hidden')
  $('admins-copy-preview').classList.add('hidden')
  $('admins-copy-scan').classList.toggle('hidden', !liveScanAvailable())
}

async function copyFetch(): Promise<void> {
  const address = (($('admins-copy-addr') as HTMLInputElement).value || '').trim()
  const code = (($('admins-copy-code') as HTMLInputElement).value || '').trim()
  const r = await post<{ preview_id: string, words: string }>('/copy/from', { address, code })
  if (!r.ok || !r.body) { msg(String(r.detail || 'Could not reach the other board.')); return }
  previewId = r.body.preview_id
  $('admins-copy-what').textContent = r.body.words
  $('admins-copy-preview').classList.remove('hidden')
  msg('')
}

async function copyScan(): Promise<void> {
  const got = await scanLive()
  if (!got.ok) { msg(scanFailedText(got)); return }
  const p = parseCopyUrl(got.text)
  if (!p) { msg('That is not a copy code from a board.'); return }
  ;($('admins-copy-addr') as HTMLInputElement).value = p.address
  ;($('admins-copy-code') as HTMLInputElement).value = p.code
  await copyFetch()
}

async function copyApply(): Promise<void> {
  const r = await post('/copy/apply', { preview_id: previewId })
  if (!r.ok) { msg(String(r.detail || 'Could not copy.')); return }
  $('admins-copy-in').classList.add('hidden')
  $('admins-copy-preview').classList.add('hidden')
  msg('Copied. This board has the same admins and settings now.')
  await refreshAdmins()
}

async function answerLine(id: string, act: 'set' | 'later'): Promise<void> {
  if (act === 'set') { await setFirstPin(); return }
  await post('/dismiss', { what: id })
  await refreshAdmins()
}

/** The one-time lines ("Admins were reset on the Pi."), in the card and on Players.*/
function paintLines(s: AdminState): void {
  for (const boxId of ['admins-lines', 'user-admin-line']) {
    const box = $(boxId)
    if (!box) continue
    box.innerHTML = ''
    const lines = boxId === 'user-admin-line' ? s.lines.filter(l => l.id === 'pin') : s.lines
    box.classList.toggle('hidden', !lines.length)
    for (const l of lines) {
      const row = document.createElement('div')
      row.className = 'admins-line'
      row.dataset.line = l.id
      row.innerHTML = '<p class="text-sm text-ink">' + esc(l.text) + '</p>'
      const btns = document.createElement('div')
      btns.className = 'flex gap-2 flex-wrap'
      const mk = (label: string, cls: string, fn: () => void) => {
        const b = document.createElement('button')
        b.type = 'button'; b.className = cls; b.textContent = label; b.onclick = fn
        btns.appendChild(b)
      }
      if (l.id === 'pin') {
        mk('Set PIN', 'admins-btn admins-go', () => { void answerLine('pin', 'set') })
        mk('Not now', 'admins-btn', () => { void answerLine('pin', 'later') })
      } else {
        mk('OK', 'admins-btn', () => { void answerLine(l.id, 'later') })
      }
      row.appendChild(btns)
      box.appendChild(row)
    }
  }
}

export function paint(): void {
  const s = adminState()
  const section = $('admins-section')
  if (!section) return
  if (isHostedSession() || !s) { section.classList.add('hidden'); return }
  section.classList.remove('hidden')
  paintLines(s)
  $('admins-owner').textContent = ownerLine(s)
  $('admins-state').textContent = protectionLine(s)
  const claimBox = $('admins-claim')
  claimBox.innerHTML = ''
  claimBox.classList.toggle('hidden', !!s.owner)
  if (!s.owner) {
    for (const p of s.players) {
      const b = document.createElement('button')
      b.type = 'button'; b.className = 'admins-btn'; b.dataset.npub = p.npub; b.textContent = p.name
      b.onclick = () => { void claim(p) }
      claimBox.appendChild(b)
    }
    if (!s.players.length) {
      claimBox.innerHTML = '<p class="text-xs text-ink-faint">The first Player ID added in Players owns this board.</p>'
    }
  }
  const ul = $('admins-list')
  ul.innerHTML = ''
  for (const a of s.admins) {
    const li = document.createElement('li')
    li.className = 'admins-row'
    li.dataset.npub = a.npub
    li.innerHTML = '<span class="flex-1 min-w-0"><b>' + esc(a.name) + '</b>' + (a.owner ? ' · owner' : '')
      + ' <span class="text-xs text-ink-faint">' + pinWord(a.has_pin) + '</span></span>'
    for (const act of rowActions(s, a)) {
      const b = document.createElement('button')
      b.type = 'button'; b.className = 'admins-btn admins-mini'; b.dataset.act = act
      b.textContent = ROW_WORDS[act]
      b.onclick = () => { void rowAct(a, act) }
      li.appendChild(b)
    }
    ul.appendChild(li)
  }
  const show = (id: string, on: boolean) => { const el = $(id); if (el) el.classList.toggle('hidden', !on) }
  show('admins-add', !!s.owner)
  show('admins-mypin', s.protected)
  show('admins-off', s.protected)
  const open = s.protected && !!currentToken()
  show('admins-lock', open)
  show('admins-open', open)
  const who = sessionAdmin()
  const line = $('admins-open')
  if (line && open) line.textContent = openLine(who ? who.name : '', pinKeepMs())
  show('admins-copy-to', !!s.owner)          // a fresh board has nothing to copy, but takes a copy
}

export function init(opts: { onChange?: () => void } = {}): void {
  if (opts.onChange) onChange = opts.onChange
  const section = $('admins-section')
  if (isHostedSession()) { if (section) section.classList.add('hidden'); return }
  setLockCall((tok) => {
    void boardFetch(A + '/lock', { method: 'POST', headers: { 'X-OCD-Admin': tok } }).catch(() => {})
  })
  const on = (id: string, fn: () => void) => { const b = $(id); if (b) b.onclick = fn }
  on('admins-add', () => { void addAdmin() })
  on('admins-mypin', () => { void changeMyPin() })
  on('admins-off', () => { void protectionOff() })
  on('admins-lock', () => { lockSession(); msg('Locked. The next change asks for a PIN again.'); paint() })
  on('admins-copy-to', () => { void copyTo() })
  on('admins-copy-from', copyFromOpen)
  on('admins-copy-show', () => { void copyFetch() })
  on('admins-copy-scan', () => { void copyScan() })
  on('admins-copy-go', () => { void copyApply() })
  // a tap keeps this screen's PIN; in a running game it does not (Settings counts its own taps)
  document.addEventListener('pointerdown', () => { if (!st.MODE) touch() }, { capture: true })
  void refreshAdmins()
  // every screen of the board learns a change (Lock on Play, a PIN set elsewhere) without a reload
  setInterval(() => { if (!document.hidden) void refreshAdmins() }, 30_000)
}
