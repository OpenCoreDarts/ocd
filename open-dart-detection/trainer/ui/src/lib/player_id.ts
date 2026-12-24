/**
 * Player ID screens: the pure parts, so they can be
 * tested without a browser. The hosted page (the bundle served by the platform a board is linked
 * to) never offers any of the Player ID ways in: it would invite a player to type the words or a
 * key into someone else's web page. The bridge also denies /identity on that lane.
*/
import { esc } from './dom.ts'

export const HOSTED_ID_NOTE = 'Player IDs are managed at the board.'
export const TYPE_WORDS_LABEL = '⌨ Type my 12 words'

/** npub1abcdefgh…wxyz — enough to recognise, short enough for a slot.*/
export function shortNpub(npub: string): string {
  const s = String(npub || '')
  return s.length > 20 ? s.slice(0, 13) + '…' + s.slice(-4) : s
}

/** The entries of game setup's "Add ID" popup.*/
/** Add ID's choices. A guest pass comes first and works on an empty slot (the visitor's phone brings
 *  the name); the others need the slot's name first. The hosted page offers none.*/
export function idPopHtml(hosted: boolean, hasName = true): string {
  if (hosted) return '<p class="id-hosted-note">' + esc(HOSTED_ID_NOTE) + '</p>'
  const off = hasName ? '' : ' disabled'
  return '<button type="button" data-id-guest="1">🎟 Guest pass</button>'
    + '<button type="button" data-id-scan="1"' + off + '>📷 Scan my ID code</button>'
    + '<button type="button" data-id-type="1"' + off + '>' + esc(TYPE_WORDS_LABEL) + '</button>'
    + '<button type="button" data-id-new="1"' + off + '>Create a new ID</button>'
}

/** The one closed state on the Player ID screen: the name belongs to a Player ID that has
 *  no proof on this board now. Plain words, and the board names no app.*/
export function closedSay(name: string): string {
  const n = String(name || '').trim() || 'This name'
  return n + ' belongs to a Player ID that is not on this board right now. To play as ' + n
    + ': open Guest pass (QR) and scan it with your Player ID app, or type your 12 words here.'
}

/** "Switch to a guest pass": what the player is asked before the key leaves.*/
export function switchAsk(name: string): string {
  const n = String(name || '').trim()
  return 'Switch ' + n + ' to a guest pass?\n\nYour key leaves this board. The name ' + n
    + ' and all its games stay here, kept for your Player ID.\n\nNext time: open Guest pass (QR) on'
    + ' this board and scan it with your Player ID app. You play as ' + n + ' again.'
}

/** A rename went through: the old name and its games stay the player's.*/
export function renameDone(oldName: string, newName: string): string {
  // only the capitals changed (→ "Ann" sticks): the same name
  if (String(oldName || '').trim().toLowerCase() === String(newName || '').trim().toLowerCase())
    return 'Name changed to ' + String(newName || '').trim() + '.'
  return 'Now ' + String(newName || '').trim() + '. Your games as ' + String(oldName || '').trim()
    + ' stay yours, and nobody else can take that name on this board.'
}

/** …and what the screen says once it is done.*/
export function switchDone(name: string): string {
  const n = String(name || '').trim()
  return 'Done: your key is off this board. Next time, open Guest pass (QR) here and scan it with your'
    + ' Player ID app. You play as ' + n + ' again, with all your games.'
}
