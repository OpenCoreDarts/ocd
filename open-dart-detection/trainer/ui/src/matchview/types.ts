/**
 * Host-agnostic match view model.
 *
 * Both HubPort and TrainerPort map their wire formats into this shape.
 * The renderer and interaction handlers must not branch on host kind —
 * only MatchPort methods differ.
*/

// `string & {}` keeps the literal members in autocomplete (a bare `| string`
// collapses the union to string); the set stays open — hosts may add statuses.
export type MatchStatus = "open" | "live" | "done" | "voided" | (string & {});

/** A seat of a 501 match: 0 .. nSeats-1 (two seats, or three online).*/
export type Seat = number;

/** Narrow a wire seat number to a Seat of a match of `nSeats` (default 2); anything else
 *  (null, a seat past the last one, 1.5, "0") is null — never clamped.*/
export function asSeat(n: unknown, nSeats = 2): Seat | null {
  return typeof n === "number" && Number.isInteger(n) && n >= 0 && n < nSeats ? n : null;
}

/**
 * Is the match RECORD trustworthy? (hub `integrity`)
 *
 * Orthogonal to `status`: a diverged match is still "live", it just cannot be scored
 * from any more. The hub answers reads 200 with this marker instead of failing them, so
 * a broken record must never be painted as a connection problem — and End match, the one
 * exit, must stay reachable.
*/
export type MatchIntegrity = "ok" | "diverged" | (string & {});

/** Why the hub says a journal no longer reproduces its own snapshots.*/
export type DivergenceReport = {
  /** Journal seq of the throw whose stored snapshot replay cannot reach.*/
  seq: number | null;
  /** What the journal stored on that row.*/
  expected: { cur?: number; legs?: number[]; remaining?: number[] } | null;
  /** What today's rules code produces replaying up to it.*/
  actual: { cur?: number; legs?: number[]; remaining?: number[] } | null;
  /** Rules code running on the hub right now.*/
  engine?: { trainer?: string; games?: string } | null;
  /** Rules code stamped on match_started (null for a pre-stamp journal).*/
  match_engine?: { trainer?: string; games?: string } | null;
};

/** A board that joined declaring rule code other than the match's.*/
export type EngineMismatch = {
  seat: number | null;
  declared: { trainer?: string; games?: string } | null;
  expected: { trainer?: string; games?: string } | null;
  seq?: number | null;
};

/** One dart in an open or completed visit.*/
export type VisitDart = {
  score: string;
  ring: string;
  sector: number | null;
  x?: number | null;
  y?: number | null;
  /** The dart hit and fell out: scores as the miss it is, shown as BO.*/
  bounce?: boolean;
  /** Double-In: thrown before the player's opening double, so it scored nothing.*/
  unopened?: boolean;
};

/** One wire dart (hub journal row, trainer held dart, online open visit) as a VisitDart.*/
export function toVisitDart(d: {
  score?: string | null;
  ring?: string | null;
  bounce?: boolean | null;
  sector?: number | null;
  x?: number | null;
  y?: number | null;
}): VisitDart {
  const out: VisitDart = { score: d.score || "?", ring: d.ring || "single", sector: d.sector ?? null, x: d.x, y: d.y };
  if (d.bounce) out.bounce = true;
  return out;
}

/** One completed or open visit (up to visit_cap darts).*/
export type VisitRow = {
  leg: number;
  /** Hub journal `set` (always 1 until sets exist).*/
  set: number;
  seat: number;
  name: string;
  darts: VisitDart[];
  /** Remaining for this seat after the visit (if known).*/
  afterRemaining: number | null;
  open: boolean;
  /** The visit busted: its darts score nothing (hub journal `busted`).*/
  busted?: boolean;
};

export type LegHistory = {
  leg: number;
  visits: VisitRow[];
  winnerName: string | null;
};

/**
 * Everything the shared match UI needs to paint one frame.
 * Deliberately smaller than trainer GameView (no calib/fps/outbox).
*/
export type MatchView = {
  /** Score-card rows (.). Optional: a host that cannot say
   *  leaves the row empty. Filled by the trainer adapter from the board's own engine and by the
   *  hub adapter from the journal.*/
  seatRounds?: (number | null)[];
  legStarter?: number | null;
  legFirst9?: (number | null)[];
  matchAvg?: (number | null)[] | null;
  matchFirst9?: (number | null)[] | null;
  openVisitBusted?: boolean[];
  inBull?: boolean;
  matchId: string;
  status: MatchStatus;
  /** Trust in the RECORD, not the connection. "diverged" ⇒ paint the broken state and
   *  keep End match reachable; every write on the match will 409. Hosts that cannot
   *  report it (trainer) always say "ok".*/
  integrity: MatchIntegrity;
  /** Detail behind `integrity === "diverged"`, for the page and for a bug report.*/
  divergence?: DivergenceReport | null;
  /** Boards that joined on other rule code — read this first if the record breaks.*/
  engineMismatch?: EngineMismatch[];
  legsToWin: number;
  startScore: number;
  doubleOut: boolean;
  /** One per seat — its length is the match's seat count.*/
  players: (string | null)[];
  /** null while status === open and no snapshot yet*/
  remaining: (number | null)[];
  legs: number[];
  currentSeat: Seat | null;
  currentPlayer: string | null;
  /** Engine 3-dart averages per seat (never recomputed client-side).*/
  threeDartAvg: (number | null)[];
  /** Darts thrown per seat (engine count).*/
  dartsThrown: number[];
  /** "Darts still on the board" thrower — may differ from currentSeat mid-takeout.*/
  displayCurrentSeat: number | null;
  displayCurrentPlayer: string | null;
  /** Seat whose darts are physically in the board (hub: journal holder since the last
   *  visit_pull; trainer: display_current while held darts exist). null = board empty.*/
  holderSeat: Seat | null;
  holderPlayer: string | null;
  /** ISO ts of the last throw_committed of the standing visit (hub) — "waiting · N min".*/
  holderSinceTs: string | null;
  /** The holder took their pull back and has not pulled again: their visit is open AGAIN.*/
  takenBack?: boolean;
  /** Pulls taken back per seat in this match.*/
  rewinds?: number[];
  /** Board saw a dart while it was not its turn (lane packet match.board).*/
  waitingTurn: boolean;
  /** The standing visit busted (engine fact, cleared by the pull).*/
  lastVisitBusted: boolean;
  /** The standing visit won a leg (journal leg_won with no visit_pull since).*/
  legJustWon: boolean;
  isOver: boolean;
  winnerSeat: Seat | null;
  winnerName: string | null;
  scoreboard: { value: string | number; label: string } | null;
  /** Open (or last open) visit chips per seat*/
  openVisit: VisitDart[][];
  legsHistory: LegHistory[];
  lastSeq: number;
  creatorNpub: string | null;
  /** Hub room this match lives in.*/
  roomId?: string | null;
  playerNpubs?: (string | null)[];
  seats?: (SeatBoard | null)[];
  /** The seat the match service plays itself, or null/absent. Hub source only.*/
  botSeat?: number | null;
  /** Each seat's picked colour from the hub (`#rrggbb` or null), seat order.*/
  playerColors?: (string | null)[] | null;
  /** Engine checkout suggestion for the current thrower (hub `plan`).*/
  plan: string[];
  /** 'setup' when `plan` leaves for the next visit rather than finishing this one (bogey / miss).*/
  planKind?: "checkout" | "setup" | null;
  /** 3-dart avg of this seat's first 9 darts (journal-derived).*/
  first9: (number | null)[];
  /** 3-dart avg per leg for each seat.*/
  legAvgs: (number | null)[][];
  recap?: RecapReport | null;
  /** The bull-off before leg 1 (hub `phase: "bull"`): who has thrown. Both
   *  throw at once and the hub hides each dart until both are in; `lastRound` is the reveal
   *  of a tied round (labels per seat).*/
  bull?: {
    round: number;
    waitingOn: Seat[];
    rethrowReason: string | null;
    /** More than two seats: the seats still in the bull-off (all in round 1; the tied ones after a
     *  re-throw). Absent for two seats. A seat not in it is OUT of the bull-off.*/
    inPlay?: Seat[];
    lastRound?: BullRound | null;
    /** A seat's standing dart (score + distance from the centre) once EVERY other seat still in
     *  the bull-off has pulled (hub `bull.shown`). Absent until then. Display data, never read
     *  by dom_render.*/
    shown?: Partial<Record<Seat, { score: string | null; mm: number | null }>>;
  } | null;
  /** The reveal once the bull-off decided leg 1: the darts and who starts.*/
  bullResult?: (BullRound & { starter: Seat; by: string | null }) | null;
  /** Opaque host hint (e.g. "hub" | "trainer") for debug only — not for render branches.*/
  source: "hub" | "trainer";
};

/** A revealed bull-off round: one label per seat. More than two seats also say which seats threw
 *  in that round (`inRound`): a seat that did not was OUT of it — never an empty or voided dart.
 *  Two seats carry no `inRound`, and a null label reads "—" as it always has.*/
export type BullRound = {
  round: number;
  darts: (string | null)[];
  /** Distance of each seat's dart from the centre in mm (one decimal), null for a hand-entered
   *  score. Present only when the hub sent it.*/
  mm?: (number | null)[];
  inRound?: boolean[];
  reason?: string | null;
};

export type RecapPlayer = {
  name: string;
  display: string;
  avg: number | null;
  first9: number | null;
  leg_avgs: (number | null)[];
  checkout_pct: number | null;
  checkouts: string;
  high_finish: number | null;
  fastest_leg: number | null;
  n180: number;
  n140: number;
  n100: number;
  high_visit: number | null;
};

export type RecapReport = {
  legs?: unknown;
  ranked?: boolean;
  duration_s?: number | null;
  players: RecapPlayer[];
};

export type CorrectPayload = {
  score: string;
  ring: string;
  sector?: number | null;
  x?: number | null;
  y?: number | null;
  /** Hub seat token when using HubPort; ignored by trainer session.*/
  token?: string;
};

/**
 * One already-scored dart submitted by a board agent. Same fields as a
 * correction (the hub validates both through `_validate_throw_fields`), kept
 * as its own name so call sites read as throw vs. amend.
*/
export type ThrowPayload = CorrectPayload;

export type JoinPayload = {
  token: string;
  name: string;
};

/** Raw hub journal event (subset we care about).*/
export type HubJournalEvent = {
  type: string;
  seq?: number;
  entrant?: number;
  leg?: number;
  set?: number;
  score?: string;
  ring?: string;
  sector?: number | null;
  x?: number | null;
  y?: number | null;
  /** 0-based dart in the open visit; omitted = last throw (replay.effective_throws).*/
  visit_idx?: number;
  /** `visit_rewound` only: throws the taken-back pull had flushed (the hub writes 0).*/
  n_voided?: number;
  after?: {
    cur?: number;
    legs?: number[];
    remaining?: number[];
  };
  /** Hub's bust verdict for the standing visit (throw rows; restamped on corrections).*/
  busted?: boolean;
  winner_name?: string;
  winner_entrant?: number;
  players?: string[];
  [key: string]: unknown;
};

/** Seated board as the match page addresses it.*/
export type SeatBoard = {
  rig_id: string;
  board_identity: string;
  caps: string[];
};

/** GET /api/matches/<id>/state body.*/
export type HubStateResponse = {
  match_id: string;
  status: string;
  /** "ok" | "diverged". Absent on a hub older than the marker — read as "ok".*/
  integrity?: string;
  divergence?: DivergenceReport | null;
  engine_mismatch?: EngineMismatch[];
  players?: (string | null)[];
  cfg?: {
    /** The match's seat count (absent = 2).*/
    n_seats?: number;
    start?: number;
    legs_to_win?: number;
    double_out?: boolean;
    /** Double-In: scoring opens on a double or the inner bull (absent = off).*/
    double_in?: boolean;
    leg_starter?: number;
  };
  snapshot?: {
    cur?: number;
    legs?: number[];
    remaining?: number[];
  } | null;
  /** Engine MultiPlayer.state() — served for live/done; parity source.*/
  state?: {
    three_dart_avg?: (number | null)[];
    darts?: number[];
    display_current?: number | null;
    display_current_player?: string | null;
    [key: string]: unknown;
  } | null;
  current_player?: string | null;
  holder?: number | null;
  holder_player?: string | null;
  holder_since_ts?: string | null;
  /** The seat whose pull can still be taken back, and take-backs per seat.*/
  rewind_open?: number | null;
  rewinds?: number[];
  last_visit_busted?: boolean;
  leg_just_won?: boolean;
  is_over?: boolean;
  winner?: number | string | null;
  scoreboard?: { value: string | number; label: string } | null;
  last_seq?: number;
  creator_npub?: string | null;
  room_id?: string | null;
  /** The seat the match service plays itself, or absent.*/
  bot_seat?: number | null;
  /** Engine checkout suggestion for the current thrower.*/
  plan?: string[];
  /** 'setup' when `plan` is a leave for the next visit rather than a finish this visit.*/
  plan_kind?: string | null;
  recap?: RecapReport | null;
  /** Each seat's picked colour (`#rrggbb` or null), seat order.*/
  player_colors?: (string | null)[] | null;
  /** Seat identities (Phase 1). Missing / null column → treat as [null, null].*/
  player_npubs?: (string | null)[];
  /** Per-seat board addressing for the hosted page's realtime RPC. Token never included.*/
  seats?: (SeatBoard | null)[];
  events?: HubJournalEvent[];
};
