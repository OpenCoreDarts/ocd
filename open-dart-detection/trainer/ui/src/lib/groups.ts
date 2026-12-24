/**
 * Groups travel with the player: a player joins a group on their Player ID
 * screen, and the leaderboard's Group tab picks among the selected player's groups and the board's own.
 * The group is still its passphrase's fingerprint; a NEW group is offered six words.
 * Pure: no DOM.
*/
export type GroupChoice = { hash: string; name: string; board: boolean }

export const SHORT_PASSPHRASE = 'Short passphrases are easy to guess. Six words are safer.'
export const NEW_GROUP_SAY = 'Six words for a new group. Share them with your friends: they type them to join.'
export const GROUPS_NEED_ID = 'Groups need a Player ID.'

/** Under 16 characters is short: warn, never refuse (an existing group keeps its passphrase).*/
export function passphraseWarning(p: string): string {
  const t = (p || '').trim()
  return t && t.length < 16 ? SHORT_PASSPHRASE : ''
}

/** The group the Group tab shows: the last one viewed while it is listed, else the board's default
 *  (the selected player's first group, else the first listed); '' for none.*/
export function pickGroup(d: { groups: GroupChoice[]; default?: string | null }, last: string): string {
  if (last && d.groups.some(g => g.hash === last)) return last
  return d.default || (d.groups[0] ? d.groups[0].hash : '')
}

/** One group: the tab looks as it did before (no picker).*/
export function groupPickerShown(groups: GroupChoice[]): boolean {
  return groups.length > 1
}
