/**
 * Map trainer GameView (online-bound or local match501) → MatchView.
 *
 * Online path: trainer already replays hub journal into local game state and
 * exposes it via /status|/poll as GameView. This adapter is how the *same*
 * match renderer runs on the tablet without a second paint path.
 *
 * Keep mapping defensive — GameState is open-ended by contract.
*/

import { first9 as first9FromHistory, legAvgs as legAvgsFromHistory, markUnopened, visitPoints } from "./match_stats.js";
import { asSeat, toVisitDart } from "./types.js";
import type { LegHistory, MatchView, Seat, VisitDart } from "./types.js";

/** Minimal GameView subset we read (avoids importing the whole trainer types tree).*/
export type TrainerGameViewLike = {
  /** Who threw first in this leg (0 | 1), the trainer's GameView.*/
  leg_starter?: number | null;
  run_id?: string | null;
  mode?: string | null;
  player?: string | null;
  state?: Record<string, unknown> | null;
  scoreboard?: { value: string | number; label: string } | null;
  is_over?: boolean;
  /** Batch-review running total. Local match-board already paints this; remaining
   *  on the online cards must too, or the score sits still until the pull.*/
  preview_state?: Record<string, unknown> | null;
  held?: Array<{
    score?: string;
    ring?: string;
    sector?: number | null;
    confirmed_mm?: { x: number; y: number } | null;
    proposed_mm?: { x: number; y: number } | null;
  }>;
  awaiting_pull?: boolean;
  waiting_turn?: boolean;
  preview_busted?: boolean;
  /** Double-In: how many held darts came before the opening double.*/
  preview_unopened?: number;
  preview_over?: boolean;
  /** Checkout labels for remaining darts this visit (GameView.plan).*/
  plan?: string[];
  /** 'checkout' | 'setup' | null (GameView.plan_kind).*/
  plan_kind?: string | null;
  /** Optional visit log when the host already has one (do not invent a journal).*/
  legsHistory?: LegHistory[];
  /** Online bridge may stamp these on /status.online*/
  online?: {
    bound?: boolean;
    match_id?: string;
    hub_status?: string;
    is_my_turn?: boolean | null;
    slot?: number | null;
    /** Standing visit from the hub journal (computer / opponent throws).*/
    open_visit?: {
      seat?: number | null;
      darts?: Array<{
        score?: string;
        ring?: string;
        sector?: number | null;
        x?: number | null;
        y?: number | null;
        /** A bounce-out: score MISS, shown as BO.*/
        bounce?: boolean;
      }>;
    } | null;
  } | null;
};

function heldToVisit(held: TrainerGameViewLike["held"]): VisitDart[] {
  if (!held || !held.length) return [];
  return held.map((h) => {
    const mm = h.confirmed_mm || h.proposed_mm;
    return toVisitDart({ ...h, x: mm ? mm.x : null, y: mm ? mm.y : null });
  });
}

/**
 * Best-effort MatchView from a trainer envelope.
 * Full legsHistory for remote play should still come from HubPort when available;
 * this covers tablet display of *this* visit + remaining while bound.
*/
export function matchViewFromTrainer(
  v: TrainerGameViewLike,
  opts: {
    matchId?: string;
    status?: string;
    players?: (string | null)[];
    legsToWin?: number;
    lastSeq?: number;
  } = {},
): MatchView {
  const committed = (v.state || {}) as Record<string, unknown>;
  const preview =
    v.preview_state && typeof v.preview_state === "object" ? v.preview_state : null;
  // Same rule as trainer render.ts BATCH: the number on screen is 170 minus the
  // darts already in the board, not the committed remaining that only moves on pull.
  const st = preview ? { ...committed, ...preview } : committed;
  const multi = !!st.multiplayer;
  const per: unknown[] = Array.isArray(st.per_player) ? st.per_player : [];
  // match501 runs MultiPlayer in LEGGED mode, whose state() branch emits neither
  // `multiplayer` nor `per_player` — it publishes flat `remaining`/`legs` arrays.
  // Its `score` key (the CURRENT player's remaining) also satisfies the
  // single-player fallback below, so this must be tested BEFORE that one or every
  // legged match silently renders as a one-player game.
  const leggedRem = st.remaining;
  const legged = Array.isArray(leggedRem) && Array.isArray(st.players);
  // The seat count: the board's own player list (three online), never fewer than 2.
  const n = Array.isArray(st.players) && st.players.length > 2 ? st.players.length : 2;
  const perSeat = <T>(f: (s: number) => T): T[] => Array.from({ length: n }, (_, s) => f(s));

  let players: (string | null)[] = opts.players || perSeat(() => null);
  let remaining: (number | null)[] = perSeat(() => null);
  let legs: number[] = perSeat(() => 0);
  let currentSeat: Seat | null = null;
  /** Seat whose darts are currently on the board — lags `current` at turn change.*/
  let displaySeat: number | null = null;

  const num = (x: unknown): number | null => (typeof x === "number" ? x : null);
  const seatLegs = (): number[] => {
    const L: unknown[] = Array.isArray(st.legs) ? st.legs : [];
    return perSeat((s) => num(L[s]) ?? 0);
  };
  /** Every seat's name from `st.players` (GameState is open-ended: check, don't cast).*/
  const seatNames = (): (string | null)[] => {
    const names: unknown[] = Array.isArray(st.players) ? st.players : [];
    const name = (x: unknown) => (x == null ? null : String(x));
    return perSeat((s) => name(names[s]));
  };
  const scoreOf = (p: unknown): number | null =>
    p && typeof p === "object" ? num((p as Record<string, unknown>).score) : null;

  if (multi && per.length >= 2) {
    // Non-legged MultiPlayer.state shape (per-player sub-games)
    players = seatNames();
    remaining = perSeat((s) => scoreOf(per[s]));
    legs = seatLegs();
    currentSeat = asSeat(st.current, n);
  } else if (legged) {
    // MultiPlayer.state legged branch — the shape match501 actually emits
    players = seatNames();
    const R = leggedRem as unknown[];
    remaining = perSeat((s) => num(R[s]));
    legs = seatLegs();
    currentSeat = asSeat(st.current, n);
    displaySeat = num(st.display_current);
  } else if (typeof st.score === "number") {
    // single-player x01 fallback
    players = [v.player ?? null, null];
    remaining = [st.score as number, null];
  }

  const online = v.online;
  const matchId =
    opts.matchId || online?.match_id || v.run_id || "local";
  const status =
    opts.status ||
    online?.hub_status ||
    (v.is_over ? "done" : "live");

  const open = heldToVisit(v.held);
  // The board says how many of its held darts came before the opening double.
  open.slice(0, v.preview_unopened || 0).forEach((d) => { d.unopened = true; });
  const openVisit: VisitDart[][] = perSeat(() => [] as VisitDart[]);
  // Held darts belong to whoever THREW them, which is display_current while
  // their darts still stand — not the seat whose turn it now is.
  const heldSeatRaw = displaySeat ?? currentSeat;
  const heldSeat = asSeat(heldSeatRaw, n);
  if (heldSeat != null) {
    openVisit[heldSeat] = open;
  } else {
    openVisit[0] = open;
  }
  const ov = v.online && v.online.open_visit;
  if (!open.length && ov && ov.darts && ov.darts.length) {
    const seat = asSeat(ov.seat, n) ?? 0;
    openVisit[seat] = ov.darts.map((d) =>
      toVisitDart({
        ...d,
        x: typeof d.x === "number" ? d.x : null,
        y: typeof d.y === "number" ? d.y : null,
      }),
    );
    // The score already includes these darts: still closed, or opened by one of them when
    // everything the player has scored came from its double on.
    const needs = Array.isArray(st.needs_double_in) ? st.needs_double_in[seat] : null;
    if (typeof needs === "boolean") {
      const marked = openVisit[seat].map((d) => ({ ...d }));
      markUnopened(marked);
      const scored = num(st.start) !== null && remaining[seat] != null ? num(st.start)! - remaining[seat]! : null;
      if (needs || scored === visitPoints(marked)) openVisit[seat] = marked;
    }
  }

  const history: LegHistory[] = Array.isArray(v.legsHistory) ? v.legsHistory : [];

  const winner = asSeat(
    typeof st.winner === "number"
      ? st.winner
      : typeof st.winner === "string"
        ? players.indexOf(st.winner)
        : null,
    n,
  );

  return {
    matchId: String(matchId),
    status,
    // The trainer plays its own game from live objects — there is no journal to diverge
    // from, so the record question does not arise here (is a hub-side marker).
    integrity: "ok",
    legsToWin: opts.legsToWin ?? (typeof st.legs_to_win === "number" ? st.legs_to_win : 2),
    startScore: typeof st.start === "number" ? st.start : 501,
    doubleOut: st.double_out !== false,
    players,
    remaining,
    legs,
    currentSeat,
    currentPlayer:
      currentSeat != null && players[currentSeat] ? players[currentSeat] : v.player ?? null,
    threeDartAvg: perSeat((s) => num(Array.isArray(st.three_dart_avg) ? (st.three_dart_avg as unknown[])[s] : null)),
    dartsThrown: perSeat((s) => num(Array.isArray(st.darts) ? (st.darts as unknown[])[s] : null) ?? 0),
    displayCurrentSeat: displaySeat ?? num(st.display_current),
    displayCurrentPlayer:
      typeof st.display_current_player === "string" ? st.display_current_player : null,
    holderSeat: open.length > 0 || !!v.awaiting_pull ? heldSeat : null,
    holderPlayer: open.length > 0 || !!v.awaiting_pull
      ? (heldSeat != null ? players[heldSeat] ?? null : null) : null,
    holderSinceTs: null,
    waitingTurn: !!v.waiting_turn,
    lastVisitBusted: !!v.preview_busted,
    legJustWon: !!v.preview_over && !v.is_over,
    isOver: !!v.is_over,
    winnerSeat: winner,
    winnerName: winner != null ? players[winner] || `Seat ${winner}` : null,
    scoreboard: v.scoreboard ?? null,
    openVisit,
    legsHistory: history,
    lastSeq: opts.lastSeq ?? 0,
    creatorNpub: null,
    roomId: null,
    plan: Array.isArray(v.plan) ? v.plan.map(String) : [],
    ...(v.plan_kind === "setup" ? { planKind: "setup" as const } : {}),
    first9: first9FromHistory(history, n),
    legAvgs: legAvgsFromHistory(history, n),
    // Score-card rows (.), from the board's own engine.
    seatRounds: trainerSeatRounds(st, n),
    legStarter: num(v.leg_starter),
    legFirst9: pair(st.first9, n),
    matchAvg: Array.isArray(st.match_avg) ? pair(st.match_avg, n) : null,
    matchFirst9: Array.isArray(st.match_first9) ? pair(st.match_first9, n) : null,
    inBull: st.game === "bulloff",
    source: "trainer",
  };
}

/** One number (or null) per seat — `n` of them.*/
function pair(v: unknown, n = 2): (number | null)[] {
  const a = Array.isArray(v) ? v : [];
  const one = (x: unknown): number | null => (typeof x === "number" && isFinite(x) ? x : null);
  return Array.from({ length: n }, (_, s) => one(a[s]));
}

/** Each card's own round: the board's `seat_rounds` (0.10.26), else the shared leg round.*/
function trainerSeatRounds(st: Record<string, unknown>, n = 2): (number | null)[] {
  if (Array.isArray(st.seat_rounds)) return pair(st.seat_rounds, n);
  const d = pair(st.darts, n);
  if (d.some((x) => x === null)) return d.map(() => null);
  const r = Math.floor(Math.min(...(d as number[])) / 3) + 1;
  return d.map(() => r);
}
