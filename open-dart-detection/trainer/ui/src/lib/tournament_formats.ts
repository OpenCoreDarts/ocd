/** What a tournament format is, for every page that asks. A leaf: imports nothing. */

/** The formats where people come and go, and the players a match takes. */
const POOLS: Record<string, number> = { open_pool: 2, open_doubles: 4 }
export const isPoolFormat = (format: unknown): boolean => String(format) in POOLS
export const playersNeeded = (format: unknown): number => POOLS[String(format)] || 2
export const isDoubles = (format: unknown): boolean => format === 'open_doubles'

export const pairName = (one: string, two?: string | null): string => two ? one + ' + ' + two : one
/** A match on the board, whose names stand in the order they throw: two players, or two pairs. */
export const throwersLine = (names: string[] | null | undefined): string => names?.length === 4
  ? pairName(names[0], names[2]) + ' vs ' + pairName(names[1], names[3])
  : (names?.[0] || '?') + ' vs ' + (names?.[1] || '?')
