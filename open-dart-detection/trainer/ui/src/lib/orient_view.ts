/**
 * Find the 20: what the page says about one camera, and where a tap in its picture points.
 *
 * Leaf module (lib/ rule): data in, words and numbers out. The board suggests where the 20 is from two things
 * that know nothing of each other: the numbers printed around the board, and the last calibration a player
 * confirmed. The page says which of them it was, and when they differ. The player always confirms.
*/

/** One camera's suggestion (POST /calibrate/orientation/autodetect). `before`: last time's turn, where it differs.*/
export type Suggestion = { k: number, from?: 'both' | 'numbers' | 'before', sure?: boolean, before?: number }

export type OrientStatus = {
  tone: '' | 'ok' | 'warn'
  line: string
  note: string
  /** The turn the board read, while the player's differs from it.*/
  back: number | null
}

const UNREAD = 'The numbers could not be read this time.'

/** The status cell for a camera that now stands at turn `k`.*/
export function orientStatus(s: Suggestion | undefined, k: number): OrientStatus {
  if (!s) {
    return { tone: '', line: 'Tap the 20 in the picture', note: 'The board could not find it by itself this time.', back: null }
  }
  const ask = 'Is the 20 at the top?'
  if (s.from === 'before') {
    return { tone: '', line: ask, back: null,
      note: (s.k === k ? 'It was there at your last calibration. ' : 'You turned it. ') + UNREAD }
  }
  if (s.k !== k) {
    return { tone: 'warn', line: 'The numbers say something else', back: s.k,
      note: 'The board read the 20 in another place. Look for the printed 20: is it really at the top now?' }
  }
  if (s.before !== undefined) {
    return { tone: 'warn', line: ask, back: null,
      note: 'The numbers say so, but it was somewhere else at your last calibration. '
        + 'That is fine if you turned the board or this camera since then.' }
  }
  return { tone: 'ok', line: '✓ The board found the 20', back: null,
    note: s.from === 'both' ? 'The numbers around the board and your last calibration say the same.'
      : 'It read the numbers around the board.' }
}

/** A tap at x, y in a square picture of the board (side `size`): how many fields clockwise from the top it lies.
 *  null = in the middle, where no field can be told from the next.*/
export function tappedFields(x: number, y: number, size: number): number | null {
  const dx = x - size / 2, dy = y - size / 2
  if (Math.hypot(dx, dy) < size * 0.1) return null
  return (Math.round(Math.atan2(dx, -dy) * 180 / Math.PI / 18) + 20) % 20
}
