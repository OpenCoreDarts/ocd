/**
 * The ocdarts.com signed-in display name, when this UI is hosted.
 *
 * LAN builds never set this. The Pi roster / /identity scan stay LAN-only
 * (/identity is denied on the live lane); the hosted New Game picker would
 * otherwise be empty, or prefilled with the reserved name "player".
*/
let name = ''

export function setHostedPlayer(n: string): void {
  name = (n || '').trim()
}

export function hostedPlayer(): string {
  return name
}

/** Pick a trainer-valid name from GET /api/auth/me. Empty = none.*/
export function nameFromMe(me: unknown): string {
  const n = String((me as { display_name?: unknown } | null)?.display_name || '').trim()
  if (n.length < 3) return ''
  if (n.toLowerCase() === 'player') return ''
  return n
}

export function mergeHostedPlayer<T extends { name?: string }>(players: T[]): T[] {
  const n = hostedPlayer()
  if (!n) return players
  const k = n.toLowerCase()
  if (players.some(p => (p.name || '').trim().toLowerCase() === k)) return players
  return [{ name: n } as T, ...players]
}

export function roomHref(roomId?: string): string {
  const id = (roomId || '').trim()
  return id ? `/r/${encodeURIComponent(id)}` : '/my-rooms'
}

let roomId = ''
let hosted = false

export function setHostedRoomId(id?: string): void {
  roomId = (id || '').trim()
}

export function hostedRoomHref(): string {
  return roomHref(roomId)
}

export function setHostedSession(on: boolean): void {
  hosted = !!on
}

export function isHostedSession(): boolean {
  return hosted
}
