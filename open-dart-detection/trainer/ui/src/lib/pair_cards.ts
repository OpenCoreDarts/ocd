/**
 * Party 501 in pairs: one score card per pair. The game's state names the persons (`players`,
 * `current`, `current_player`) and keeps everything that belongs to a score by pair. The cards and
 * the lines about them count cards, so they read the state through `pairCards`: its players are the
 * pairs, "Ann + Dan", and its seats are cards. `current_player` stays the person who throws.
 *
 * Any other state comes back as it is, also one that went through here before.
 */
type State = Record<string, any>

export const pairName = (pair: readonly unknown[]): string => pair.map(String).join(' + ')

const escHtml = (s: unknown): string => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')

/** A pair on its score card: both names, always in the same order. `thrower` stands in full ink, the
 *  partner fainter and the first to be shortened; null = not their turn.*/
export const pairHtml = (pair: readonly string[], thrower: string | null | undefined): string =>
  '<span class="sc-pair">' + pair.map((n, k) => '<span' + (thrower && n !== thrower ? ' class="sc-partner"' : '') + '>'
    + (k ? '+ ' : '') + escHtml(n) + '</span>').join(' ') + '</span>'

export function isPairGame(s: State | null | undefined): boolean {
  return !!s && s.game === 'party501' && Array.isArray(s.teams) && Array.isArray(s.per_team)
}

export function pairCards<T extends State | null | undefined>(s: T): T {
  if (!s || !isPairGame(s)) return s
  const n = s.teams.length
  const card = (seat: unknown) => typeof seat === 'number' ? seat % n : seat
  return {
    ...s, teams: null, pairs: s.teams, players: s.teams.map(pairName), per_player: s.per_team,
    current: card(s.current), ...(s.up_next === undefined ? {} : { up_next: card(s.up_next) }),
    // a card has the colour of the pair's first player
    color_names: s.teams.map((pair: string[]) => pair[0]),
  } as T
}

/** Who a seat's card names: the player, or the pair. */
export function cardNames(s: State | null | undefined): string[] {
  const p = pairCards(s)?.players
  return Array.isArray(p) ? p.map(String) : []
}
