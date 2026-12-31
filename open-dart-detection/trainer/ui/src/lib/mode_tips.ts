/** Quick info for a game tile: one or two sentences, shown when a tile is
 *  held. It says more than the tile's own subtitle (MODE_DESC) and less than the Rules pane
 *  (panes/help.ts) — the `?` beside the tile still opens those. Pure.*/
export const MODE_TIP: Record<string, string> = {
  count_up: 'Eight visits, every dart adds its value. Aim for T20 or the bull; no target, no bust.',
  around_the_clock: 'Hit 1 to 20, then the bull, in order; you only move on with a hit. Fewest darts wins.',
  bobs_27: 'Start on 27 and work D1 to D20, then the bull: a hit adds the double, three misses take it away. Below zero ends the game.',
  shanghai: 'Round 1 aims at 1, round 2 at 2, up to 7. A single, double and treble of the number in one visit wins on the spot.',
  x01: 'Count down from 501 (or 170, 301, 701) to exactly zero and finish on a double. Going past zero busts the visit.',
  match501: 'A 501 match against one opponent, first to the chosen legs. The result moves both Elo ratings.',
  hs3: 'Nine visits at the scoring zone; your best single visit is the score. A quick test of scoring power.',
  treble20: 'Thirty darts at the treble 20; the score is how many you hit. Re-run it to track your accuracy.',
  treble20_until: 'Throw at the treble 20 until you have hit it N times. The fewer darts, the better.',
  group_builder: 'Five visits at the 20; the cameras measure how tight your three darts land. Your best spread, in millimetres, is the score.',
  jdc: 'Three parts: Shanghai 10 to 15, every double once, Shanghai 15 to 20. The total earns a colour tier.',
  checkout: 'Take out 41 on a double with three darts; each finish raises the next checkout by one.',
  finishing50: 'Start on 50 with three darts to finish on a double: a checkout adds 10, a miss takes 1. Climb as high as you can.',
  checkout_routes: 'One visit per route, one dart at each double in order (D20·D10·D5 …). Every double you hit adds its value.',
  around_the_world: 'Three darts at each number from 1 to 20, then the bull, then move on, hit or miss. Single 1, double 2, treble 3.',
  bermuda: 'Thirteen rounds, one target each. Miss it with all three darts and your total is cut in half.',
  cricket: 'Close 20 to 15 and the bull with three marks each. Once closed, a number scores for you while a rival still has it open.',
  cricket_noscore: 'Close 20 to 15 and the bull with three marks each. Marks only: the first to close all seven wins.',
  party501: 'Any number of players on one board, each with their own start from 170 to 701, Double in and Double out, or up to five pairs who share a score; a turn can be skipped, anybody can sit out for a while, and somebody new can still join. After the first finish the others still get their turn of that round and the fewest darts win; if you like, the rest play on for 2nd and 3rd place.',
  party_tournament: 'An evening on one board: whoever is free plays, in any order, and at the end the best of the table play for the win. Also as doubles with changing partners, as two groups with finals for every place, or as a cup.',
  gotcha: 'Count up to exactly 301 or 501. Land on a rival\'s score and they go back to zero.',
  killer: 'Hit the double of your own number to become a Killer, then take lives with your rivals\' doubles. Last player standing wins.',
  killer_claim: 'Killer, but each number is claimed with one dart from your weaker hand first.',
  tictactoe: 'A 3×3 grid of board numbers: three marks on a number claim its square. Three squares in a row win.',
  golf: 'Hole 1 aims at 1, hole 2 at 2, and so on; your last dart on a hole is its strokes. A double is a hole in one; lowest total wins.',
  pin_sniper: 'Each round picks a pin; everyone throws one dart at it. The closest dart takes the round.',
  beat_score: 'Score more than the last visit, or lose a life; beat it and you set the new bar. Last player standing wins.',
  scram: 'One side closes numbers with a hit while the other scores on the open ones; then the roles swap. Higher score after both halves wins.',
}

/** The quick info of a mode, or '' when there is none (the tile then carries no tip).*/
export function modeTip(mode: string): string {
  return MODE_TIP[mode] || ''
}

/** The footer every game tile's quick info carries: the full rules are one tap away.*/
export const RULES_FOOT = 'Tap ? for full rules'
