import { pairCards } from './pair_cards.ts'

/** Display names for game modes. Shared: main renders the mode tiles and the
 *  setup title from these, the leaderboard renders its rail and crumb. */
export const LABELS={count_up:"Count-Up",around_the_clock:"Around the Clock",bobs_27:"Bob's 27",bobs_27_reach:"Bob's 27 · furthest, then points",shanghai:"Shanghai",shanghai_hit:"Shanghai! (fewest darts)",x01:"X01",x01_170:"170",x01_301:"301",x01_701:"701",x01_170_so:"170 · straight-out",x01_301_so:"301 · straight-out",x01_501_so:"501 · straight-out",x01_701_so:"701 · straight-out",x01_finish:"Highest Finish",hs3:"High Score 3",treble20:"Treble 20",treble20_until:"Treble 20 · until",group_builder:"Group Builder",jdc:"JDC Challenge",checkout:"Checkout 121",finishing50:"Finishing 50",match501:"501 H2H",around_the_world:"Around the World",checkout_routes:"Checkout Routes",bermuda:"Bermuda Triangle",cricket:"Cricket",cricket_noscore:"Cricket · no score",party501:"Party 501",gotcha:"Gotcha",killer:"Killer",killer_claim:"Killer · weak-hand claim",tictactoe:"Tic-Tac-Toe",golf:"Golf",pin_sniper:"Closest to the Pin",beat_score:"Beat the Score",scram:"Scram"};
export const BOARD_LABELS={x01:"501 · double-out", x01_180:"180s"};

/** One-line descriptions shared by Trainer mode tiles and Play shelves.*/
export const MODE_DESC: Record<string, string> = {
  count_up: "highest total",
  around_the_clock: "1→20 · advance on hit · any or doubles",
  bobs_27: "doubles trainer",
  shanghai: "S+D+T of a number",
  x01: "170/301/501/701 · double out or straight out",
  hs3: "best 3-dart visit",
  treble20: "T20 accuracy test · 30 darts",
  treble20_until: "T20 until you've hit it N times · fewest darts",
  group_builder: "tightest grouping",
  jdc: "3-part skill test + tier",
  checkout: "progressive finishing",
  finishing50: "checkout ladder · +10 on a finish, −1 on a miss",
  match501: "2-player match + Elo",
  around_the_world: "1→20 · 3 darts each · S=1 D=2 T=3",
  checkout_routes: "doubles finishing routes (D20·D10·D5 …) or your own",
  bermuda: "hit the target or LOSE HALF your score",
  cricket: "close 20–15 + bull (or Random / Hidden) · score, no-score, or cut-throat",
  cricket_noscore: "close 20–15 + bull · first to close wins",
  party501: "170 to 701 free-for-all or in pairs · no player limit · own rules per player",
  party_tournament: "4–16 players · everybody alone, or doubles with changing partners · one winner",
  gotcha: "count up · exact finish · land on their score to reset them",
  killer: "hit your double to arm · knock out rivals' lives · last standing",
  tictactoe: "3×3 board numbers · S/D/T marks · first 3-in-a-row",
  golf: "9/18 holes · last dart counts · lowest strokes wins",
  pin_sniper: "1 dart each at the pin · closest to it wins the round",
  beat_score: "beat the last visit or lose a life · last one standing",
  scram: "one side closes numbers, the other scores on them · then swap",
};

const CRICKET_V: Record<string, string> = {
  score: 'score', noscore: 'no-score', cutthroat: 'cut-throat',
};
const CLOCK_V: Record<string, string> = {
  any: 'any ring', doubles: 'doubles', triples: 'triples',
};

function outWord(out: unknown): string {
  if (out === 'straight' || out === 'so' || out === false) return 'straight-out';
  return 'double-out';
}

function x01Start(st: Record<string, any> | null | undefined, fallback: number | null): number | null {
  const s = pairCards(st);
  if (s && s.start != null && s.start !== '') return Number(s.start);
  const p0 = s && Array.isArray(s.per_player) ? s.per_player[0] : null;
  if (p0 && p0.start != null) return Number(p0.start);
  return fallback;
}

function x01Outs(st: Record<string, any> | null | undefined): string[] {
  const s = pairCards(st);
  if (s && Array.isArray(s.per_player) && s.per_player.length) {
    const outs = s.per_player.map((p: any) => p && p.out).filter(Boolean);
    return [...new Set(outs.map(String))];
  }
  if (s && s.out != null && s.out !== '') return [String(s.out)];
  return [];
}

/**
 * Player-facing name of the game that was just played — mode PLUS the setup
 * variant (501 vs 301, double-out vs straight-out, cricket scoring, clock
 * doubles, T20-until-N, …). The recap title used to say only "Game over".
*/
export function playedLabel(mode?: string | null, s?: Record<string, any> | null): string {
  const m = (s && s.game) || mode || '';
  if (m === 'party501') return LABELS.party501;
  if (m === 'x01' || m === 'match501') {
    const startN = x01Start(s, m === 'match501' ? 501 : null);
    const outs = x01Outs(s);
    const mixed = outs.length > 1;
    const outL = mixed ? 'mixed out' : outWord(outs[0]);
    const startL = startN != null ? String(startN) : 'X01';
    if (m === 'match501') {
      const bits = [startL + ' H2H'];
      if (s && s.legs_to_win != null) bits.push('first to ' + s.legs_to_win);
      bits.push(outL);
      if (s && s.ranked === true) bits.push('ranked');
      else if (s && s.ranked === false) bits.push('friendly');
      return bits.join(' · ');
    }
    return startN != null ? (startL + ' · ' + outL) : (LABELS.x01);
  }
  if (m === 'cricket' || m === 'cricket_noscore') {
    const v = (s && s.variant)
      || (s && s.scoring === false ? 'noscore' : null)
      || (m === 'cricket_noscore' ? 'noscore' : 'score');
    let label = 'Cricket · ' + (CRICKET_V[String(v)] || String(v));
    const tm = s && s.targets_mode;
    if (tm === 'random') label += ' · random';
    else if (tm === 'hidden') label += ' · hidden';
    return label;
  }
  if (m === 'around_the_clock') {
    const v = (s && s.variant) || 'any';
    return 'Around the Clock · ' + (CLOCK_V[String(v)] || String(v));
  }
  if (m === 'treble20') {
    const t = s && s.target != null ? Number(s.target) : 20;
    return 'Treble ' + t;
  }
  if (m === 'treble20_until') {
    const t = s && s.target != null ? Number(s.target) : 20;
    const g = s && s.goal;
    return g != null ? ('Treble ' + t + ' · until ' + g) : (t === 20 ? LABELS.treble20_until : 'Treble ' + t + ' · until');
  }
  if (m === 'group_builder') {
    const t = s && s.target != null ? Number(s.target) : 20;
    return t !== 20 ? ('Group Builder · ' + t) : LABELS.group_builder;
  }
  if (m === 'checkout_routes') {
    const r = s && s.rounds;      // 3 is the leaderboard's count; any other is said (v63)
    return ((s && s.custom) ? 'Checkout Routes · custom' : LABELS.checkout_routes)
      + (r != null && Number(r) !== 3 ? ' · ' + r + ' round' + (Number(r) === 1 ? '' : 's') : '');
  }
  if (m === 'count_up') {
    const r = s && s.rounds;
    return r != null ? ('Count-Up · ' + r + ' round' + (Number(r) === 1 ? '' : 's')) : LABELS.count_up;
  }
  if (m === 'golf') {
    const h = s && s.holes;
    return h != null ? ('Golf · ' + h + ' hole' + (Number(h) === 1 ? '' : 's')) : LABELS.golf;
  }
  if (m === 'beat_score') {
    const l = s && s.max_lives;
    return l != null ? ('Beat the Score · ' + l + ' lives') : LABELS.beat_score;
  }
  if (m === 'scram') {
    const t = s && s.target_label;
    return t ? ('Scram · ' + t) : LABELS.scram;
  }
  if (m === 'pin_sniper') {
    const r = s && s.rounds;
    return r != null
      ? ('Closest to the Pin · ' + r + ' round' + (Number(r) === 1 ? '' : 's'))
      : LABELS.pin_sniper;
  }
  if (m === 'bulloff' || (s && (s.mode === 'bulloff_nearest' || s.mode === 'bulloff_official'))) {
    const kind = (s && s.mode === 'bulloff_nearest') ? 'nearest dart'
      : (s && s.mode === 'bulloff_closest') ? 'closest dart' : 'official (zones)';
    return 'Bull-off · ' + kind;
  }
  if (m === 'killer_claim') return LABELS.killer_claim;
  return BOARD_LABELS[m] || LABELS[m] || m || 'Game';
}

/** "1 game", "12 games" — the count with its noun.*/
export function gamesLabel(n: number): string {
  return n + (Number(n) === 1 ? ' game' : ' games');
}

/** Who won a finished game: "Ann wins", or "Ann and Cat share the win" when players needed the
 *  same number of darts. '' when nobody is named (a solo game, a draw).*/
export function winText(s: Record<string, any> | null | undefined): string {
  const all: string[] = s && Array.isArray(s.winners) ? s.winners.map(String) : [];
  if (all.length > 1) return namesText(all) + ' share the win';
  return s && s.winner ? s.winner + ' wins' : '';
}

/** A finished match's legs behind its winner's name: theirs first, whichever seat they had.*/
export const wonLegs = (legs: unknown): string =>
  (Array.isArray(legs) ? legs.map(Number) : [0, 0]).sort((a, b) => b - a).join('–')

export function namesText(all: string[]): string {
  return all.length > 1 ? all.slice(0, -1).join(', ') + ' and ' + all[all.length - 1] : (all[0] || '');
}

export function ordinal(n: number): string {
  const teen = n % 100 > 10 && n % 100 < 14;
  return n + ((!teen && ['th', 'st', 'nd', 'rd'][n % 10]) || 'th');
}

/** "1st place", "2nd place", "4th place".*/
export function placeLabel(n: number): string {
  return ordinal(n) + ' place';
}

/** The figure behind a name in a ranking: what the finisher needed, or the points a 301/501
 *  player had left. Whoever left the game ranks last whatever their points, so that is said too.*/
export function rankFigure(r: { metric?: unknown; left?: unknown; sits_out?: unknown }): string {
  return typeof r.left === 'number' ? r.left + ' left' + (r.sits_out ? ', sat out' : '') : String(r.metric ?? '');
}

/** What was played in a Party 501: the rules everybody had, or that each player had their own.*/
function partyRules(s: Record<string, any>): string {
  const each = (s.per_player || []) as { start?: number; out?: string; double_in?: boolean }[]
  const one = new Set(each.map((p) => [p.start, p.out, !!p.double_in].join())).size === 1
  if (!one) return 'own rules per player'
  return [each[0].start, each[0].double_in ? 'double in' : '', outWord(each[0].out)].filter(Boolean).join(' · ')
    + (Array.isArray(s.teams) ? ' · in pairs' : '')
}

/**
 * The recap card's two heading lines, as plain text. The game is named ONCE, on the line
 * under the title (stood there twice).
 * The title says who won, or "Game over" when a solo game has no winner to name.
*/
export function recapHeading(mode?: string | null, s?: Record<string, any> | null): { title: string; sub: string } {
  const st = pairCards(s) || {};
  const played = playedLabel(mode, st);
  // 2v2 Teams: name both partners of the winning side.
  if (Array.isArray(st.teams) && st.teams.length === 2) {
    const side = (st.winner_team != null && Number.isInteger(Number(st.winner_team)))
      ? st.teams[Number(st.winner_team)]
      : null;
    const who = (Array.isArray(side) && side.length >= 2)
      ? (String(side[0]) + ' + ' + String(side[1]))
      : String(st.winner || '');
    if (st.game === 'match501' || (Array.isArray(st.legs) && st.legs_to_win != null)) {
      return { title: '🏆 ' + who + ' wins ' + wonLegs(st.legs) + '!', sub: played };
    }
    return { title: '🏆 ' + who + ' wins!', sub: played };
  }
  if (st.game === 'match501') {
    return { title: '🏆 ' + (st.winner || '') + ' wins ' + wonLegs(st.legs) + '!', sub: played };
  }
  if (st.multiplayer) {
    const pod = st.standings || [];
    return { title: '🏆 ' + (winText(st) || ((pod[0] || {}).player || '') + ' wins') + '!',
      sub: st.game === 'party501' ? played + ' · ' + partyRules(st) : played };
  }
  return { title: 'Game over', sub: played };
}

/** "501 · double-out · first to 2 legs" — what an online match IS, for both players at the
 *  bull-off and in-game (the player who joined could not tell what game
 *  had been started). The hub's match settings win (they exist before the board's game does,
 *  during the bull-off); the board's own game state answers on the LAN page. Unknown = ''.*/
export function matchSettingsLine(
  s: Record<string, any> | null | undefined,
  hub: { cfg?: Record<string, any> | null } | null | undefined,
): string {
  const cfg = (hub && hub.cfg) || null
  const legsRaw = cfg && cfg.legs_to_win != null ? cfg.legs_to_win : (s ? s.legs_to_win : null)
  const legs = legsRaw == null || legsRaw === '' ? null : Number(legsRaw)
  if (legs == null || !Number.isFinite(legs)) return ''
  const start = cfg && cfg.start != null ? Number(cfg.start) : (x01Start(s, 501) ?? 501)
  const out = cfg && cfg.double_out != null
    ? outWord(cfg.double_out ? 'double' : 'straight')
    : outWord(x01Outs(s)[0])
  const src = cfg || s
  const doubleIn = !!(src && src.double_in === true)
  const warmup = !!(src && src.warmup === true)
  let line = start + ' · ' + out + ' · first to ' + legs + (legs === 1 ? ' leg' : ' legs')
  if (doubleIn) line = start + ' · double-in · ' + out + ' · first to ' + legs + (legs === 1 ? ' leg' : ' legs')
  if (warmup) line += ' · warm-up'
  return line
}

/** The status line while the others play for the places behind the winner: who has just won or
 *  taken a place, what is played for now, and in which of its rounds. '' in any other game.
 *  Short on purpose: the cell has three lines on a narrow tablet.*/
function placeMsg(s: Record<string, any>): string {
  const p = s.playing_for as { place: number; round: number; rounds: number; pull?: boolean
    decided?: { place: number; players: string[] }[] } | undefined
  if (!p) return ''
  const now = placeLabel(p.place)
  if (p.round > 1) return `Playing for ${now}, round ${p.round} of ${p.rounds}`
  const news = (p.decided || []).map((d) => d.place === 1
    ? winText({ winner: d.players[0], winners: d.players })
    : namesText(d.players) + (d.players.length > 1 ? ' are ' : ' is ') + ordinal(d.place)).join(', ')
  if (p.round === 1) return `${news} — now for ${now}, round 1 of ${p.rounds}`
  return p.pull ? `${news} — pull the darts, then ${now}`
    : `${news} — ${s.current_player} still throws, then ${now}`
}

/** Human-readable status line during an active casual catch-up round (when someone has already
 *  checked out and remaining players throw their equalizing visit), and while places are played
 *  for. Returns '' outside both.*/
export function catchUpMsg(state: Record<string, any> | null | undefined): string {
  const s = pairCards(state)
  if (!s || s.is_over) return ''
  if (!s.catch_up_by) return placeMsg(s)
  const cu = s.catch_up_by as { player?: string; darts?: number; chance?: boolean }
  const who = String(cu.player || '')
  const fin = typeof cu.darts === 'number' ? cu.darts : null
  const cur = String(s.current_player || '')
  if (!who) return ''
  const idx = typeof s.current === 'number' ? s.current : -1
  if (!cur || cur === who || (s.pairs && s.players[idx] === who)) {
    return fin != null
      ? `${who} checked out (${fin} darts) — pull darts for catch-up round`
      : `${who} checked out — pull darts for catch-up round`
  }
  // `counted`: a turn that was skipped, bust or pulled early counts as three darts
  const darts = Array.isArray(s.counted) ? s.counted : s.darts
  const curDarts = (Array.isArray(darts) && idx >= 0 && typeof darts[idx] === 'number')
    ? Number(darts[idx]) : null
  if ((s.game === 'x01' || s.game === 'party501') && fin != null && curDarts != null) {
    const toTie = fin - curDarts
    const toBeat = Math.min(toTie - 1, 3)      // one visit is left, whatever the count allows
    // nothing to gain on this finish any more, or nothing left to finish with: only say who throws
    if (s.game === 'party501' && (toTie < 1 || cu.chance === false)) {
      return `${who} finished (${fin}) — ${cur} still throws this round`
    }
    const win = s.playing_for ? 'be ' + ordinal(s.playing_for.place) : 'win'
    if (toTie > 3) return `${who} finished (${fin}) — ${cur} can ${win} in ≤${toBeat}`
    if (toBeat >= 2) return `${who} finished (${fin}) — ${cur} can ${win} in ≤${toBeat} or tie in ${toTie}`
    if (toBeat === 1) return `${who} finished (${fin}) — ${cur} can ${win} in 1 or tie in 2`
    if (toTie === 1) return `${who} finished (${fin}) — ${cur} can tie in 1 dart`
    return `Catch-up round · ${who} won (${fin} darts) — ${cur} plays out final visit`
  }
  return `Catch-up round · ${who} finished — ${cur}’s final visit`
}
