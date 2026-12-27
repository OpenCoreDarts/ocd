/** The players' own callouts, without the DOM: who is listed and where the recorder window lives.
 * The screen is panes/callouts.ts.*/

export type Callout = { name: string; clip: string }
export type CalloutRow = { name: string; clip: string | null; gone?: boolean }

/** Where the recorder opens: a window beside this page; the tablet's browser, because an older board
 * app has no microphone; or the app itself, which has one since 0.1.26.*/
export type RecorderPlace = 'page' | 'browser' | 'app'

export function recorderPlace(ua: string): RecorderPlace {
  if (!/OCDBoard\//.test(ua)) return 'page'
  const [, major, minor, patch] = /OCDBoard\/(\d+)\.(\d+)\.(\d+)/.exec(ua) ?? []
  return Number(major) * 1e6 + Number(minor) * 1e3 + Number(patch) >= 1026 ? 'app' : 'browser'
}

/** One row per player: the checked ones in throw order, then the rest of the list, then recordings
 * of players who left the list (they can still be deleted).*/
export function calloutRows(lineup: readonly string[], roster: readonly string[],
                            callouts: readonly Callout[]): CalloutRow[] {
  const key = (n: string) => n.trim().toLowerCase()
  const clips = new Map(callouts.map(c => [key(c.name), c]))
  const listed = new Map(roster.map(n => [key(n), n]))
  const order = new Set(lineup.map(key).filter(k => listed.has(k)).concat(...listed.keys()))
  const rows: CalloutRow[] = Array.from(order, k => ({ name: listed.get(k)!, clip: clips.get(k)?.clip ?? null }))
  for (const [k, c] of clips) if (!listed.has(k)) rows.push({ ...c, gone: true })
  return rows
}

/** The recorder window. The key goes to the board with the sound; the name is for the window alone.*/
export function recorderUrl(hostname: string, door: { port: number; key: string }, name: string): string {
  return `https://${hostname}:${door.port}/?k=${encodeURIComponent(door.key)}#${encodeURIComponent(name)}`
}
