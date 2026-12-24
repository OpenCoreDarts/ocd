/**
 * What each row of a score card says (.). One rule set for every host that paints
 * the shared card: the trainer's online card and the hosted match page (* "everything should match to the best version"). Pure: the hosts' adapters fill the view, this says
 * what each row reads, `dom_render` puts it on the page.
*/
import { visitPoints } from "./match_stats.js";
import { visitText } from "./visit_text.js";
import type { MatchView } from "./types.js";

export type CardText = {
  /** "(1)" before the score once any leg is won, on both cards; "" before that.*/
  legs: string;
  /** This visit as "-N", or "BUST"; "" when there is none.*/
  visit: string;
  /** "Rd 6" — this player's own round; "" in a bull-off or once the match is over.*/
  round: string;
  /** This player started the leg: a dot before the name.*/
  starter: boolean;
  /** "Ø 60.0" (this leg), "Ø" when only the match has one yet, "" when neither.*/
  avg: string;
  /** " (64.8)" — the whole match, from leg 2.*/
  avgMatch: string;
  /** "F9 80.0" (this leg, from dart nine), "F9" when only the match has one, "".*/
  f9: string;
  /** " (77.1)" — the whole match's first 9, from leg 2.*/
  f9Match: string;
};

function num(v: unknown): number | null {
  return typeof v === "number" && isFinite(v) && v >= 0 ? v : null;
}

function bracket(v: unknown): string {
  const n = num(v);
  return n === null ? "" : " (" + n.toFixed(1) + ")";
}

export function cardText(view: MatchView, seat: number): CardText {
  const live = view.status === "live" && !view.isOver;
  const inBull = !!view.inBull;
  const anyLeg = view.legs.some((n) => (n || 0) > 0);
  const darts = view.openVisit[seat] || [];
  const pts = darts.length ? visitPoints(darts) : 0;
  const busted = !!(view.openVisitBusted && view.openVisitBusted[seat]);
  const legAvg = num(view.threeDartAvg[seat]);
  const thrown = view.dartsThrown[seat] || 0;
  const avgMatch = bracket(view.matchAvg ? view.matchAvg[seat] : null);
  const legF9 = num(view.legFirst9 ? view.legFirst9[seat] : null);
  const f9Match = bracket(view.matchFirst9 ? view.matchFirst9[seat] : null);
  const rd = num(view.seatRounds ? view.seatRounds[seat] : null);
  return {
    legs: anyLeg ? "(" + String(view.legs[seat] || 0) + ")" : "",
    visit: !darts.length ? "" : visitText(pts, { busted, inBull }),
    round: live && !inBull && rd !== null && rd >= 1 ? "Rd " + rd : "",
    starter: live && !inBull && view.legStarter === seat,
    avg: legAvg !== null && thrown > 0 ? "Ø " + legAvg.toFixed(1) : avgMatch ? "Ø" : "",
    avgMatch: inBull ? "" : avgMatch,
    f9: inBull ? "" : legF9 !== null ? "F9 " + legF9.toFixed(1) : f9Match ? "F9" : "",
    f9Match: inBull ? "" : f9Match,
  };
}
