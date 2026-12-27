/**
 * Live first-9 / per-leg 3-dart averages from MatchView.legsHistory.
 * Label points (same scorer as the visit chips) — recap uses the engine
 * match_report for bust-aware official numbers.
*/

import type { LegHistory, VisitDart, VisitRow } from "./types.js";

export function scorePoints(score: string): number {
  const s = (score || "").toUpperCase();
  if (s === "BULL" || s === "50") return 50;
  if (s === "25") return 25;
  if (s === "MISS" || s === "0") return 0;
  const m = s.match(/^([TDS])?(\d{1,2})$/);
  if (!m) return 0;
  const v = parseInt(m[2]!, 10);
  if (m[1] === "T") return v * 3;
  if (m[1] === "D") return v * 2;
  return v;
}

/** What one dart was worth to its player: nothing before the opening double.*/
export function dartPoints(d: VisitDart): number {
  return d.unopened ? 0 : scorePoints(d.score);
}

export function visitPoints(darts: VisitDart[]): number {
  let n = 0;
  for (const d of darts) n += dartPoints(d);
  return n;
}

/** Double-In: a double or the inner bull opens the player; the outer bull does not.*/
function opens(d: VisitDart): boolean {
  return /^(?:D\d{1,2}|BULL|50)$/i.test(d.score || "");
}

/** Mark the darts in front of the opening double. True once the player is open.*/
export function markUnopened(darts: VisitDart[]): boolean {
  for (const d of darts) {
    if (opens(d)) return true;
    d.unopened = true;
  }
  return false;
}

/** What a visit actually scored: a bust scores nothing, however good the darts were.*/
export function visitScore(v: Pick<VisitRow, "darts" | "busted">): number {
  return v.busted ? 0 : visitPoints(v.darts);
}

function threeDartAvg(points: number, darts: number): number | null {
  if (darts <= 0) return null;
  return Math.round((points / darts) * 3 * 10) / 10;
}

// A busted visit's darts still count as thrown but score 0 — the standard average.
const BUSTED_DART: VisitDart = { score: "MISS", ring: "miss", sector: null };

function scoredDarts(v: VisitRow): VisitDart[] {
  return v.busted ? v.darts.map(() => BUSTED_DART) : v.darts;
}

function seatDarts(history: LegHistory[], seat: number): VisitDart[] {
  const out: VisitDart[] = [];
  for (const L of history) {
    for (const v of L.visits) {
      if (v.seat === seat) out.push(...scoredDarts(v));
    }
  }
  return out;
}

function seatAvg(darts: VisitDart[]): number | null {
  return threeDartAvg(visitPoints(darts), darts.length);
}

const seatList = (n: number) => Array.from({ length: Math.max(2, n) }, (_, s) => s);

/** Each leg's first 9 darts, pooled: darts 1-9 of the MATCH are only the first leg.*/
export function first9(history: LegHistory[], nSeats = 2): (number | null)[] {
  const seat = (s: number) =>
    history.flatMap((L) => seatDarts([L], s).slice(0, 9));
  return seatList(nSeats).map((s) => seatAvg(seat(s)));
}

/** The whole match so far. The engine's own three_dart_avg is the CURRENT leg only.*/
export function matchAvgs(history: LegHistory[], nSeats = 2): (number | null)[] {
  return seatList(nSeats).map((s) => seatAvg(seatDarts(history, s)));
}

export function legAvgs(history: LegHistory[], nSeats = 2): (number | null)[][] {
  return history.map((L) =>
    seatList(nSeats).map((s) => seatAvg(L.visits.filter((v) => v.seat === s).flatMap(scoredDarts))));
}
