/** From a raw recording to the clip the board keeps: cut the silence, bring it to the caller's
 * loudness, write a WAV. Pure, no DOM and no Web Audio (panes/callouts.ts decodes).
 *
 * A sound is heard as loud as its loudest 0.4 s, so a short shout needs more level than a long word.
 * The caller's own clips measure -19 dB there, in every voice. A tablet across the room gives anything
 * from a whisper to a shout, and a callout must sit between two of those clips.
*/

export const RATE = 24000
const WINDOW = RATE / 50                 // 20 ms
const MAX = 3 * RATE
const BEFORE = Math.round(0.06 * RATE)   // air kept around the words
const AFTER = Math.round(0.15 * RATE)
const SOFT = 10                          // windows: a soft S or F beside a loud part lasts 0.2 s at most
const FADE = RATE / 200                  // 5 ms, so neither end clicks
const SILENT = 0.005                     // below this the loudest part is the room, not a voice
const HEARD = 20                         // windows: 0.4 s
const TARGET = 0.11                      // -19 dB
const KNEE = 0.6                         // above this a peak is bent, and it never passes CEILING
const CEILING = 0.89                     // -1 dB

function loudness(x: Float32Array): number[] {
  const out: number[] = []
  for (let at = 0; at < x.length; at += WINDOW) {
    const part = x.subarray(at, at + WINDOW)
    out.push(Math.sqrt(part.reduce((sum, v) => sum + v * v, 0) / part.length))
  }
  return out
}

function bent(v: number): number {
  const a = Math.abs(v)
  if (a <= KNEE) return v
  const room = CEILING - KNEE
  return Math.sign(v) * (KNEE + room * Math.tanh((a - KNEE) / room))
}

function wavFile(x: Float32Array): Uint8Array {
  const file = new Uint8Array(44 + 2 * x.length)
  const v = new DataView(file.buffer)
  const text = (at: number, s: string) => { for (let i = 0; i < s.length; i++) v.setUint8(at + i, s.charCodeAt(i)) }
  text(0, 'RIFF'); v.setUint32(4, file.length - 8, true)
  text(8, 'WAVEfmt '); v.setUint32(16, 16, true)
  v.setUint16(20, 1, true); v.setUint16(22, 1, true)             // PCM, mono
  v.setUint32(24, RATE, true); v.setUint32(28, 2 * RATE, true)
  v.setUint16(32, 2, true); v.setUint16(34, 16, true)
  text(36, 'data'); v.setUint32(40, 2 * x.length, true)
  x.forEach((s, i) => v.setInt16(44 + 2 * i, Math.round(s * 32767), true))
  return file
}

/** The recording (mono, RATE) as a clip, or null when nobody spoke.*/
export function calloutWav(x: Float32Array): Uint8Array | null {
  const windows = loudness(x)
  // The fifth loudest window, not the loudest: a tap on the glass is over in two.
  const loud = [...windows].sort((a, b) => b - a)[4] ?? 0
  if (loud < SILENT) return null
  // Words reach a quarter of the loud part; the room with its breath and steps stays under that. A
  // soft sound right beside a word belongs to it, the same sound a second earlier does not.
  const voiced = (w: number) => w >= loud * 0.25
  const soft = (w: number | undefined) => w !== undefined && w >= loud * 0.06
  let first = windows.findIndex(voiced)
  let last = windows.reduce((at, w, i) => voiced(w) ? i : at, 0)
  for (let n = 0; n < SOFT && soft(windows[first - 1]); n++) first--
  for (let n = 0; n < SOFT && soft(windows[last + 1]); n++) last++
  const from = Math.max(0, first * WINDOW - BEFORE)
  const to = Math.min(x.length, (last + 1) * WINDOW + AFTER, from + MAX)
  const power = windows.map(w => Math.min(w, loud) ** 2)     // capped, for the same tap on the glass
  const heard = power.map((_, i) => power.slice(i, i + HEARD).reduce((sum, p) => sum + p, 0) / HEARD)
  const gain = TARGET / Math.sqrt(Math.max(...heard))
  const out = x.slice(from, to)
  for (let i = 0; i < out.length; i++) {
    const edge = Math.min(1, i / FADE, (out.length - 1 - i) / FADE)
    out[i] = bent(out[i]! * gain) * edge
  }
  return wavFile(out)
}

export function base64(bytes: Uint8Array): string {
  let text = ''
  for (let at = 0; at < bytes.length; at += 0x8000) text += String.fromCharCode(...bytes.subarray(at, at + 0x8000))
  return btoa(text)
}
