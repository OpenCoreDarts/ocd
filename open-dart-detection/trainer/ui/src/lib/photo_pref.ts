/** Copy and visibility of the dart-photo switch. */
import { isHostedSession } from './online/hosted_player.ts'

export const PHOTO_LABEL = 'Help improve detection (send dart photos)'
const PHOTO_HINT = 'Dart photos train the vision model and attach board photos to 180s.'
const PHOTO_NOT_NEEDED = 'Stats and leaderboards work without them. Please leave it on if you can: these photos help the detection get better.'
const PHOTO_GLOBAL_NEEDS = 'Your stats and the Board and Group lists work without them. Global needs them.'
const PHOTO_HINT_OFF = 'Off: your 180s have no photo, and the accuracy heatmap stays on this board.'
export const NO_PHOTOS_SENT = 'No dart photos are sent.'
export const GLOBAL_MAY_MISS = 'Scores may not appear on Global.'

export type PhotoView = {
  offered?: boolean
  stats_server?: boolean
  send_dart_photos?: boolean
  fixed?: boolean
  global_without_photos?: boolean
  note?: string
}

/** One sentence group per line. Without a yes from the stats server the text promises nothing about Global. */
export function photoHint(on: boolean, globalWithoutPhotos?: boolean): string {
  const lines = [PHOTO_HINT, globalWithoutPhotos === true ? PHOTO_NOT_NEEDED : PHOTO_GLOBAL_NEEDS]
  if (!on) lines.push(PHOTO_HINT_OFF)
  return lines.join('\n')
}

export function photoRow(v: PhotoView): { show: boolean; line: string } {
  if (v.stats_server === false) return { show: false, line: v.note || NO_PHOTOS_SENT }
  if (!v.offered) return { show: false, line: '' }
  return { show: true, line: v.note || '' }
}

export function photoHosted(): { show: boolean; ask: boolean } {
  if (isHostedSession()) return { show: false, ask: false }
  return { show: true, ask: true }
}
