// THE player-facing phase language — status-bar verb + colour token + edge glow.
// Moved verbatim from trainer/ui/src/lib/phase.ts (match-page parity):
// the trainer imports it back through @ocd/matchview, the hub page paints from the same table.

// The room LED ring's phase map, in intent, not in input — // green throw, yellow pull, red bust, idle off. Keep the colours speaking the same
// language. Do not generate both from one JSON.

// Sentences stay out: they are contextual prose (reviewHint), not per-phase constants.
import type { MatchView, Seat } from "./types.js";

export const PHASE_NAMES = [
  "idle", "ready", "pulled", "visit", "review", "busy", "bust", "won", "over",
] as const;
export type Phase = typeof PHASE_NAMES[number];

export type PhaseSpec = {
  verb: string;
  token: string;          // status-bar border + ready-dot
  glow: string | null;    // null = no edge glow
  hold?: true;            // don't repaint the glow (busy holds the prior colour, like the LED)
};

export const PHASE: Record<Phase, PhaseSpec> = {
  idle:   { verb: "—",       token: "line",            glow: null },
  ready:  { verb: "THROW",   token: "ok-text",         glow: "ok-text" },
  pulled: { verb: "THROW 1", token: "ok-text",         glow: "ok-text" },
  // visit: bar is sky (a distinct "pull" cue from throw-green); glow is yellow
  // to match the LED visit_full colour. Not a typo — do not unify without a
  // decision that the bar should follow the ring.
  visit:  { verb: "PULL",    token: "info-text",       glow: "warn-text" },
  review: { verb: "OK?",     token: "warn-text",       glow: "warn-text" },
  busy:   { verb: "WAIT",    token: "warn-text",       glow: null, hold: true },
  bust:   { verb: "BUST",    token: "danger-text",     glow: "danger-text" },
  won:    { verb: "LEG",     token: "tournament-text", glow: "tournament-text" },
  over:   { verb: "OVER",    token: "tournament-text", glow: "tournament-text" },
};

const KEYS = new Set<string>(PHASE_NAMES);

/** Which seat currently has open (un-pulled) darts, if any.*/
export function seatWithOpenVisit(
  openVisit: readonly { readonly length: number }[],
): Seat | null {
  const i = openVisit.findIndex((v) => !!v && v.length > 0);
  return i >= 0 ? i : null;
}

export function lookupPhase(state: string): PhaseSpec | undefined {
  return KEYS.has(state) ? PHASE[state as Phase] : undefined;
}

/**
 * The match's phase from the shared view — perspective-free (whose darts stand, not whose
 * browser this is). Mirrors trainer/ui/src/app/render.ts's batch-mode chain:
 * over → won → bust → review (darts standing, visit full OR cur already moved on) → ready N.
 * `holderSeat` is the seat whose darts are in the board (hub: journal holder; trainer:
 * display_current while held darts exist). Never rescored here.
*/
export function phaseFromView(view: MatchView): { phase: Phase; dart: number | null } {
  if (view.status === "voided") return { phase: "over", dart: null };
  if (view.isOver || view.status === "done") return { phase: "over", dart: null };
  if (view.status !== "live") return { phase: "idle", dart: null };
  const holder = view.holderSeat;
  if (holder != null && holder >= 0 && holder < view.players.length) {
    if (view.lastVisitBusted) return { phase: "bust", dart: null };
    if (view.legJustWon) return { phase: "won", dart: null };
    const standing = view.openVisit[holder]?.length ?? 0;
    if (holder !== view.currentSeat || standing >= 3 || standing === 0)
      return { phase: "review", dart: null };
    return { phase: "ready", dart: standing + 1 };
  }
  return { phase: "ready", dart: 1 };
}
