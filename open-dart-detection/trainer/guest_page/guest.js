// The page a visitor's phone opens to play on a board as themselves.
// Served by the board on its own Wi-Fi only. Hand-written, no build.
//
// The page never sees a key: it builds the UNSIGNED pass and hands it to the visitor's signer app
// (Amber, through an Android intent link) or to a browser extension (window.nostr). The signer
// returns the signed pass by opening `return_base + <event>` — usually in the phone's default
// browser, a fresh page with none of this page's state — so the board takes it from the URL alone.

export const KIND_PASS = 31210
export const NO_SIGNER = 'No signer app opened. Guest passes need a signer app such as Amber for now.'
export const BACKED_OUT = 'Nothing was approved. Try again.'
export const EXPIRED = 'That code has expired. Ask for a new one at the board.'
export const OPENING = 'Opening your signer app…'

/** The canonical tag list — the same order as the board's guest_pass.build_tags (pinned by vectors).
 *  `exp` null is a household pass (someone who lives at the board): `["length","permanent"]` stands
 *  where `expiration` would. */
export function buildTags(c, exp, name) {
  const length = exp == null ? ['length', 'permanent'] : ['expiration', String(Math.floor(exp))]
  return [['d', c.grant_id], ['guest', c.guest_pk], ['venue', c.rig_id], length,
    ['scope', 'play'], ['scope', 'stats:write'], ['name', name], ['nonce', c.nonce]]
}

/** "Tonight": the next 04:00 in the phone's own time (00:00–03:59 → the same morning), in Unix
 *  seconds. `tzOffsetMin` is minutes EAST of UTC (the page passes -getTimezoneOffset()). */
export function expTonight(nowMs, tzOffsetMin) {
  const shift = tzOffsetMin * 60_000
  const local = new Date(nowMs + shift)
  const target = Date.UTC(local.getUTCFullYear(), local.getUTCMonth(), local.getUTCDate(), 4, 0, 0)
  const end = local.getUTCHours() < 4 ? target : target + 86_400_000
  return Math.floor((end - shift) / 1000)
}

export function exp24h(nowMs) {
  return Math.floor(nowMs / 1000) + 86400
}

const KEY_RE = /^[0-9a-f]{64}$/

/** Content the phone signs. Exactly 64 lower-case hex on the challenge is consent; anything else,
 *  including a missing key, a bool, or upper case, is a play-only pass. */
export function passContent(c) {
  const k = c && c.rig_pk
  if (typeof k === 'string' && KEY_RE.test(k)) return 'ocd-consent:v1:' + k
  return ''
}

/** One line above Approve. Names no app. A board with no key says the games stay off the
 *  public lists until the board updates. */
export function consentLine(c) {
  const board = (c && c.board_name) || 'this board'
  const k = c && c.rig_pk
  if (typeof k !== 'string' || !KEY_RE.test(k)) {
    return 'Older board software — your games play here and stay off Global and Ranked until the board updates.'
  }
  if (c.household) {
    return 'Record my games (including ranked matches) on ' + board
      + ' under my Player ID until removed, and send them to the stats service it uses.'
  }
  return 'Record my games (including ranked matches) on ' + board
    + ' under my Player ID, and send them to the stats service it uses.'
}

export function unsignedEvent(c, exp, name, nowS) {
  return { kind: KIND_PASS, created_at: Math.floor(nowS), content: passContent(c), tags: buildTags(c, exp, name) }
}

/** The Amber hand-off: every setting as a named intent extra —
 * a query string is ignored by Chromium-based browsers. The callback holds
 * no `?` or `#` and ends in `/`: the signer appends the URL-encoded event to it. */
export function signerUrl(evt, returnBase) {
  if (/[?#]/.test(returnBase) || !returnBase.endsWith('/')) throw new Error('bad return_base')
  return 'intent:' + encodeURIComponent(JSON.stringify(evt))
    + '#Intent;scheme=nostrsigner;package=com.greenart7c3.nostrsigner;S.type=sign_event;S.returnType=event;'
    + 'S.compressionType=none;S.callbackUrl=' + encodeURIComponent(returnBase) + ';end'
}

/** What the board's answer means, in the visitor's words (the board's /done page says the same). */
export function resultText(code) {
  switch (code) {
    case 'ok': return 'Approved. Look at the board — the host adds you.'
    case 'ok_household': return 'Approved. Look at the board — someone who lives here confirms you.'
    case 'already_answered': return 'This code was already approved.'
    case 'bad_expiry': case 'expired': return "Your phone's clock looks wrong. Check the time and try again."
    case 'wrong_venue': return 'This pass was made for a different board.'
    case 'wrong_person': return 'This code is for someone else — ask for a new code.'
    case 'name_too_long': return 'That name is too long — 24 characters at most.'
    case 'name_chars': return 'That name has a character the board cannot show. Try plain letters.'
    default: return 'That did not work. Ask for a new code at the board.'
  }
}

/** The page's behaviour, with everything outside it passed in (so it is testable without a browser):
 *  now() ms, tzOffset() min east, nostr (or null), post(url, body) → {ok, code, detail}, open(url),
 *  later(fn, ms), say(text), busy(bool). */
export class GuestFlow {
  constructor(c, deps) {
    this.c = c
    this.d = deps
    this.deadline = deps.now() + c.expires_s * 1000
    this.waiting = false
    this.wentHidden = false
    this.done = false
  }

  expired() { return this.d.now() >= this.deadline }

  secondsLeft() { return Math.max(0, Math.ceil((this.deadline - this.d.now()) / 1000)) }

  tick() {
    if (!this.done && this.expired()) { this.done = true; this.d.busy(true); this.d.say(EXPIRED) }
  }

  /** When the pass ends: Unix seconds, or null for a household slot (it lasts until removed). */
  ends(which) {
    if (this.c.household) return null
    const now = this.d.now()
    return which === '24h' ? exp24h(now) : expTonight(now, this.d.tzOffset())
  }

  async approve(name, which) {
    if (this.expired()) { this.tick(); return }
    if (this.done || this.waiting) return
    name = (name || '').trim()
    if (!name) { this.d.say('Type your name for the scoreboard first.'); return }
    const evt = unsignedEvent(this.c, this.ends(which), name, this.d.now() / 1000)
    this.d.busy(true)
    if (this.d.nostr) {
      let r
      try {
        const signed = await this.d.nostr.signEvent(evt)
        r = await this.d.post(this.c.accept_url, { nonce: this.c.nonce, event: signed })
      } catch (e) {
        this.d.busy(false); this.d.say(BACKED_OUT); return
      }
      if (r && r.ok) { this.done = true; this.d.say(resultText(this.c.household ? 'ok_household' : 'ok')); return }
      this.d.busy(false)
      // a Renew code for someone else's row: the board's own sentence names whose (SIGNER_CONTRACT §8)
      this.d.say(r && r.code === 'wrong_person' && r.detail ? String(r.detail) : resultText(r && r.code)); return
    }
    this.waiting = true
    this.wentHidden = false
    this.d.say(OPENING)
    this.d.open(signerUrl(evt, this.c.return_base))
    this.d.later(() => {
      if (this.waiting && !this.wentHidden) { this.waiting = false; this.d.busy(false); this.d.say(NO_SIGNER) }
    }, 2500)
  }

  /** The page went to the background (the signer app opened) or came back to the front. Coming
   *  back here means the visitor left the signer without approving: an approval returns in a NEW
   *  page (the callback), not this one. */
  visibility(hidden) {
    if (!this.waiting) return
    if (hidden) { this.wentHidden = true; return }
    if (this.wentHidden) { this.waiting = false; this.d.busy(false); this.d.say(BACKED_OUT) }
  }
}

// ── the page itself (browser only) ──────────────────────────────────────────────────────────
function hhmm(s) {
  const d = new Date(s * 1000)
  return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0')
}

function boot() {
  const data = document.getElementById('guest-data')
  if (!data) return
  const c = JSON.parse(data.textContent || '{}')
  const $ = (id) => document.getElementById(id)
  $('g-board').textContent = c.board_name || 'this board'
  const consent = $('g-consent')
  if (consent) consent.textContent = consentLine(c)
  if (!c.nonce) return                            // a result or expired page: nothing to approve
  $('g-digits').textContent = c.digits || ''
  const nameIn = $('g-name')
  try { nameIn.value = localStorage.getItem('dt_guest_name') || '' } catch (e) { /* private mode */ }
  const msg = $('g-msg')
  const approve = $('g-approve')
  const choices = { tonight: $('g-tonight'), '24h': $('g-24h') }
  let which = 'tonight'
  const pick = (w) => {
    which = w
    for (const [k, el] of Object.entries(choices)) el.setAttribute('aria-pressed', String(k === w))
  }
  const flow = new GuestFlow(c, {
    now: () => Date.now(),
    tzOffset: () => -new Date().getTimezoneOffset(),
    nostr: window.nostr || null,
    post: async (url, body) => {
      const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      let b = null
      try { b = await r.json() } catch (e) { /* not json */ }
      return { ok: r.ok, code: b && b.code, detail: b && b.detail }
    },
    open: (u) => { location.href = u },
    later: (fn, ms) => setTimeout(fn, ms),
    say: (t) => { msg.textContent = t },
    busy: (b) => { approve.disabled = b },
  })
  if (window.nostr) approve.textContent = 'Approve'
  if (c.household) {
    // someone who lives here: no length to pick — the pass lasts until it is removed at the board
    $('g-choices').hidden = true
    $('g-lives').hidden = false
  } else {
    $('g-tonight-ends').textContent = 'until ' + hhmm(flow.ends('tonight'))
    $('g-24h-ends').textContent = 'until ' + hhmm(flow.ends('24h')) + ' tomorrow'
    choices.tonight.onclick = () => pick('tonight')
    choices['24h'].onclick = () => pick('24h')
    pick('tonight')
  }
  approve.onclick = () => {
    try { localStorage.setItem('dt_guest_name', nameIn.value.trim()) } catch (e) { /* private mode */ }
    void flow.approve(nameIn.value, which)
  }
  document.addEventListener('visibilitychange', () => flow.visibility(document.hidden))
  const left = $('g-left')
  const t = setInterval(() => {
    flow.tick()
    left.textContent = flow.done ? '' : flow.secondsLeft() + ' s left'
    if (flow.done) clearInterval(t)
  }, 1000)
}

if (typeof window !== 'undefined' && typeof document !== 'undefined') {
  window.DartGuest = { buildTags, expTonight, exp24h, unsignedEvent, passContent, consentLine, signerUrl, GuestFlow }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot)
  else boot()
}
