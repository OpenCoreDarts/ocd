/**
 * The optional voice note on the feedback screen. No DOM.
 *
 * Two ways to record, and none when neither works, so there is never a dead button:
 *  - 'browser': this device's microphone (MediaRecorder). Browsers allow it only on https or
 *    localhost, and an app's WebView only when the app grants it.
 *  - 'board':   the board's own microphone, for a tablet on the board's plain http:// page,
 *    offered only when the board reports one it can use (GET /feedback/mic).
 * Nothing records until Record is pressed; the hosted page offers neither.
*/

export const MAX_S = 60
/** A browser clip larger than this is refused before it is sent (60 s is about 0.2 MB).*/
export const MAX_BYTES = 1_500_000

export type VoiceMode = 'browser' | 'board' | null

export interface VoiceEnv {
  hosted: boolean
  secure: boolean
  getUserMedia: boolean
  mediaRecorder: boolean
  boardMic: boolean
}

export function voiceMode(env: VoiceEnv): VoiceMode {
  if (env.hosted) return null
  if (env.secure && env.getUserMedia && env.mediaRecorder) return 'browser'
  if (env.boardMic) return 'board'
  return null
}

/** The Record button's words for each way of recording.*/
export function recordLabel(mode: VoiceMode): string {
  return mode === 'board' ? '🎙️ Record on the board’s mic' : '🎙️ Record a voice note'
}

/** The first container this browser records: WebM (Chrome, Android) or Ogg (Firefox),
 *  else MP4 (Safari). '' lets the browser choose.*/
export function pickMime(supported: (type: string) => boolean): string {
  for (const t of ['audio/webm;codecs=opus', 'audio/ogg;codecs=opus', 'audio/webm', 'audio/mp4']) {
    if (supported(t)) return t
  }
  return ''
}

/** 0:07, 1:00.*/
export function fmtElapsed(s: number): string {
  const n = Math.max(0, Math.floor(s))
  return Math.floor(n / 60) + ':' + String(n % 60).padStart(2, '0')
}
