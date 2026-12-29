// The guest-pass pane. The board opens a slot and shows its
// check digits and a code; a visitor's phone signs a pass for it; nothing fills the slot until the
// host taps Add. Everything is offered at once — no modes. LAN only.

// The same pane adds someone who LIVES here: the phone signs a
// permanent pass, and instead of Add the board lists its residents — one of them taps their name.
import { givenAwayLine } from '../lib/board_id'
import { $ } from '../lib/dom'
import { boardJson } from '../lib/api'
import { photoToJpegBase64 } from '../lib/photo'
import { liveScanAvailable, scanFailedText, scanLive } from '../lib/live_scan'
import { replyRefusedText } from '../lib/reply_refusal'
import { RENEW_BUTTON, renewTitle, wrongPersonLine } from '../lib/renew'
import { type Resident, ADMIN_TAP_PIN, TAP_YOUR_NAME, paintResidents } from '../lib/residents'
import { ADMIN_HEADER, askPin, currentToken, sessionAdmin } from '../lib/admin_session'
import { hideScreen, showScreen } from '../app/panes'
import { v1SignerLine } from '../lib/pass_code'
import { rememberHouseholdSlot } from '../lib/household_slot'

export { forgetHouseholdSlot, householdSlot, rememberHouseholdSlot } from '../lib/household_slot'

type Opened = { nonce: string; host_key: string; digits: string; expires_s: number; qr_png: string | null; routes: { lan_url: string };
  /** v2 is `digits` when the board has a key; v1 is the muted line. Absent without a key.*/
  digits_v1?: string; digits_v2?: string;
  /** the row a Renew code is bound to, as the BOARD bound it; null for a plain code */
  renew?: string | null }
type Pending = { state: 'none' | 'waiting' | 'arrived'; name: string | null; npub_short: string | null; collides: boolean;
  local_name?: boolean;
  /** a Renew code: the row it renews*/
  for_name?: string | null;
  /** the last refusal to say in words while the code still waits (`wrong_person`)*/
  refused?: string | null;
  /** this ID's old name here was freed and given to someone else*/
  given_away?: string;
  seconds_left: number; household?: boolean; residents?: Resident[]; approve?: string }

export const GUEST_TITLE = '🎟 Waiting for a guest'
export const HOUSEHOLD_TITLE = '🏠 Add someone who lives here'
/** A resident's tap with neither "Same person" nor a new name.*/
export const SAME_OR_NEW = 'Choose "Same person" or type a new name.'

let NONCE = ''
let HOST_KEY = ''                    // only this screen may say yes
let HOUSEHOLD = false                // a household slot: a resident's tap, not Add
let POLL: ReturnType<typeof setInterval> | null = null
let ON_ADDED: ((display: string) => void) | null = null
let MERGE = false                    // the host chose "Same person" for a local / board-made name
let APPROVE = ''                     // '' | 'resident' | 'admin_pin' — who approves Same person
let RESIDENTS: Resident[] = []       // the taps offered for that approval
let RENEW = ''                       // Renew: the row this code renews, as the board bound it
let RENEW_ASKED = ''                 // the row Renew was tapped on (asked again on New code / Not them)

const msg = (text: string, err = false) => { const m = $('guest-msg'); m.textContent = text; m.classList.toggle('text-err-text', err) }

function stop() { if (POLL) { clearInterval(POLL); POLL = null } }

async function openCode() {
  msg('')
  $('guest-arrived').classList.add('hidden')
  $('guest-wait').classList.remove('hidden')
  $('guest-newcode').classList.add('hidden')
  const out = await boardJson<Opened>('/guest/open', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(RENEW_ASKED ? { for: RENEW_ASKED } : { household: HOUSEHOLD }) })
  if (out.status === 409 && (out.body as any)?.code === 'no_resident') {
    // nobody lives here yet: the first ID is added from Player ID, never through this screen
    $('guest-wait').classList.add('hidden')
    msg(String(out.detail || ''))
    return
  }
  if (!out.ok || !out.body) { msg('The board could not open a guest slot — ' + (out.detail || 'no answer'), true); return }
  const o = out.body
  // the screen says Renew only when the board bound the code to that row's Player ID
  RENEW = o.renew || ''
  $('guest-title').textContent = RENEW ? renewTitle(RENEW) : HOUSEHOLD ? HOUSEHOLD_TITLE : GUEST_TITLE
  $('guest-add').textContent = RENEW ? RENEW_BUTTON : 'Add'
  NONCE = o.nonce
  HOST_KEY = o.host_key
  $('guest-digits').textContent = o.digits
  const v1 = $('guest-digits-v1')
  if (o.digits_v1) {
    v1.textContent = v1SignerLine(o.digits_v1)
    v1.classList.remove('hidden')
  } else {
    v1.textContent = ''
    v1.classList.add('hidden')
  }
  const qr = $('guest-qr') as HTMLImageElement
  if (o.qr_png) { qr.src = o.qr_png; qr.classList.remove('hidden') } else qr.classList.add('hidden')
  $('guest-url').textContent = o.routes.lan_url
  stop()
  POLL = setInterval(tick, 1000)
  tick()
}

async function tick() {
  if ($('guest-pane').classList.contains('hidden')) { stop(); return }
  const out = await boardJson<Pending>('/guest/pending')
  const p = out.body
  if (!p) return
  if (p.state === 'none') {                       // the two minutes are over (or 3 refused answers)
    stop()
    $('guest-left').textContent = 'This code has expired.'
    $('guest-newcode').classList.remove('hidden')
    return
  }
  $('guest-left').textContent = p.seconds_left + ' s left'
  // another Player ID scanned a Renew code: said here, and the code still waits for the right one
  if (p.state === 'waiting' && p.refused === 'wrong_person') msg(wrongPersonLine(p.for_name || RENEW), true)
  if (p.state === 'arrived' && $('guest-arrived').classList.contains('hidden')) {
    stop()
    $('guest-wait').classList.add('hidden')
    $('guest-arrived').classList.remove('hidden')
    $('guest-who').textContent = (p.name || '?') + ' · ' + (p.npub_short || '') +
      (p.for_name ? ' — renew their pass?' : p.household ? ' — lives here?' : ' — add as guest?')
    const field = $('guest-display') as HTMLInputElement
    // a Renew renews the row under its own name: never a name question
    field.classList.toggle('hidden', !p.collides || !!p.for_name)
    field.value = p.collides ? '' : (p.name || '')
    field.placeholder = p.household ? 'Name on this board' : 'Name on this board tonight'
    // a household pass: the host's Add is not offered — a resident taps their name
    $('guest-add').classList.toggle('hidden', !!p.household)
    $('guest-residents').classList.toggle('hidden', !p.household)
    APPROVE = p.approve || ''
    RESIDENTS = p.residents || []
    if (p.household) {
      // a PIN-protected board lists its admins with a PIN: the tap picks who types their PIN
      ADMIN_PIN = p.approve === 'admin_pin'
      $('guest-residents-say').textContent = ADMIN_PIN ? ADMIN_TAP_PIN : TAP_YOUR_NAME
      paintResidents($('guest-resident-list'), p.residents || [], (r) => void approve(r))
    }
    if (p.collides && p.given_away) msg(givenAwayLine(p.given_away))      // said plainly
    else if (p.collides) msg(p.household ? 'That name already has an ID on this board — give them another name.'
      : 'That name is already used on this board — give them another name for tonight.')
    // someone who lives here, under a name that already plays here without an ID: ask
    MERGE = false
    $('guest-same').classList.toggle('hidden', !p.local_name)
    if (p.local_name) {
      $('guest-same-say').textContent = (p.name || '') + ' already plays on this board. The same person?'
      field.classList.remove('hidden')      // or a new name: either one, never a silent merge
      field.value = ''
      field.placeholder = 'Or a new name'
    }
  }
}

/** "Same person": the arrival keeps the name and its games.*/
function chooseSame() {
  MERGE = true
  const field = $('guest-display') as HTMLInputElement
  field.value = ''
  field.classList.add('hidden')
  $('guest-same').classList.add('hidden')
  if (HOUSEHOLD) {
    msg('Their games here stay with their name, now with their ID. Tap your name to approve.')
    return
  }
  // a guest taking a board-made name: same approval as putting their 12 words on this board
  if (APPROVE === 'admin_pin' || APPROVE === 'resident') {
    ADMIN_PIN = APPROVE === 'admin_pin'
    $('guest-add').classList.add('hidden')
    $('guest-residents').classList.remove('hidden')
    $('guest-residents-say').textContent = ADMIN_PIN ? ADMIN_TAP_PIN : TAP_YOUR_NAME
    paintResidents($('guest-resident-list'), RESIDENTS, (r) => void approve(r))
    msg('Their games here stay with their name, now with their ID. Tap your name to approve.')
    return
  }
  msg('Their games here stay with their name, now with their ID.')
}

/** A board name for the arrival, or null after saying what is missing.*/
function displayName(): string | null | undefined {
  const field = $('guest-display') as HTMLInputElement
  if (field.classList.contains('hidden')) return undefined
  if (!field.value.trim()) {
    // a name that already plays here: the choice is "Same person" or a new name
    const asking = !$('guest-same').classList.contains('hidden')
    msg(asking ? SAME_OR_NEW : 'Name on this board — please type one.', true)
    return null
  }
  return field.value.trim()
}

let ADMIN_PIN = false

async function approve(r: Resident) {
  const display = displayName()
  if (display === null) return
  const body: Record<string, string | boolean> = { nonce: NONCE, host_key: HOST_KEY }
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  const action = HOUSEHOLD ? 'household_approve' : 'guest_same_person'
  if (ADMIN_PIN) {
    // the tapped admin types their PIN, unless theirs is still open on this screen
    const me = sessionAdmin()
    const tok = me && me.npub === r.npub ? currentToken() : await askPin([r], action)
    if (!tok) return
    headers[ADMIN_HEADER] = tok
  } else body.approver = r.npub
  if (display) body.display_name = display
  if (MERGE && !display) body.merge = true
  const path = HOUSEHOLD ? '/guest/household/approve' : '/guest/confirm'
  const out = await boardJson<{ display: string; grant_id?: string }>(path, {
    method: 'POST', headers, body: JSON.stringify(body) })
  if (out.ok && out.body) {
    if (HOUSEHOLD && out.body.grant_id) rememberHouseholdSlot(out.body.grant_id, NONCE, HOST_KEY)
    closeGuestPane(false)
    ON_ADDED?.(out.body.display)
    return
  }
  const code = out.body && (out.body as any).code
  if (code === 'name_in_use' || code === 'bad_name') {
    $('guest-display').classList.remove('hidden')
    msg(code === 'name_in_use' ? 'That name already has an ID on this board — choose another.'
      : 'A name needs at least 3 letters.', true)
    return
  }
  if (code === 'local_name') {
    $('guest-same').classList.remove('hidden')
    $('guest-display').classList.remove('hidden')
    msg(SAME_OR_NEW, true)
    return
  }
  if (code === 'already_resident') { msg('This ID already lives here.', true); return }
  msg('Could not add them — ' + (out.detail || 'no answer'), true)
}

async function add() {
  const field = $('guest-display') as HTMLInputElement
  const body: Record<string, string | boolean> = { nonce: NONCE, host_key: HOST_KEY }
  if (!field.classList.contains('hidden')) {
    if (!field.value.trim()) {
      const asking = !$('guest-same').classList.contains('hidden')
      msg(asking ? SAME_OR_NEW : 'Name on this board tonight — please type one.', true)
      return
    }
    body.display_name = field.value.trim()
  }
  if (MERGE && !body.display_name) body.merge = true
  const out = await boardJson<{ display: string }>('/guest/confirm', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  if (out.ok && out.body) {
    closeGuestPane(false)
    ON_ADDED?.(out.body.display)
    return
  }
  const code = out.body && (out.body as any).code
  if (code === 'name_in_use' || code === 'bad_name') {
    field.classList.remove('hidden')
    msg(code === 'name_in_use' ? 'That name is already used on this board — choose another.'
      : 'A name needs at least 3 letters.', true)
    return
  }
  msg('Could not add the guest — ' + (out.detail || 'no answer'), true)
}

/** A refused reply code in words; a Renew code's other Player ID says whose code it is.*/
function refusedText(code: string | undefined, how: 'live' | 'photo', detail: string): string {
  return code === 'wrong_person' ? wrongPersonLine(RENEW) : replyRefusedText(code, how, detail)
}

async function scanReply(file: File) {
  // shrunk like the Player ID scan: the board caps what it takes (/guest/answer-scan)
  const b64 = await photoToJpegBase64(file).catch(() => '')
  const out = await boardJson('/guest/answer-scan', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ nonce: NONCE, image_b64: b64 }) })
  if (!out.ok) msg(refusedText((out.body as any)?.code, 'photo', String(out.detail || '')), true)
  else tick()
}

/** The reply code scanned LIVE by the tablet app: its text, not a photo.*/
async function scanReplyLive() {
  msg('')
  const got = await scanLive()
  if (!got.ok) { const why = scanFailedText(got); if (why) msg(why, true); return }
  const out = await boardJson('/guest/answer-text', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ nonce: NONCE, text: got.text }) })
  if (!out.ok) msg(refusedText((out.body as any)?.code, 'live', String(out.detail || '')), true)
  else tick()
}

export function closeGuestPane(cancel = true) {
  stop()
  if (cancel && NONCE) {
    void boardJson('/guest/cancel', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ nonce: NONCE, host_key: HOST_KEY }) })
  }
  NONCE = ''
  HOST_KEY = ''
  RENEW = RENEW_ASKED = ''
  hideScreen('guest-pane')
}

/** Open a guest slot; `onAdded` gets the name the guest plays under tonight. With `household`, a
 *  slot for someone who lives here. With `renew`, a Renew code for that row: bound to
 *  its Player ID, it renews the same row under the same name — never "a new guest". */
export function openGuestPane(onAdded: (display: string) => void, opts: { household?: boolean; renew?: string } = {}) {
  ON_ADDED = onAdded
  RENEW = RENEW_ASKED = (opts.renew || '').trim()
  HOUSEHOLD = !RENEW && !!opts.household
  $('guest-title').textContent = RENEW ? renewTitle(RENEW) : HOUSEHOLD ? HOUSEHOLD_TITLE : GUEST_TITLE
  $('guest-add').textContent = RENEW ? RENEW_BUTTON : 'Add'
  $('guest-add').classList.remove('hidden')
  $('guest-residents').classList.add('hidden')
  showScreen('guest-pane')
  void openCode()
}

export function init(): void {
  $('guest-close').onclick = () => closeGuestPane(true)
  $('guest-newcode').onclick = () => void openCode()
  $('guest-add').onclick = () => void add()
  $('guest-same-yes').onclick = () => chooseSame()
  $('guest-not').onclick = async () => {               // not them: the slot stays empty, a fresh code
    await boardJson('/guest/cancel', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ nonce: NONCE, host_key: HOST_KEY }) })
    void openCode()
  }
  // in the OCD Board app: its live scanner instead of the photo picker
  $('guest-reply-label').addEventListener('click', (e) => {
    if (!liveScanAvailable()) return
    e.preventDefault()
    void scanReplyLive()
  })
  ;($('guest-reply') as HTMLInputElement).onchange = (e: Event) => {
    const f = (e.target as HTMLInputElement).files?.[0]
    if (f) void scanReply(f)
  }
}
