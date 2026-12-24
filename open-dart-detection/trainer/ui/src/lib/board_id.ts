/**
 * Every player gets a Player ID: the board makes one
 * when a player is added, quietly. Its 12 words stay on the board until the player backs them up, so
 * until then the ID lives only on this board. And "Free this name": a name
 * whose ID is gone for good gets a new one. The pure parts, testable without a browser. No product
 * names: the board speaks of "your Player ID app" at most.
*/
import { esc } from './dom.ts'
import type { IdStatus } from './player_status.ts'

export const BACKUP_LABEL = 'Back up ID'
export const BACKUP_SHOW = 'Show my 12 words'
export const FREE_LABEL = 'Free this name'
/** A guest's or household member's games stay off Global until the board can prove they are theirs
 *  everywhere (delegation, later): their Global switch would do nothing.*/
export const PASS_GLOBAL = 'Pass games stay off Global for now'

/** A key this board made, whose player has not said the 12 words are written down.*/
export function needsBackup(s: IdStatus | null | undefined): boolean {
  return !!s && !!s.claimed && !!s.made_here && !s.backed_up
}

/** On the Player ID screen, above "Show my 12 words".*/
export function onlyHereLine(name: string): string {
  const n = String(name || '').trim() || 'This player'
  return n + '’s Player ID lives only on this board until it is backed up: write down its 12 words.'
}

/** On the Player ID screen of a board-made ID that is backed up: the
 *  board deleted its copy of the 12 words when they were written down, and says so plainly.*/
export const WORDS_GONE_LINE = 'This board made this Player ID. It no longer keeps its 12 words: they are on your paper.'

/** "I wrote them down" the board did not take: the showing ran out (15 minutes) or the board
 *  restarted. Nothing is marked and the words stay on the board: show them again.*/
export const BACKUP_NOT_DONE = 'Not backed up yet: this showing ran out. Tap Show my 12 words again, then I wrote them down.'

/** A numbered seat ("Player 1", "P2"): the board makes no Player ID for it (trainer.board_ids).*/
export function seatName(name: string): boolean {
  return /^(player|p)\s*\d+$/i.test(String(name || '').trim())
}

/** On a board with no PIN, after a Player ID is made. Absent when a PIN is set,
 *  when the board has not said, and on the hosted page.*/
export const OPEN_BOARD_PIN_NUDGE = 'Set a board PIN in Settings → Admins. Without one, any device'
  + ' on your home network can ask for the 12 words and the archive key.'

/** The sentence only when `hasPin` is exactly false. null and undefined show nothing.*/
export function openBoardPinNudge(hasPin: boolean | null | undefined): string {
  return hasPin === false ? OPEN_BOARD_PIN_NUDGE : ''
}

/** Players → Add said "tap Save ID" before every player got an ID (replaced). Escaped.
 *  `hasPin === false` appends the open-board PIN line. A seat name gets neither.*/
export function addedLine(name: string, hasPin?: boolean | null): string {
  if (seatName(name)) return '✓ <b>' + esc(name) + '</b> added. A seat name like this gets no Player ID.'
  const base = '✓ <b>' + esc(name) + '</b> added, with a Player ID. Tap <b>' + BACKUP_LABEL
    + '</b> to write down its 12 words: until then it lives only on this board.'
  const nudge = openBoardPinNudge(hasPin)
  return nudge ? base + ' ' + esc(nudge) : base
}

/** Settings → Backup: what a board-made ID's backup is. Names the board's own controls.*/
export const BACKUP_SCREEN_LINE = 'Player IDs made on this board live only on this board until backed up:'
  + ' each player’s 12 words (Players → Back up ID), or Export now with the box for the player keys ticked.'

/** Settings → Backup, said plainly wherever the daily backup is.*/
export const DAILY_NO_KEYS = 'The daily backup never holds player keys: only the key backup does'
  + ' (Export now with the box for the player keys ticked).'

/** The one-time line at the top of Settings after the update: one key backup keeps every
 *  board-made Player ID safe. Dismissible, never blocking; the board decides when it shows.*/
export const IDS_NUDGE_TITLE = 'Back up your players’ IDs once'
export const IDS_NUDGE_TEXT = 'The players on this board have Player IDs that live only here. The daily'
  + ' backup never holds player keys. Export now once with the player keys ticked and a password: on a'
  + ' new SD card that file brings every player back as themselves.'

/** The board's GET /backup says whether the line shows; an older board sends nothing (no line).*/
export function idsNudgeShown(state: { ids_nudge?: boolean } | null | undefined): boolean {
  return !!state && state.ids_nudge === true
}

/** The question before an import: a backup without keys says it holds no player keys.
 *  `keysLine` is what a key backup puts back, said by the Settings pane; null for a plain backup.*/
export function importAsk(keysLine: string | null): string {
  return 'Replace the games, highscores, player list, groups, and calibration on this board with this backup? '
    + (keysLine != null ? keysLine : 'This backup holds no player keys. ')
    + 'The current copies are kept on the board.'
}

function nameList(names: string[]): string {
  return names.length === 1 ? names[0]
    : names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1]
}

/** What an import says about Player IDs: the board-made IDs that never left the old card
 *  come back as the same players with a new ID; a newer key backup beside it kept them closed; a key
 *  backup older than a name's newer ID leaves that name its newer ID (the older key is kept aside).*/
export function importIdsLine(ids: { continued?: string[], newer_key_backup?: boolean, kept_newer?: string[] }
  | null | undefined): string {
  if (!ids) return ''
  const clean = (xs: string[] | undefined) => (xs || []).map(n => String(n || '').trim()).filter(Boolean)
  const kept = clean(ids.kept_newer)
  const keptLine = !kept.length ? ''
    : ' ' + nameList(kept) + (kept.length === 1
      ? ' keeps the newer Player ID this board gave them. The older key in this file is kept aside, unused.'
      : ' keep the newer Player IDs this board gave them. The older keys in this file are kept aside, unused.')
  const names = clean(ids.continued)
  if (names.length) {
    return ' ' + nameList(names) + (names.length === 1 ? ' gets' : ' get') + ' a new Player ID on this board. '
      + (names.length === 1 ? 'It' : 'Theirs') + ' never left the old card, so their games stay theirs here.'
      + keptLine
  }
  if (ids.newer_key_backup)
    return ' A newer key backup is in this folder: import it too, to bring the players’ own IDs back.' + keptLine
  return keptLine
}

/** Remove my ID / Switch to a guest pass for a board-made ID that was never backed up.*/
export function backupWarn(name: string): string {
  const n = String(name || '').trim()
  return n + '’s 12 words were never backed up. Once the key leaves this board, nobody can play as'
    + ' this Player ID again. Back up first: Show my 12 words.'
}

/** ✕ in Players on a board-made ID: the row goes, the ID stays on the board.*/
export function removeFromListAsk(name: string): string {
  const n = String(name || '').trim()
  return 'Remove ' + n + ' from the list?\n\nTheir Player ID stays on this board: add ' + n
    + ' again to bring it back, with all its games.'
}

/** Free this name: asked first, in the words.*/
export function freeAsk(name: string): string {
  const n = String(name || '').trim()
  return n + '’s old games stay with their old ID. Only do this if ' + n + ' lost their 12 words.'
    + '\n\n' + n + ' gets a new Player ID on this board. If the old ID comes back, it is asked for another name.'
}

export function freeDone(name: string): string {
  const n = String(name || '').trim()
  return n + ' is free again, with a new Player ID on this board. Back it up: write down its 12 words.'
}

/** The old ID coming back after its name was freed: said plainly, on the waiting screen.*/
export function givenAwayLine(name: string): string {
  return 'The name ' + String(name || '').trim() + ' on this board was given to someone else. Choose a new name.'
}
