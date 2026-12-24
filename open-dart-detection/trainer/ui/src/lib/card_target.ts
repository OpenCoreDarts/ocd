/**
 * The number a player is on, for their score card.
 *
 * Only for games where each player moves to the next number on their OWN hits — Around the Clock:
 * the players are on different numbers and the board highlights only the thrower's, so a card
 * that does not say it leaves "at which number is the opponent?" unanswered. Games where every
 * player throws at the round's number (Around the World, Shanghai, Bob's 27, Bermuda, Golf) keep
 * it on the board alone: a row per card would only repeat it.
 *
 * null = this game has no target row; otherwise the row's text, on every card, waiting or
 * throwing, so no card changes height on a turn ("done" once that player has cleared the last).
*/
const OWN_TARGET_GAMES = new Set(['around_the_clock'])

export interface CardTargetState {
  game?: string
  target?: number | string | null
  variant?: string | null
  is_over?: boolean
}

export function cardTarget(ps: CardTargetState | null | undefined): string | null {
  if (!ps || !ps.game || !OWN_TARGET_GAMES.has(ps.game)) return null
  if (ps.is_over || ps.target === null || ps.target === undefined || ps.target === '') return 'done'
  if (ps.target === 'Bull') return 'on Bull'
  const ring = ps.variant === 'doubles' ? 'D' : ps.variant === 'triples' ? 'T' : ''
  return 'on ' + ring + String(ps.target)
}
