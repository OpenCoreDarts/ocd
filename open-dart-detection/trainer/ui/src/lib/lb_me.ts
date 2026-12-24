// Who a leaderboard row belongs to (stats keyed by ID). Two players may share a name,
// so a row central filed under an ID is "mine" only by that ID's key; a row without a key (an old
// row, a pending local run, a player with no ID) is matched by name as it always was.
import { esc } from './dom.ts'

export type LbRow = { player?: string; player_key?: string | null; player_tag?: string | null; pending?: boolean }

export function isMine(e: LbRow, name: string, keys: Record<string, string>): boolean {
  const n = (name || '').trim().toLowerCase()
  if (!n) return false
  if (e.player_key) return keys[n] === e.player_key
  return (e.player || '').trim().toLowerCase() === n
}

/** The name as HTML, with the `#xxxx` tag central adds when two players in the list share it.*/
export function whoHtml(e: LbRow): string {
  return esc(e.player || '') + (e.player_tag ? ' <small class="lb-tag">' + esc(e.player_tag) + '</small>' : '')
}
