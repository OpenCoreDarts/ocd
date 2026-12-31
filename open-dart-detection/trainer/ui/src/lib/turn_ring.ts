/**
 * The frame round the score of whoever throws: the opposite of the player's colour on the colour
 * wheel, so it stands out from the card itself whatever colour that is. Leaf module (no imports).
*/
const HEX = /^#[0-9a-fA-F]{6}$/
const DARK_PANEL = 0.0106                     // the luminance the frame has to show on
const MIN_CONTRAST = 3
const MIN_CHROMA = 0.12                       // below this a colour is a grey: it has no opposite

const luminance = (rgb: number[]): number => rgb
  .map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
  .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i]!, 0)

/** The frame's colour for a player's colour; '' for white, grey and what is no colour: the page's
 *  own turn colour stands there.*/
export function turnRing(hex: string | null | undefined): string {
  if (!hex || !HEX.test(hex)) return ''
  const own = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
  const hi = Math.max(...own), lo = Math.min(...own)
  if (hi - lo < MIN_CHROMA) return ''
  // Full saturation: the strongest channel becomes 0 and the weakest 1.
  let ring = own.map((v) => (hi - v) / (hi - lo))
  // A dark hue (blue, purple) gets lighter until the panel shows it.
  while ((luminance(ring) + 0.05) / (DARK_PANEL + 0.05) < MIN_CONTRAST) ring = ring.map((v) => v + (1 - v) * 0.05)
  return '#' + ring.map((v) => Math.round(v * 255).toString(16).padStart(2, '0')).join('')
}

/** The style of a score card: its fill, its ink and its frame when it is this player's turn.*/
export function cardPaint(fill: string, ink: string, colour: string = fill): string {
  const ring = turnRing(colour)
  return 'background:' + fill + ';color:' + ink + (ring ? ';--turn-c:' + ring : '')
}
