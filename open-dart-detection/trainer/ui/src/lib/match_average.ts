/** The match-average line on one player's stats. Empty when the answer cannot be shown. */

function whole(n: unknown): n is number {
  return typeof n === 'number' && Number.isInteger(n) && Number.isFinite(n) && n >= 0
}

function tenth(avg_x100: number): string {
  const tenths = Math.floor((avg_x100 + 5) / 10)
  const wholePart = Math.floor(tenths / 10)
  const frac = tenths % 10
  return String(wholePart) + '.' + String(frac)
}

export function matchAverageLine(row: unknown): string {
  if (row == null || typeof row !== 'object') return ''
  const held = row as Record<string, unknown>
  const avg = held.avg_x100
  const legs = held.legs
  const minLegs = held.min_legs
  const ranked = held.ranked
  if (!whole(avg) || !whole(legs) || !whole(minLegs)) return ''
  if (legs < 1 || minLegs < 1) return ''
  if (ranked !== true && ranked !== false) return ''
  const figure = tenth(avg)
  if (ranked) return '501 match average ' + figure + ' · last ' + String(legs) + ' legs'
  return '501 match average ' + figure + ' so far · ' + String(legs) + ' of ' + String(minLegs) + ' legs'
}
