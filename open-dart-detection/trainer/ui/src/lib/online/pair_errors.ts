/**
 * Pairing a board with ocdarts.com from the Settings pane.
 *
 * The hub answers a claim with a code word ({error: 'bad_code'} …), the bridge
 * forwards it as the HTTP `detail`, and the person at the tablet needs a sentence.
 * DOM-free: node --test drives this file.
*/

export type PairStatus = {
  paired?: boolean
  status?: string | null
  label?: string | null
  rig_id?: string | null
  allow_takeover?: boolean
}

const SENTENCES: Record<string, string> = {
  bad_code: 'That code isn’t right — check it on ocdarts.com',
  unknown_or_expired_code: 'Code expired — generate a new one on ocdarts.com',
  code_already_used: 'That code was already used — generate a new one on ocdarts.com',
  rig_id_already_owned: 'This board is already linked to another account',
  owned: 'This board is already linked to another account',
  bad_rig_id: 'This board has no usable rig id — check DT_RIG_ID in config.env',
  rate_limited: 'Too many tries — wait a few minutes and try again',
  'code required': 'Type the code from ocdarts.com first',
  'pair_token required': 'Paste the pair token from ocdarts.com first',
  'invalid pair_token': 'That token isn’t right — copy it again from ocdarts.com',
  'claim failed': 'ocdarts.com did not accept the code — try again',
}

/** The hub/bridge refusal as a sentence. Unknown words pass through; nothing → by status.*/
export function pairErrorText(detail: unknown, status = 0): string {
  const d = typeof detail === 'string' ? detail.trim() : ''
  if (d && SENTENCES[d]) return SENTENCES[d]
  // the bridge prefixes nothing, but the hub's owned reply also carries a long `detail`
  if (/already linked|already_owned/i.test(d)) return SENTENCES.owned
  if (d) return d
  if (status === 0) return 'Cannot reach the board — is the tablet on the same network?'
  if (status === 404 || status === 503) return 'The online play add-on is not running on this board'
  if (status === 401 || status === 410 || status === 422) return 'ocdarts.com refused the code — generate a new one'
  if (status >= 500) return 'ocdarts.com is not answering — try again in a minute'
  return 'Pairing failed (' + status + ')'
}

/** One line of truth about where this board stands with ocdarts.com.*/
export function pairStatusLine(p: PairStatus | null | undefined): string {
  const rig = p?.rig_id ? ' · rig ' + p.rig_id : ''
  const s = p?.status || null
  if (s === 'active' || p?.paired) return 'paired' + (p?.label ? ' as ' + p.label : '') + rig
  // Name the PAGE, not just the site. "confirm on ocdarts.com" sent a player hunting:
  // he generated the code, paired the board, then looked for a Confirm button on the page
  // he happened to be on. Confirm lives on the boards list, and only appears once the
  // board has claimed the code — so the one thing this line must carry is where to look.
  if (s === 'pending_confirm') return 'press Confirm on ocdarts.com → Account' + rig
  return 'not paired' + rig
}

/** Which blocks of the pane show for a given pair status.*/
export function pairPaneParts(p: PairStatus | null | undefined): { code: boolean; token: boolean; takeover: boolean } {
  const active = p?.status === 'active' || !!p?.paired
  return {
    code: !active,
    token: !active && p?.status === 'pending_confirm',
    takeover: active,
  }
}

/** Is the dart-room add-on loaded on this board at all (regardless of pairing)?*/
export function bridgeLoaded(s: { plugins?: Record<string, unknown>; integrations?: { dart_room?: unknown } } | null | undefined): boolean {
  if (!s) return false
  if (s.plugins && 'dart_room' in s.plugins) return !!s.plugins.dart_room
  return !!s.integrations?.dart_room
}

/**
 * A pasted pair token, cleaned — or the reason it cannot be one.
 *
 * The hub mints it with secrets.token_urlsafe(32): 43 characters of A–Z a–z 0–9 - _. A paste
 * from a phone or a chat app brings newlines, spaces, wrapping quotes or a trailing full stop;
 * none of those can be part of a token, so they are dropped. What is left must look like a
 * token, and if it does not the person is told WHAT is wrong instead of a round trip that
 * comes back "invalid".
*/
export const PAIR_TOKEN_LEN = 43

export function normalizePairToken(raw: string): { token: string; error: string } {
  let t = String(raw || '').replace(/\s+/g, '')
  t = t.replace(/^["'“”‘’«»`]+|["'“”‘’«»`.,;:]+$/g, '')
  if (!t) return { token: '', error: SENTENCES['pair_token required'] }
  const bad = t.match(/[^A-Za-z0-9_-]/)
  if (bad) {
    return { token: '', error: `That is not a pair token — it contains “${bad[0]}”. Copy only the token from ocdarts.com → Account.` }
  }
  if (t.length < PAIR_TOKEN_LEN) {
    return { token: '', error: `That pair token is too short — ${t.length} of ${PAIR_TOKEN_LEN} characters. Copy the whole token.` }
  }
  if (t.length > PAIR_TOKEN_LEN + 8) {
    return { token: '', error: `That is too long for a pair token (${t.length} characters) — copy only the token, not the text around it.` }
  }
  return { token: t, error: '' }
}
