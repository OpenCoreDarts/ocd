// Who lives at this board, as the board lists them for a tap. A
// resident is any permanent ID here: a key file or a live household pass. The board decides who is
// one; this only draws the list and reports the tap. The tap is the approval — it happens on the
// board's own screen, never on a phone.
import { esc } from './dom.ts'
import { shortNpub } from './player_id.ts'

export type Resident = { npub: string; name: string }

/** The approval prompt, in one place for every screen that asks.*/
export const TAP_YOUR_NAME = 'Someone who lives here approves: tap your name'
/** ...and on a PIN-protected board: a tap alone approves nothing. */
export const ADMIN_TAP_PIN = 'An admin approves: tap your name, then type your PIN'

/** One button per resident, their board name on it and their short address under it.*/
export function paintResidents(box: HTMLElement, residents: Resident[], onTap: (r: Resident) => void): void {
  box.innerHTML = ''
  for (const r of residents || []) {
    const b = document.createElement('button')
    b.type = 'button'
    b.className = 'resident-tap px-4 py-2 rounded-theme bg-surface-3'
    b.dataset.npub = r.npub
    b.innerHTML = esc(r.name) + '<span class="block text-xs opacity-80">' + esc(shortNpub(r.npub)) + '</span>'
    b.onclick = () => onTap(r)
    box.appendChild(b)
  }
}
