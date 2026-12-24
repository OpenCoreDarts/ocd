/**
 * The file name of a shared or saved recap image: the game, who played, and when.
 *
 *   ocd-501-double-out-sam-20261109-234512.png
 *
 * Every recap of a mode used to be called the same (`ocd-501-double-out.png`), so two saves
 * could not be told apart in a Downloads folder and one could replace the other.
 * The time is the device's local time. Up to three player names are kept; a longer field is
 * written as a count. Accents are dropped (Zoë → zoe); a name with no latin letters or
 * digits at all is left out.
*/
const MAX_PLAYERS = 3
const MAX_PART = 24

export function slugPart(s: string): string {
  return (s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').trim().toLowerCase()
    .replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '')
    .slice(0, MAX_PART).replace(/-$/, '')
}

function two(n: number): string { return n < 10 ? '0' + n : String(n) }

export function shareStamp(at: Date): string {
  return String(at.getFullYear()) + two(at.getMonth() + 1) + two(at.getDate())
    + '-' + two(at.getHours()) + two(at.getMinutes()) + two(at.getSeconds())
}

export function shareFileName(mode: string, players: string[], at: Date): string {
  const parts = ['ocd', slugPart(mode) || 'game']
  const names = (players || []).map(slugPart).filter(Boolean)
  if (names.length > MAX_PLAYERS) parts.push(names.length + '-players')
  else parts.push(...names)
  parts.push(shareStamp(at))
  return parts.join('-') + '.png'
}

export type ShareFallback = {
  /** Save the screenshot to the device.*/
  save: boolean
  /** What to do with the text afterwards.*/
  then: 'none' | 'intent' | 'copy'
  /** What the button says for a moment; null leaves it alone.*/
  label: string | null
}

/**
 * What Share does when the browser cannot hand the picture to the share sheet (the board
 * page on plain http has no navigator.share).
 *
 * A saved picture IS the share. It used to be followed by Android's text share sheet, which
 * cannot carry a file: the player saw "saved" and then a share sheet holding only the game's
 * name. The text goes out only when there is no picture.
*/
export function shareFallback(have: { hasFile: boolean; android: boolean; clipboard: boolean }): ShareFallback {
  if (have.hasFile) return { save: true, then: 'none', label: '✓ saved to Downloads' }
  if (have.android) return { save: false, then: 'intent', label: null }
  if (have.clipboard) return { save: false, then: 'copy', label: '✓ copied' }
  return { save: false, then: 'none', label: 'couldn’t share' }
}
