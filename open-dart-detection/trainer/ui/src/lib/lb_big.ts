// The "180s" leaderboard: one row per player. This board counts its own darts;
// Group and Global are counted by central from the darts every board sent it, by the same rule
// (180s Group and Global). Pure helpers; panes/leaderboard.ts paints with them.

/** The leaderboard mode the board serves the count under (trainer/routes/social.py).*/
export const BIG_SCORES_MODE = 'x01_180'

export function isBigScoresBoard(mode: string | null | undefined): boolean {
  return mode === BIG_SCORES_MODE
}

/** The line under the 180s board: what was counted for this scope.*/
export function bigScoresNote(scope: string): string {
  if (scope === 'group') return "180s and 140+ visits by the group's members"
  if (scope === 'global') return '180s and 140+ visits from every board, darts with their pictures'
  return '180s and 140+ visits thrown on this board'
}

/** What a row says: "2 × 180 · 8 × 140+". 140+ is 140 or more, so it is never below the 180s.*/
export function bigScoresCell(e: { metric?: unknown; details?: { n140?: unknown } | null }): string {
  const n180 = Number(e.metric) || 0
  const n140 = Number(e.details && e.details.n140) || 0
  return `${n180} × 180 · ${n140} × 140+`
}

// ---- The photo of each 180 (180s photos) ----------------------------------------

/** A row opens its photos only when it has a 180 (a row of 140+ only has nothing to show).*/
export function hasPhotos(e: { metric?: unknown }): boolean {
  return (Number(e.metric) || 0) > 0
}

/** The board route that lists one player's 180s in the list's scope. The name goes normalised, as
 *  central counts it; the key, when the row has one, wins there.*/
export function bigVisitsUrl(o: { scope: string, player: string, playerKey?: string, group?: string,
                                  since?: number }): string {
  const q = new URLSearchParams({ scope: o.scope, player: String(o.player || '').trim().toLowerCase() })
  if (o.playerKey) q.set('player_key', o.playerKey)
  if (o.group) q.set('group', o.group)
  if (o.since) q.set('since', String(o.since))
  return '/leaderboard/180s/visits?' + q.toString()
}

export function bigPhotoUrl(captureId: string, camera: string): string {
  return '/leaderboard/180s/photo/' + encodeURIComponent(captureId) + '/' + encodeURIComponent(camera)
}

/** "cam0" → "Camera 1": people count cameras from one.*/
export function cameraLabel(camera: string): string {
  const m = /^cam(\d+)$/.exec(camera)
  return m ? 'Camera ' + (Number(m[1]) + 1) : camera
}

/** The scale that keeps a photo of aspect `aspect` (width / height), shown full width in a square box and
 *  turned `turn` degrees, whole inside the box.*/
export function photoFit(turn: number, aspect: number): number {
  const t = (turn * Math.PI) / 180, c = Math.abs(Math.cos(t)), s = Math.abs(Math.sin(t))
  const w = 1, h = 1 / aspect
  return Math.min(1, 1 / Math.max(w * c + h * s, w * s + h * c))
}

/** The CSS transform that turns a photo so the 20 points up (central sends the angle per camera).*/
export function photoTransform(turn: number, aspect: number): string {
  const t = ((Number(turn) || 0) % 360 + 360) % 360
  return t ? `rotate(${t}deg) scale(${photoFit(t, aspect).toFixed(4)})` : ''
}
