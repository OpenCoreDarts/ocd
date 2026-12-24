/**
 * Personal archive on the Player ID screen.
 * What the screen asks, in one place. The DOM is archive_step.ts; this file has no inputs.
 *
 * A board that holds the key asks for nothing else. A board that does not asks for an
 * archive key first. The 12 recovery words stay behind a warning and a separate confirm.
*/
export type ArchiveMode = 'key' | 'words-warn' | 'words' | 'passphrase'

export type ArchiveOpen = { player: string; keyHeld: boolean; npub: string }
export type ArchiveHooks = {
  show: (section: string) => void
  fetch: (path: string, opts?: RequestInit) => Promise<Response>
  /** Where someone lives, the board asks them to tap. Resolves their npub, or null if they step back.*/
  approve?: (residents: { npub: string; name: string }[]) => Promise<string | null>
}

/** More holds the row for a key on this board, a closed name, and someone who lives here.
 *  Not for a player without an ID, and not for a guest.*/
const ARCHIVE_STATES = new Set(['made', 'made_backed', 'key', 'closed', 'household'])

export function showsArchive(state: string): boolean {
  return ARCHIVE_STATES.has(state)
}

export function keyHeld(state: string): boolean {
  return state === 'made' || state === 'made_backed' || state === 'key'
}

/** Show my archive key. Only the board that holds the key, and never the hosted page.*/
export function showArchiveKey(hosted: boolean, held: boolean): boolean {
  return !hosted && held
}

export interface ArchiveFields {
  file: boolean
  exportPassphrase: boolean
  archiveKey: boolean
  playerId: boolean
  words: boolean
  importPassphrase: boolean
  warning: boolean
  wordsLink: boolean
  passphraseLink: boolean
}

const NONE: ArchiveFields = {
  file: false, exportPassphrase: false, archiveKey: false, playerId: false,
  words: false, importPassphrase: false, warning: false, wordsLink: false, passphraseLink: false,
}

/** Which blocks exist. `words` is false until the warning has been confirmed. Hosted: nothing.
 *  `known` means this board already has the player's Player ID (a closed name, or someone who
 *  lives here). The screen then does not ask for it.*/
export function archiveFields(
  hosted: boolean, held: boolean, mode: ArchiveMode, known = false,
): ArchiveFields {
  if (hosted) return NONE
  if (held) return { ...NONE, file: true }
  return {
    file: true,
    exportPassphrase: true,
    playerId: !known,
    archiveKey: mode === 'key' || mode === 'words-warn',
    words: mode === 'words',
    importPassphrase: mode === 'passphrase',
    warning: mode === 'words-warn',
    wordsLink: mode === 'key' || mode === 'passphrase',
    passphraseLink: mode === 'key' || mode === 'words-warn',
  }
}

export const ARCHIVE_ROW = 'Personal archive'
export const SAVE_ARCHIVE = 'Save my archive'
export const RESTORE_FILE = 'Restore this file'
export const CHOOSE_FILE = 'Choose the file'
export const ARCHIVE_BACK = '← Back'
export const WORDS_LINK = 'Use my 12 recovery words instead'
export const WORDS_CONFIRM = 'Show the 12 words'
export const WORDS_WARN = 'Your 12 words can do anything as you. Only type them on a board you trust. Your archive key is safer and is enough to restore.'
export const WORDS_MEMORY = 'These words are used in memory only and are not saved on this board.'
export const KEY_LABEL = 'Archive key'
export const KEY_HINT = 'It starts with ocdak1.'
export const PLAYER_ID_LABEL = 'Player ID'
export const PLAYER_ID_HINT = 'The public one your phone shows.'
export const PASS_LABEL = 'Passphrase'
export const PASS_HINT = 'At least 8 characters. It is used in memory only and is not saved on this board.'
export const PASS_LINK = 'This file uses a passphrase'
export const KEY_LINK = 'Use an archive key instead'
export const OWN_NOTE = 'This board already has your Player ID, so nothing else is asked.'
export const FOREIGN_NOTE = 'This board does not have your Player ID. An archive key restores the file. On your own board: Personal archive, then Show my archive key.'
export const SHOW_ARCHIVE_KEY = 'Show my archive key'
export const KEY_PURPOSE = 'This opens your saved archive files on another board. It cannot be used to play as you.'
export const SAVE_HEAD = 'Save a file'
export const RESTORE_HEAD = 'Restore a file'
export const FILE_FIRST = 'Choose the file first.'
export const NEED_KEY = 'Type the archive key and the Player ID.'
export const NEED_KEY_ONLY = 'Type the archive key.'
export const NEED_WORDS = 'Type your 12 recovery words.'
export const NEED_PASS = 'Use at least 8 characters.'
export const SAVED = 'Your archive is saved.'

export function unownedLine(n: number): string {
  if (n === 1) return '1 older game on this board is not linked to your Player ID and was not included.'
  return n + ' older games on this board are not linked to your Player ID and were not included.'
}

export function exportDone(unowned: number): string {
  if (unowned > 0) return SAVED + ' ' + unownedLine(unowned)
  return SAVED
}

export function restoredLine(games: number): string {
  if (games === 1) return 'Restored 1 game.'
  return 'Restored ' + games + ' games.'
}

export function unownedCount(headers: { get(name: string): string | null }): number {
  const raw = headers.get('X-OCD-Archive-Legacy-Unowned') || headers.get('x-ocd-archive-legacy-unowned') || ''
  const n = Number(raw)
  if (!Number.isFinite(n) || n <= 0) return 0
  return Math.floor(n)
}

const SENTENCE: Record<string, string> = {
  game_in_progress: 'A game is in progress.',
  resumable_game_pending: 'A game is waiting to be resumed.',
  invalid_key_or_corrupt_archive: 'That was the wrong key, or the file is damaged.',
  invalid_archive: 'That file could not be read.',
  archive_too_large: 'That file is too large.',
  admin_pin: 'This needs the board admin.',
  admin_required: 'This needs the board admin.',
  at_board: 'Change this at the board.',
  name_bound: 'That name belongs to a different Player ID on this board.',
  player_ids_unavailable: 'Player IDs are not available on this board.',
  archive_failed: 'That did not work. Try again.',
  no_key_here: 'This board does not keep an archive key for this player.',
}

export function archiveSentence(code: string): string {
  return SENTENCE[code] || SENTENCE.archive_failed
}

export const ARCHIVE_CODES = Object.keys(SENTENCE)
