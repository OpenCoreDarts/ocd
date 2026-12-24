/**
 * Every player's color in ONE game: the picked color, else the slot default — but never a
 * color another player of the same game already has. An online opponent is not in this
 * board's roster and gets a slot default; seat 0's default is the orange a local player may
 * have picked, and both cards came out the same orange.
 *
 * trainer/colors.py `slot_defaults` is this rule on the board — keep them in step: the LEDs
 * and the scoreboard must agree. Leaf module (no imports) so it is unit-testable.
*/
const norm = (n: string | null | undefined) => (n || '').trim().toLowerCase()
const HEX = /^#[0-9a-fA-F]{6}$/

/** Seat `i`'s colour from the online match (the hub's player_colors), checked: only "#rrggbb"
 *  counts — it is another board's word, and it ends up in a style attribute.*/
function remoteAt(remote: ReadonlyArray<unknown> | null | undefined, i: number): string | null {
  const c = remote && i < remote.length ? remote[i] : null
  return typeof c === 'string' && HEX.test(c) ? c : null
}

/**
 * By seat: the online match's colour (`remoteColors`, another board's pick), else this board's
 * roster pick, else the slot default. Two seats never share a colour: in seat order the first
 * keeps it and a later seat with the same one (without case) takes a default instead.
 * trainer/colors.py `slot_defaults` is this rule; trainer/tests/fixtures/game_colors_cases.json
 * runs both.
*/
export function gameColorsFrom(pickedByName: Record<string, string>, palette: ReadonlyArray<string>,
                               players: ReadonlyArray<string | null | undefined>,
                               remoteColors?: ReadonlyArray<unknown> | null): string[] {
  const chosen = players.map((p, i) => remoteAt(remoteColors, i) || pickedByName[norm(p)] || null)
  const taken = new Set<string>()
  const kept = chosen.map((c) => {
    if (c && !taken.has(c.toLowerCase())) { taken.add(c.toLowerCase()); return c }
    return null
  })
  return kept.map((c, i) => {
    if (c) return c
    let pick = palette[i % palette.length]!
    for (let k = 0; k < palette.length; k++) {
      const cand = palette[(i + k) % palette.length]!
      if (!taken.has(cand)) { pick = cand; break }
    }
    taken.add(pick)
    return pick
  })
}
