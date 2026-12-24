// A player's ID status on this board (GET /identity/status): a key file here (`claimed`), or a
// guest pass. One place decides what "signed in" means and how it is shown, so
// setup, the roster and the Players list never disagree (a guest is never shown as a
// local player). Someone who lives here with a household pass is a
// resident: signed in and shown like a key file here, never like a guest.

export type IdStatus = { claimed: boolean; npub?: string | null; guest?: boolean; household?: boolean;
  locked?: boolean; exp?: number | null;
  /** a name bound to a Player ID with no live proof here — the one closed state:
   * a removed key, an ended guest or household pass, a set-aside pass, an old name */
  closed?: boolean;
  /** "Not now" on the result's Save-your-ID card within the last week, on the board's clock*/
  nudge_snoozed?: boolean;
  /** the "12 words on paper?" check was answered on this board*/
  words_checked?: boolean;
  /** the key here was made by this board when the player was added: it keeps the words*/
  made_here?: boolean;
  /** ...and its player said the 12 words are written down*/
  backed_up?: boolean;
  /** lives here: a key file the board did not make, or a live household pass (approves, removes)*/
  resident?: boolean;
  /** a phone Home pass that named a board key this board has since replaced*/
  rescan_key?: boolean;
  /** a live play-only Home pass signed before this key was first shown*/
  rescan_app?: boolean;
  /** the Home pass Not now dismisses*/
  grant_id?: string | null;
  /** false when this board has no stats server set; absent or true when one is */
  central?: boolean
  /** may this board send their games (lib/sharing), and what the question about it says*/
  sharing?: 'yes' | 'no' | 'ask';
  /** may their scores be on the Global board; 'pass' = their phone pass can not reach it*/
  global?: 'yes' | 'no' | 'ask' | 'pass';
  sending?: { host?: string; photos?: boolean };
  /** nobody can play under this name now, and its waiting games still go to the server*/
  still_sends?: boolean;
  /** the player's own settings, as set in My settings */
  settings?: { checkout?: string; correction?: { style: string; confirm: string }; color?: string;
               no_stats?: boolean; no_global?: boolean; groups?: Array<{ hash: string; name: string }> } }

/** This player said no: a ranked result would name them on a list everyone can see. Someone who was
 *  not asked yet is asked by the start.*/
export function staysOffGlobal(s: IdStatus | undefined | null): boolean {
  return !!s && (s.sharing === 'no' || s.global === 'no')
}

export function signedIn(s: IdStatus | undefined | null): boolean {
  return !!s && (s.claimed || ((!!s.guest || !!s.household) && !s.locked))
}

/** The one closed state: a name that belongs to a Player ID with
 *  no live proof here — an ended guest, a removed key, an ended or set-aside household pass, an old
 *  name. It cannot be picked to play; a tap opens a guest pass, the way back with the phone.*/
export function closedName(s: { claimed?: boolean; guest?: boolean; locked?: boolean; closed?: boolean } | undefined | null): boolean {
  return !!s && !s.claimed && (!!s.closed || (!!s.guest && !!s.locked))
}

/** Household passes restored from a board with another id are set aside, not members:
 * the Players list says how many people need to scan once. Empty for 0.*/
export function rescanLine(n: number | null | undefined): string {
  if (!n || n < 1) return ''
  return (n === 1 ? '1 person needs' : n + ' people need') + ' to scan once: this board has a new ID.'
}

/** Under that line: where someone who moved out is removed —
 *  a resident's Player ID screen, opened by the ID ✓ beside their name in the same list. Only
 *  while someone lives here: otherwise there is no such ID ✓ to tap. Empty for 0.*/
export function rescanWhere(n: number | null | undefined, anyResident: boolean): string {
  if (!n || n < 1 || !anyResident) return ''
  return 'Moved out? Someone who lives here removes them: tap ID ✓ beside your name.'
}

/** What is left of a guest pass, as short as it gets: `5h 12m`,
 *  `38m`, `<1m`, `ended`. Minutes are rounded down, so it never promises time the pass has not. A
 *  page keeps it current with lib/guest_clock.ts (elements carrying `data-guest-exp`).*/
export function guestLeft(exp: number | null | undefined, nowS: number = Date.now() / 1000): string {
  if (!exp) return ''
  const left = Math.floor(exp - nowS)
  if (left <= 0) return 'ended'
  const h = Math.floor(left / 3600)
  const m = Math.floor((left % 3600) / 60)
  if (h > 0) return h + 'h ' + m + 'm'
  return m > 0 ? m + 'm' : '<1m'
}

/** The small mark beside a name: 🔑✓ a key here, 🔑 5h 12m a live pass, 🔒 an ended one.*/
export function idMark(s: IdStatus | undefined | null): string {
  if (!s) return ''
  if (s.claimed || (s.household && !s.locked)) return '🔑✓'
  if (s.guest) return s.locked ? '🔒' : '🔑 ' + guestLeft(s.exp)
  if (s.closed) return '🔒'
  return ''
}

/** The Add ID button's own text in a setup slot.*/
export function slotIdLabel(s: IdStatus | undefined | null): string {
  if (s?.claimed || (s?.household && !s.locked)) return 'ID ✓'
  if (s?.guest && !s.locked) return '🔑 ' + guestLeft(s.exp)
  return 'Add ID'
}
