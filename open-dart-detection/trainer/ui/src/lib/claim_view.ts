/**
 * The Player ID screen's state, and what each state shows.
 * One function decides; panes/users.ts only paints its answer. Before this the screen hid and showed
 * its parts branch by branch, and a player who already had an ID was still offered "Create my player
 * ID" and "I already have one" — the parts of a player WITHOUT one.
 *
 * The order on the screen: the header (name · Player ID, the short ID with Copy, ✕), one main card
 * with at most one primary action, "My settings", "On this board" (equal rows, Remove last and
 * set apart), and "More", folded. Pure: no DOM, testable without a browser.
*/
import type { IdStatus } from './player_status.ts'
import { needsBackup } from './board_id.ts'
import { wordsCheckDue } from './id_nudge.ts'
import { showsArchive } from './archive_view.ts'

export type ClaimState =
  | 'unknown'      // the board did not answer: no way in is offered
  | 'none'         // a plain player without an ID
  | 'made'         // a board-made ID not backed up yet
  | 'made_backed'  // a board-made ID, backed up
  | 'key'          // a key put on this board with its words or a scan
  | 'guest'        // a live guest pass
  | 'ended_guest'  // a guest pass that ended
  | 'household'    // lives here with a household pass
  | 'closed'       // a name bound to a Player ID with no proof here

/** The order of the old branches, kept: closed (not a guest) first, then a pass, then a key.*/
export function claimState(st: IdStatus | null | undefined): ClaimState {
  if (!st) return 'unknown'
  if (st.closed && !st.guest) return 'closed'
  if (st.household) return 'household'
  if (st.guest) return st.locked ? 'ended_guest' : 'guest'
  if (st.claimed) return st.made_here ? (st.backed_up ? 'made_backed' : 'made') : 'key'
  return 'none'
}

/** Every part of the start step that a state shows or hides, by element id.*/
export const CLAIM_PARTS = [
  'claim-start', 'claim-intro', 'claim-closed', 'claim-new', 'claim-have',
  'claim-linked', 'claim-idcard', 'claim-idcard-title', 'claim-backup', 'claim-backed', 'claim-words-check',
  'claim-guest', 'claim-guest-note',
  'claim-still',
  'claim-mine',
  'claim-board', 'claim-rename-box', 'claim-switch', 'claim-free', 'claim-guest-free',
  'claim-forget', 'claim-guest-end',
  'claim-more', 'claim-restore', 'claim-restore-say', 'claim-other', 'claim-archive',
] as const
export type ClaimPart = typeof CLAIM_PARTS[number]

export interface ClaimView {
  state: ClaimState
  /** the parts shown; every other part of CLAIM_PARTS is hidden*/
  show: ReadonlySet<ClaimPart>
  /** the one primary action, or null where nothing asks to be done next*/
  primary: string | null
}

const KEY: ReadonlySet<ClaimState> = new Set<ClaimState>(['made', 'made_backed', 'key'])

export function claimView(st: IdStatus | null | undefined): ClaimView {
  const state = claimState(st)
  const show = new Set<ClaimPart>()
  const on = (...p: ClaimPart[]) => { for (const x of p) show.add(x) }
  if (state === 'none') on('claim-start', 'claim-intro', 'claim-new', 'claim-have')
  if (state === 'closed') on('claim-start', 'claim-closed', 'claim-have', 'claim-board', 'claim-free')
  if (KEY.has(state)) {
    on('claim-linked', 'claim-idcard', 'claim-board', 'claim-rename-box', 'claim-switch', 'claim-forget',
       'claim-more')
    // Restore asks the stats server. A detached board (central: false) has none.
    // Absent stays shown, so a status from before the flag still offers Restore.
    if (st && st.central !== false) on('claim-restore', 'claim-restore-say')
    if (state !== 'made_backed') on('claim-idcard-title')
    if (state === 'made') on('claim-backup')
    if (state === 'made_backed') on('claim-backed')
    if (state === 'key' && wordsCheckDue(st)) on('claim-words-check')
    // other words replace only a board-made ID nobody backed up: the board refuses them otherwise
    if (needsBackup(st)) on('claim-other')
  }
  if (state === 'guest' || state === 'household') on('claim-guest', 'claim-board', 'claim-rename-box', 'claim-guest-end')
  if (state === 'guest') on('claim-guest-note')
  if (state === 'ended_guest') on('claim-guest', 'claim-guest-note', 'claim-board', 'claim-guest-free')
  // nobody plays under this name now, but its waiting games go out until its player says no
  if ((state === 'closed' || state === 'ended_guest') && st?.still_sends) on('claim-still')
  // a player's own settings, for every player who plays under this name now
  if (state === 'none' || KEY.has(state) || state === 'guest' || state === 'household') on('claim-mine')
  // Personal archive sits in More, after Restore. Never a primary.
  if (showsArchive(state)) on('claim-more', 'claim-archive')
  const primary = state === 'none' ? 'claim-new'
    : state === 'made' ? 'claim-backup-show'
    : state === 'closed' ? 'claim-closed-guest'
    : null
  return { state, show, primary }
}
