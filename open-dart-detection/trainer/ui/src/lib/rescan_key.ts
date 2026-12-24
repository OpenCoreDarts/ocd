/** Copy for a board key that no longer signs this phone's games.*/

export const REPLACE_BOARD_KEY =
  'Every phone Player ID that plays here will need to scan once more.'

/** A Home pass that named the key just replaced. Renew is the row's own button.*/
export function rescanKeyLine(name: string): string {
  return name + ': scan once more so your games count for you.'
}

/**
 * A legacy play-only pass from before consent. The board shows it once, and never for a
 * pass whose player chose play-only. This helper only pins the sentence.
*/
export function rescanAppLine(name: string): string {
  return name + ': update your Player ID app and scan once more so your games count for you.'
}

/** Settings → Backup, only while this board holds a consent pass.*/
export const CONSENT_BACKUP_NOTE =
  'A backup with consent passes needs up-to-date board software to restore.'
