/**
 * Single DOM renderer for MatchView.
 * Hub shell and (later) trainer online shell both call this — no host forks.
*/

import { shouldShowEndMatch } from "./end_match.js";
import { visitScore } from "./match_stats.js";
import { cardText } from "./card_text.js";
import { PHASE, phaseFromView, seatWithOpenVisit } from "./phase.js";
import type { MatchView, RecapReport, VisitDart } from "./types.js";

function esc(s: string): string {
  return s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function ringClass(ring: string): string {
  if (ring === "triple") return "triple";
  if (ring === "double") return "double";
  if (ring === "bull" || ring === "25") return "bull";
  return "";
}

/** What a dart chip says. A bounce-out is a MISS by score and "BO" to the eye — the same word
 *  the trainer's own board uses (lib/score.ts fmtScore), so both players read the same visit.*/
export function dartLabel(d: VisitDart): string {
  return d.bounce ? "BO" : d.score;
}

function dartChips(darts: VisitDart[], opts?: { highlightLast?: boolean }): string {
  let html = "";
  const last = darts.length - 1;
  for (let i = 0; i < 3; i++) {
    const d = darts[i];
    if (d) {
      const hi = opts?.highlightLast && i === last ? " is-last" : "";
      html += `<span class="dart-chip ${ringClass(d.ring)}${hi}" data-dart-i="${i}">${esc(dartLabel(d))}</span>`;
    } else {
      html += `<span class="dart-chip empty">·</span>`;
    }
  }
  return html;
}

/** Verb + sentence for [data-mu='turn-line'] — the tablet's split status (0.9.63) on the
 *  site. Perspective-free; names the player. Empty when done/voided (status line speaks).*/
export function turnSentence(view: MatchView, nowMs: number): string {
  const { phase, dart } = phaseFromView(view);
  if (phase === "over" || phase === "idle") return "";
  const nSeats = Math.max(2, view.players.length);
  if (view.bull && nSeats > 2) return bullSentenceMany(view);
  if (view.bull) {
    // The bull-off before leg 1: one dart each at their own bull — both at
    // the same time, each hidden until both are pulled, then the hub reveals.
    const nm = (s: number) => view.players[s] || `Seat ${s}`;
    const who = view.bull.waitingOn.map(nm);
    const rnd = view.bull.round > 1 ? ` · round ${view.bull.round}` : "";
    const last = view.bull.lastRound;
    const tie = last ? ` · round ${last.round} was ${nm(0)} ${last.darts[0] ?? "—"} · ${nm(1)} ${last.darts[1] ?? "—"} — too close to call` : "";
    // `waitingOn` = seats that still have to throw OR to pull: the pull confirms a dart and
    // the round is decided when both are pulled.
    if (who.length === 2) return `BULL · ${who[0]} and ${who[1]} throw one dart at the bull and pull it — both stay hidden until both are pulled${rnd}${tie}`;
    if (who.length === 1) {
      const thrown = nm(1 - view.bull.waitingOn[0]!);
      return `BULL · ${thrown}’s dart counts (hidden) — waiting for ${who[0]} to throw and pull; both are revealed together${rnd}`;
    }
    return `BULL · deciding who throws first${rnd}`;
  }
  const verb = phase === "ready" && dart != null ? `${PHASE.ready.verb} ${dart}` : PHASE[phase].verb;
  const r = view.bullResult;
  const sum = (a: readonly (number | null | undefined)[]) => a.reduce<number>((t, x) => t + (x || 0), 0);
  const fresh = r && view.status === "live" && sum(view.legs) === 0 && sum(view.dartsThrown) === 0
    && !view.openVisit.some((v) => (v || []).length);
  const reveal = !fresh ? ""
    : nSeats > 2
      ? ` · bull-off: ${roundDarts(view, r)} — ${r.by || view.players[r.starter] || "the winner"} throws first`
      : ` · bull-off: ${view.players[0] || "Seat 0"} ${r.darts[0] ?? "—"} · ${view.players[1] || "Seat 1"} ${r.darts[1] ?? "—"} — ${r.by || view.players[r.starter] || "the winner"} throws first`;
  const holder = view.holderPlayer || (view.holderSeat != null ? `Seat ${view.holderSeat}` : "");
  const cur = view.currentPlayer || "";
  let sentence: string;
  if (phase === "bust") sentence = `${holder} busts — pull to hand over`;
  else if (phase === "won") {
    const legNo = sum(view.legs);
    sentence = `${holder} takes leg ${legNo} — pull to start leg ${legNo + 1}`;
  } else if (phase === "review") {
    sentence = `waiting for ${holder} to pull`;
    if (view.holderSinceTs) {
      const mins = Math.floor((nowMs - Date.parse(view.holderSinceTs)) / 60_000);
      if (mins >= 1) sentence += ` · ${mins} min`;
    }
  } else sentence = `${cur} to throw`;
  // A pull taken back: the turn had moved on and is back with the holder —
  // every surface says the same words, "<name> took their pull back — wait".
  if (view.takenBack && holder && phase !== "bust" && phase !== "won") {
    sentence = `${holder} took their pull back — wait`;
  }
  if (view.waitingTurn) sentence += " · dart detected — waiting for your turn";
  return `${verb} · ${sentence}${reveal}`;
}

/** "ann, bob and cam" — names in seat order, never ranked.*/
function andList(names: string[]): string {
  if (names.length <= 1) return names[0] || "";
  return names.slice(0, -1).join(", ") + " and " + names[names.length - 1];
}

/** A revealed round of a match of more than two seats: every seat's dart, and a seat that did not
 *  throw in that round reads "out of that round" — never "—", which is a dart with no label.*/
function roundDarts(view: MatchView, r: NonNullable<MatchView["bullResult"]> | NonNullable<NonNullable<MatchView["bull"]>["lastRound"]>): string {
  return view.players.map((p, s) => {
    const nm = p || `Seat ${s}`;
    if (r.inRound && r.inRound[s] === false) return `${nm} out of that round`;
    return `${nm} ${r.darts[s] ?? "—"}`;
  }).join(" · ");
}

/** The bull-off turn line for more than two seats: everyone still in it throws
 *  at once, hidden until all are pulled; a seat tied out waits while the others throw again.*/
function bullSentenceMany(view: MatchView): string {
  const bull = view.bull!;
  const nm = (s: number) => view.players[s] || `Seat ${s}`;
  const inPlay = bull.inPlay && bull.inPlay.length ? bull.inPlay : view.players.map((_, s) => s);
  const waiting = bull.waitingOn.filter((s) => inPlay.includes(s));
  const rnd = bull.round > 1 ? ` · round ${bull.round}` : "";
  const out = view.players.map((_, s) => s).filter((s) => !inPlay.includes(s));
  const outNote = out.length ? ` · ${andList(out.map(nm))} ${out.length === 1 ? "is" : "are"} out of the bull-off` : "";
  const last = bull.lastRound;
  const tie = last ? ` · round ${last.round} was ${roundDarts(view, last)} — too close to call` : "";
  let line: string;
  if (waiting.length === inPlay.length) {
    line = `BULL · ${andList(waiting.map(nm))} throw one dart at the bull and pull it — all stay hidden until all are pulled`;
  } else if (waiting.length) {
    const thrown = inPlay.filter((s) => !waiting.includes(s)).map((s) => `${nm(s)}’s`);
    line = `BULL · ${andList(thrown)} ${thrown.length === 1 ? "dart counts" : "darts count"} (hidden) — waiting for ${andList(waiting.map(nm))} to throw and pull; all are revealed together`;
  } else {
    line = `BULL · deciding who throws first`;
  }
  return `${line}${rnd}${outNote}${tie}`;
}

/**
 * What a player is told when the RECORD is broken (hub `integrity: "diverged"`).
 *
 * Deliberately not a connection error: the server answered, it just cannot be trusted to
 * say what the score is. Names the one action that still works, because on a diverged
 * match every write 409s and ending it is the only way out.
*/
export function integrityMessage(view: Pick<MatchView, "integrity" | "divergence">): string {
  if (view.integrity !== "diverged") return "";
  const seq = view.divergence?.seq;
  // `seq` is the JOURNAL ordinal, not a dart number — say so, it is what a
  // bug report needs to point the hub logs at the right row.
  const where = typeof seq === "number" ? ` (record step ${seq})` : "";
  return `Match record broken${where} — the scores no longer add up, so no more darts `
    + `can be recorded. End match to close it.`;
}

/**
 * Paint into a root that contains the match markup contract
 * (`#match-ui-root`). Idempotent full replace of dynamic nodes.
*/
export function renderMatchView(
  root: HTMLElement,
  view: MatchView,
  opts?: { hasToken?: boolean; isCreator?: boolean },
): void {
  const q = (sel: string) => root.querySelector(sel);
  const broken = view.integrity === "diverged";

  const ltw = q("[data-mu='legs-to-win']");
  if (ltw) ltw.textContent = String(view.legsToWin);

  const badge = q("[data-mu='status-badge']");
  if (badge) {
    badge.textContent = broken ? "broken" : view.status;
    (badge as HTMLElement).dataset.status = broken ? "broken" : view.status;
  }

  // Banner + status line say the SAME true thing: this is a record fault, not an outage.
  const integrity = q("[data-mu='integrity']") as HTMLElement | null;
  if (integrity) {
    integrity.hidden = !broken;
    integrity.textContent = broken ? integrityMessage(view) : "";
  }

  const line = q("[data-mu='status-line']");
  if (line) {
    if (broken) {
      line.textContent = integrityMessage(view);
    } else if (view.status === "open" && view.players.length > 2) {
      const n = view.players.filter(Boolean).length;
      line.textContent = n === 0
        ? "Waiting for the players to join."
        : `${n} of ${view.players.length} players in — waiting for the others.`;
    } else if (view.status === "open") {
      const n = view.players.filter(Boolean).length;
      line.textContent =
        n === 0
          ? "Waiting for both players to join."
          : n === 1
            ? "One player in — waiting for the other."
            : "Waiting to go live…";
    } else if (view.status === "live") {
      line.textContent = view.players.length > 2
        ? "Live — throws update for every player here."
        : "Live — throws update for both sides here.";
    } else if (view.status === "done") {
      line.textContent = view.winnerName
        ? `${view.winnerName} wins the match.`
        : "Match finished.";
    } else if (view.status === "voided") {
      line.textContent = "Match voided.";
    } else {
      line.textContent = view.status;
    }
  }

  // No turn on a broken record — "ann to throw" would be a promise the hub will 409.
  const turn = q("[data-mu='turn-line']");
  if (turn) turn.textContent = broken ? "" : turnSentence(view, Date.now());

  let unseen = false;
  for (let seat = 0; seat < Math.max(2, view.players.length); seat++) {
    // A seat past the page's cards (a page drawn before the match had them): add a copy of the
    // card before it, or say plainly that a player is missing — never drop one silently.
    const col = q(`[data-mu-seat='${seat}']`) || (seat >= 2 ? addSeatCard(root, seat, view.players.length) : null);
    if (!col) {
      if (seat >= 2) unseen = true;
      continue;
    }
    const name = view.players[seat] || (view.status === "open" ? "Waiting…" : "—");
    // The card's rows: one rule set for every host that paints this card.
    const ct = cardText(view, seat);
    const nameEl = col.querySelector("[data-mu='player-name']");
    if (nameEl) {
      nameEl.textContent = name;
      if (ct.starter) addSpan(nameEl, "pcard-first", "", true);
    }
    const rem = view.remaining[seat];
    const remEl = col.querySelector("[data-mu='remaining']");
    if (remEl) {
      remEl.textContent =
        rem != null ? String(rem) : view.status === "open" ? String(view.startScore) : "—";
    }
    const legsEl = col.querySelector("[data-mu='legs']");
    if (legsEl) legsEl.textContent = ct.legs;
    // Engine 3-dart average, matching the free board. Empty until the engine has one.
    const avgEl = col.querySelector("[data-mu='avg']");
    if (avgEl) {
      avgEl.textContent = ct.avg;
      if (ct.avg) addSpan(avgEl, "sc-match", ct.avgMatch);
    }
    const roundEl = col.querySelector("[data-mu-round]");
    if (roundEl) roundEl.textContent = ct.round;
    const cardF9 = col.querySelector("[data-mu-f9]");
    if (cardF9) {
      cardF9.textContent = ct.f9;
      if (ct.f9) addSpan(cardF9, "sc-match", ct.f9Match);
    }
    const f9 = (view.first9 || [])[seat] ?? null;
    const f9El = col.querySelector("[data-mu='first9']");
    if (f9El) {
      f9El.textContent = f9 != null ? `F9 ${f9.toFixed(1)}` : "";
    }
    const planEl = col.querySelector("[data-mu='plan']");
    if (planEl) {
      const plan = view.plan || [];
      const showPlan =
        view.status === "live" &&
        !view.isOver &&
        view.currentSeat === seat &&
        plan.length > 0;
      const isSetup = showPlan && view.planKind === "setup";
      planEl.textContent = showPlan
        ? (isSetup ? `setup · ${plan.join(" · ")}` : plan.join(" · "))
        : "";
      planEl.classList?.toggle?.("is-setup", isSetup);
    }
    col.classList.toggle(
      "is-turn",
      view.status === "live" && view.currentSeat === seat && !view.isOver,
    );
    col.classList.toggle(
      "is-waiting",
      view.status === "live" &&
        view.currentSeat != null &&
        view.currentSeat !== seat &&
        !view.isOver,
    );
    const chips = col.querySelector("[data-mu='visit-chips']");
    const darts = view.openVisit[seat] || [];
    if (chips) {
      chips.innerHTML = dartChips(darts, {
        highlightLast: view.status === "live" && darts.length > 0,
      });
    }
    const visitPts = col.querySelector("[data-mu='visit-total']");
    if (visitPts) {
      visitPts.textContent = ct.visit;
    }
  }

  if (unseen && line) line.textContent = (line.textContent || "") + " This page cannot show every player — reload.";

  const log = q("[data-mu='throw-log']");
  const many = view.players.length > 2;
  if (log) {
    if (!view.legsHistory.length) {
      log.innerHTML = `<p class="muted">No throws yet — waiting for boards.</p>`;
    } else {
      let html = "";
      for (const L of [...view.legsHistory].reverse()) {
        if (!L.visits.length) continue;
        html += `<div class="leg-block">`;
        html += `<div class="leg-title">Leg ${L.leg}${
          L.winnerName ? ` · ${esc(L.winnerName)} wins leg` : ""
        }</div>`;
        html += `<div class="visit-row visit-head muted">`;
        html += `<div>Set</div><div></div><div></div><div></div>`;
        html += `</div>`;
        for (const v of [...L.visits].reverse()) {
          const labels = v.darts.map(dartLabel).join(" · ") || "—";
          // A bust scores nothing: say BUST, never the darts' face value.
          const pts = !v.darts.length ? "" : v.busted ? `<span class="bust">BUST</span>` : String(visitScore(v));
          const openMark = v.open ? " (open)" : "";
          const setNo = v.set != null && v.set > 0 ? v.set : 1;
          html += `<div class="visit-row${v.open ? " is-open" : ""}${v.busted ? " is-bust" : ""}">`;
          html += `<div class="muted" data-mu="set">${setNo}</div>`;
          // Home / away is a two-seat word: with more seats the row's name says whose visit it is.
          html += `<div class="muted">${many ? "" : v.seat === 0 ? "H" : "A"}</div>`;
          html += `<div><span class="who">${esc(v.name)}</span> <span class="darts">${esc(
            labels,
          )}${openMark}</span></div>`;
          html += `<div class="sum">${pts}</div>`;
          if (v.afterRemaining != null) {
            html += `<div class="after">→ ${v.afterRemaining} left${v.busted ? " (bust — score stays)" : ""}</div>`;
          }
          html += `</div>`;
        }
        html += `</div>`;
      }
      log.innerHTML = html || `<p class="muted">No throws yet.</p>`;
    }
  }

  // Action strip: show when live and there is something to pull/correct
  const actionCard = q("[data-mu='action-card']");
  if (actionCard) {
    const openSeat = seatWithOpenVisit(view.openVisit);
    const live = view.status === "live" && !view.isOver;
    const botOpen = view.botSeat != null && openSeat === view.botSeat;
    // Pull and Correct both POST, and both 409 `diverged` on a broken record — offering
    // them would be an invitation to a guaranteed error toast.
    const show = live && openSeat != null && !botOpen && !broken;
    (actionCard as HTMLElement).hidden = !show;
    const hint = q("[data-mu='action-hint']");
    if (hint && show && openSeat != null) {
      const who = view.players[openSeat] || `Seat ${openSeat}`;
      const darts = view.openVisit[openSeat];
      const last = darts[darts.length - 1];
      hint.textContent = last
        ? `${who}: ${darts.length} dart(s) up — last ${dartLabel(last)}. Correct or pull.`
        : `${who}: open visit.`;
    }
    const lastScore = q("[data-mu='last-score']") as HTMLInputElement | null;
    if (lastScore && show && openSeat != null) {
      const darts = view.openVisit[openSeat];
      const last = darts[darts.length - 1];
      // Don't stomp user typing mid-edit
      if (document.activeElement !== lastScore && last) {
        lastScore.placeholder = last.score;
      }
    }
  }

  const mid = q("[data-mu='match-id']");
  if (mid) mid.textContent = view.matchId;

  const back = q("[data-mu='room-back']") as HTMLAnchorElement | null;
  if (back && view.roomId) {
    back.setAttribute("href", "/r/" + encodeURIComponent(view.roomId));
    back.textContent = "← Room";
  }

  // End match lives OUTSIDE the action-card so it stays visible with no
  // open visit (stuck live match). Hidden without a seat token or once done.
  const endMatch = q("[data-mu='end-match']") as HTMLElement | null;
  if (endMatch) {
    endMatch.hidden = !shouldShowEndMatch(view, !!opts?.hasToken, !!opts?.isCreator);
  }

  const recapCard = q("[data-mu='recap-card']") as HTMLElement | null;
  const recapBody = q("[data-mu='recap']");
  const recap = view.recap;
  const showRecap = view.status === "done" && !!recap && recap.players.length > 0;
  if (recapCard) recapCard.hidden = !showRecap;
  if (showRecap && recapBody && recap) recapBody.innerHTML = recapHtml(recap);
}

/** A copy of the card before `seat`, for a seat the page has no card for; null where it cannot
 *  be made (no DOM, no card to copy).*/
function addSeatCard(root: HTMLElement, seat: number, nSeats: number): Element | null {
  const prev = root.querySelector(`[data-mu-seat='${seat - 1}']`) as HTMLElement | null;
  const parent = prev?.parentElement;
  if (!prev || !parent || typeof prev.cloneNode !== "function" || typeof parent.appendChild !== "function") return null;
  const card = prev.cloneNode(true) as HTMLElement;
  if (card.dataset) card.dataset.muSeat = String(seat);
  else if (typeof card.setAttribute === "function") card.setAttribute("data-mu-seat", String(seat));
  card.classList?.remove?.("is-turn", "is-waiting");
  parent.appendChild(card);
  if (nSeats === 3) parent.classList?.add?.("match-players-3");
  return card;
}

function recapHtml(recap: RecapReport): string {
  const rows = recap.players
    .map((p) => {
      const avg = p.avg != null ? p.avg.toFixed(1) : "—";
      const f9 = p.first9 != null ? p.first9.toFixed(1) : "—";
      const co = p.checkouts || "—";
      return `<tr>
        <td>${esc(p.display || p.name)}</td>
        <td>${avg}</td>
        <td>${f9}</td>
        <td>${esc(co)}</td>
        <td>${p.n180}</td>
      </tr>`;
    })
    .join("");
  return `<table class="recap-table">
    <thead><tr><th></th><th>Ø</th><th>F9</th><th>Out</th><th>180</th></tr></thead>
    <tbody>${rows}</tbody>
  </table>`;
}

/** A span inside a card row: the dimmer whole-match bracket, or the starter dot (first). Where the
 *  host has no real DOM (tests), the text is appended instead and a dot is left out.*/
function addSpan(el: Element, cls: string, text: string, first = false): void {
  if (!text && !first) return;
  const doc = (globalThis as { document?: Document }).document;
  const canAppend = typeof (el as Element).appendChild === "function" && doc && typeof doc.createElement === "function";
  if (!canAppend) {
    if (text) (el as { textContent: string | null }).textContent = ((el as { textContent: string | null }).textContent || "") + text;
    return;
  }
  const span = doc!.createElement("span");
  span.className = cls;
  if (text) span.textContent = text;
  if (first) {
    span.setAttribute("title", "threw first in this leg");
    span.setAttribute("aria-label", "threw first in this leg");
    el.insertBefore(span, el.firstChild);
  } else {
    el.appendChild(span);
  }
}
