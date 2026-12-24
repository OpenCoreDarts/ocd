// The after-game board card's words and numbers. Its own module,
// imported with .ts paths, so node:test can load it.

/** One card's figures as the board sends them (trainer.stats.recap.board_summary). A board from
 *  before right first time sends only the older ones.*/
export type BoardCardFigures = {
  throws?: number, accepted?: number, acceptance?: number | null, corrected?: number,
  moved?: number, moved_field?: number, early?: boolean,
  darts?: number, right?: number, missed?: number, right_first_time?: number | null,
  /** Placed darts the player turned into a bounce-out: the bounce the board did not see.
   *  Absent from an older board, which counts them inside `moved`.*/
  bounce_missed?: number,
}

export type CardCell = { big: string, small: string }

/** A share with four decimals, cut off and never rounded ("we are in the
 * 99+% range, rounding does not make sense"; one more decimal on detection
 * stats): 299 of 300 right reads 99.6666 %, never 99.6667 or 100; only all right reads 100 %,
 * only none 0 %. */
export function sharePct(x: number | null | undefined): string {
  if (x == null || !Number.isFinite(x)) return '—'
  if (x >= 1) return '100%'
  if (x <= 0) return '0%'
  const t = Math.floor(x * 1000000 + 1e-9) / 10000     // +1e-9: 0.5 * 1000000 must stay 500000
  return Math.min(99.9999, Math.max(0.0001, t)).toFixed(4) + '%'
}

const hasRight = (f: BoardCardFigures): boolean => f.right_first_time !== undefined

/** The card's three cells (the second look's is drawn beside them where the board serves it).*/
export function boardCardCells(tg: BoardCardFigures, ya: BoardCardFigures):
    { game: CardCell, corrected: CardCell, usual: CardCell } {
  const word = (f: BoardCardFigures) => hasRight(f) ? 'right first time' : 'accepted'
  const share = (f: BoardCardFigures) => hasRight(f) ? f.right_first_time : f.acceptance
  const count = (f: BoardCardFigures) => (hasRight(f) ? f.darts : f.throws) || 0
  // the darts the board placed that the player changed: moved by hand, or turned into a bounce-out
  // (a board from before the split counts the bounce inside `moved`)
  const bounced = tg.bounce_missed || 0
  const moved = (tg.moved != null ? tg.moved : (tg.corrected || 0)) + bounced
  let small = 'corrected by you'
  // what failed, each part only when there is one: darts moved
  // to another field (the model), darts the board never placed that a person added, and darts it
  // placed whose bounce-out it did not see (the motion detection)
  if (tg.moved_field) small += ' · ' + tg.moved_field + ' to another field'
  if (tg.missed) small += ' · ' + tg.missed + ' the board missed'
  if (bounced) small += ' · ' + bounced + (bounced === 1 ? ' bounce' : ' bounces') + ' it did not see'
  const n = count(ya)
  return {
    game: { big: sharePct(share(tg)), small: word(tg) + ' · ' + count(tg) + ' darts' },
    corrected: { big: String(moved), small },
    usual: {
      big: (!n || ya.early) ? 'early · ' + n + ' darts' : sharePct(share(ya)),
      small: (n && !ya.early) ? word(ya) + ' · your last ' + n + ' darts' : word(ya) + ' · your darts so far',
    },
  }
}
