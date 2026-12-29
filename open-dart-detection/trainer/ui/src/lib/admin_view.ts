/**
 * What the Settings → Admins card shows.
 * DOM-free: node --test drives it; panes/admins.ts paints it.
*/
import type { AdminState } from './admin_session.ts'

export type RowAction = 'set_pin' | 'reset_pin' | 'make_owner' | 'remove'

/** The owner line, or the question while there is none.*/
export function ownerLine(s: AdminState): string {
  if (!s.owner) return 'Who owns this board? Pick your name.'
  const row = s.admins.find(a => a.npub === s.owner!.npub)
  return 'Owner: ' + (row ? row.name : 'someone without a Player ID here')
}

/** "PIN set" / "No PIN" beside an admin's name.*/
export function pinWord(has: boolean): string { return has ? 'PIN set' : 'No PIN' }

/** The state of the board in one line under the title.*/
export function protectionLine(s: AdminState): string {
  if (s.damaged) return s.damaged_detail || 'The admins file is damaged. On the Pi run: sudo ocd-core admin-reset --clear'
  if (s.protected) return 'PIN protection is on: adding a Player ID and the board settings ask for an admin\'s PIN.'
  if (s.owner) return 'No PIN yet: the board is open, as it always was.'
  return 'No owner yet: the board is open, as it always was.'
}

/** The buttons an admin's row offers. Reset is another admin's job; Remove and Make owner
 *  are the owner's; a PIN that is missing is set there and then.*/
export function rowActions(s: AdminState, row: AdminState['admins'][number]): RowAction[] {
  const out: RowAction[] = []
  if (!row.has_pin && (s.protected || row.owner)) out.push('set_pin')
  if (row.has_pin && s.admins.filter(a => a.has_pin).length > 1) out.push('reset_pin')
  if (!row.owner) out.push('make_owner', 'remove')
  return out
}

export const ROW_WORDS: Record<RowAction, string> = {
  set_pin: 'Set PIN', reset_pin: 'Reset PIN', make_owner: 'Make owner', remove: 'Remove',
}

/** Players with a Player ID here who are not admins yet: who Add admin offers.*/
export function addable(s: AdminState): Array<{ npub: string; name: string }> {
  const admins = new Set(s.admins.map(a => a.npub))
  return s.players.filter(p => !admins.has(p.npub))
}

/** The copy code read aloud: three groups of four.*/
export function codeInWords(code: string): string {
  const c = (code || '').toUpperCase().replace(/[\s-]/g, '')
  return c.length === 12 ? c.slice(0, 4) + ' ' + c.slice(4, 8) + ' ' + c.slice(8) : c
}

/** A scanned copy QR (`http://<address>/api/admin/v1/copy/<code>`) as address and code, or null.*/
export function parseCopyUrl(text: string): { address: string; code: string } | null {
  const m = /^http:\/\/([^/\s]+)\/api\/admin\/v1\/copy\/([A-Za-z0-9]{12})\/?$/.exec((text || '').trim())
  return m ? { address: m[1], code: m[2].toUpperCase() } : null
}

/** The screen-lock card's line: a lock that lives on this tablet says so. */
export function screenLockLine(s: AdminState | null, tabletLockOn: boolean): string {
  if (s && s.protected) {
    return s.lock_on_play
      ? "Every screen of this board stays on Play. An admin's PIN lets one screen off for 10 minutes."
      : "Locks every screen of this board on Play. An admin's PIN unlocks it."
  }
  if (tabletLockOn) return 'This lock is on this tablet only. Set a PIN in Admins to lock every screen of the board.'
  return 'Set a PIN in Admins first: this lock unlocks with an admin\'s PIN. Without one, it locks this tablet only.'
}

/** Settings → Admins, while a PIN is open on this screen. */
export function openLine(name: string, keepMs: number): string {
  const min = keepMs < 60_000 ? 0 : Math.round(keepMs / 60_000)
  const time = min >= 1 ? min + (min === 1 ? ' minute' : ' minutes') : Math.round(keepMs / 1000) + ' seconds'
  return (name ? name + "'s PIN" : 'The PIN') + ' stays open on this screen until ' + time
    + ' pass without a tap. Lock ends it now.'
}
