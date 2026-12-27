/** Caller clip URLs (Soundpack v2). Pure, no DOM.
 *
 * A clip is asked for WITHOUT an extension — the board serves whatever audio the voice ships
 * (MP3 for v2 packs, WAV for v1) with its real Content-Type, and Web Audio and <audio> decode it
 * from that. A player's name from a v2 pack is `players/<stem>`: the slash is the route's, the
 * stem is encoded. `legacyClipUrl` is the pre-v2 `<stem>.wav` URL, for a board that predates the
 * extensionless route (the hosted page's bundle can be newer than a rig's trainer).
 * `callouts/<clip>` is a player's own recording: it belongs to no voice.
*/
const PLAYERS = 'players/'
const CALLOUTS = 'callouts/'

function voiceQuery(voice?: string | null): string {
  return voice ? `?v=${encodeURIComponent(voice)}` : ''
}

export function clipUrl(stem: string, voice?: string | null): string {
  const s = String(stem)
  if (s.startsWith(CALLOUTS)) return `/caller/callouts/${encodeURIComponent(s.slice(CALLOUTS.length))}`
  if (s.startsWith(PLAYERS)) {
    return `/caller/clips/players/${encodeURIComponent(s.slice(PLAYERS.length))}${voiceQuery(voice)}`
  }
  return `/caller/clips/${encodeURIComponent(s)}${voiceQuery(voice)}`
}

/** The old URL, or null for a player's name or recording (no older board has either).*/
export function legacyClipUrl(stem: string, voice?: string | null): string | null {
  const s = String(stem)
  if (s.startsWith(PLAYERS) || s.startsWith(CALLOUTS)) return null
  return `/caller/clips/${encodeURIComponent(s)}.wav${voiceQuery(voice)}`
}
