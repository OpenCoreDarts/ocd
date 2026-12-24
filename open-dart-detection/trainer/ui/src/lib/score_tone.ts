/**
 * Checkout / Finishing 50 paint the big remaining number green on a
 * checkout and red when this visit cannot finish. The game sends `scoreboard.tone`;
 * this only maps that token onto ink classes. Pure — no DOM.
 */

export const SCORE_TONE_OK = 'text-ok-text'
export const SCORE_TONE_DANGER = 'text-danger-text'

export type ScoreTone = 'ok' | 'danger'

export function scoreboardTone(sb: { tone?: string | null } | null | undefined): ScoreTone | null {
  const t = sb && sb.tone
  if (t === 'ok' || t === 'danger') return t
  return null
}

/** Tailwind ink class for the tone, or '' when the number stays the default score colour. */
export function scoreboardToneClass(sb: { tone?: string | null } | null | undefined): string {
  const t = scoreboardTone(sb)
  if (t === 'ok') return SCORE_TONE_OK
  if (t === 'danger') return SCORE_TONE_DANGER
  return ''
}
