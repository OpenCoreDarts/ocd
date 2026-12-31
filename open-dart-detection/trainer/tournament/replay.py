from __future__ import annotations

from trainer.games.base import Throw
from trainer.games.registry import make_game


class UnsupportedMode(Exception):
    """The journal's game mode has no replay here — fail closed, never replay it as 501."""

    def __init__(self, mode):
        super().__init__("no replay for game mode %r" % (mode,))
        self.mode = mode


DEFAULT_MODE = "match501"     # a cfg without `mode` predates the stamp


def mode_of(cfg: dict) -> str:
    return str((cfg or {}).get("mode") or "").strip() or DEFAULT_MODE


def _new_match501(cfg, players):
    # Wire form uses legs_to_win; make_game accepts it (registry.match501_legs_to_win).
    # start and double_out: one value, or a list with each player's own.
    start = cfg.get("start", 501)
    return make_game("match501", {"players": list(players),
                                  "legs_to_win": int(cfg["legs_to_win"]),
                                  "start": ([int(v) for v in start]
                                            if isinstance(start, (list, tuple)) else int(start)),
                                  # doubles: two pairs, one score each
                                  **({"teams": cfg["teams"]} if cfg.get("teams") else {}),
                                  "double_out": cfg.get("double_out", True),
                                  "double_in": bool(cfg.get("double_in", False)),
                                  "ranked": False,
                                  "leg_starter": int(cfg.get("leg_starter", 0) or 0)})


# mode → builder(cfg, players). One entry until Cricket brings its own snapshot.
_MODES = {"match501": _new_match501}


def new_game(cfg: dict, players: list):
    mode = mode_of(cfg)
    build = _MODES.get(mode)
    if build is None:
        raise UnsupportedMode(mode)
    return build(cfg, players)


class ReplayDivergence(Exception):
    def __init__(self, seq, expected, got):
        super().__init__("replay diverged at seq %s: journal says %s, game code says %s"
                         % (seq, expected, got))
        self.seq, self.expected, self.got = seq, expected, got


def apply_rewinds(match_events):
    """Fold `visit_rewound {n_voided}` facts (the takeout-undo, /visit/resume) into the event
    stream BEFORE any other processing. Live semantics: the undo restores the pre-takeout
    snapshot, erasing everything the takeout produced — its flush-commits AND its
    visit_ended/visit_pull turn machinery. Mirror that by walking backward from the fact:
    erase trailing visit_ended/visit_pull, erase throw_committed while counting down n_voided,
    stop at the n-th throw (earlier boundary events belong to intact visits and stay).
    n_voided == 0 (a takeout that flushed nothing) erases only the trailing boundary events.
    A leg_won/match_won in the walk path stops the erase — the live guard (check_rewind)
    refuses those rewinds, so hitting one here means a hand-edited or legacy journal; the
    leftover mismatch then surfaces as ReplayDivergence, which is the honest outcome.
    Idempotent: the facts are consumed, a second pass finds none.

    Field bug: this fact type didn't exist, the player used takeout-undo during
    a tournament match, and replay honestly diverged — blocking resume until the match was
    voided. The journal must hear about every operation that rewrites committed history."""
    out = []
    for e in match_events:
        if e.get("type") != "visit_rewound":
            out.append(e)
            continue
        n = int(e.get("n_voided", 1))
        i = len(out) - 1
        while i >= 0:
            t = out[i].get("type")
            if t in ("visit_ended", "visit_pull"):
                out.pop(i)
                i -= 1
                continue
            if t == "throw_committed" and n > 0:
                out.pop(i)
                i -= 1
                n -= 1
                if n == 0:
                    break
                continue
            break
    return out


def _amend_pos(out, visit_start, visit_idx):
    """Index in `out` (throws only) for a correction/void. None visit_idx = last throw."""
    if not out:
        return None
    if visit_idx is None:
        return len(out) - 1
    try:
        vi = int(visit_idx)
    except (TypeError, ValueError):
        return len(out) - 1
    pos = visit_start + vi
    if visit_start <= pos < len(out):
        return pos
    return None


def _insert_pos(out, visit_start, visit_idx):
    """Slot in `out` a `throw_committed` carrying `visit_idx` belongs at. None = append.

    the trainer recovers a dart the monitor missed with `/review/add idx=N`, which
        INSERTS at local slot N (a dart 1 found after darts 2 and 3 were detected). The hub
        journal is append-only, so the dart arrives at the tail carrying the slot it belongs
        in; the fold puts it back. Without it the hub's visit reads [T20, T20, D12] while the
        board says [D12, T20, T20] — a different visit whenever order matters (bust, checkout),
        and every later index-addressed correction/void then points at the wrong dart.

        Backward compatible on purpose: no `visit_idx` (every journal written before),
        a non-integer, a negative, or a position at/past the tail all mean "append" — which is
        exactly what the old code did unconditionally, so old journals replay identically.
        Keep in step with the hosted match view's insert position.
    """
    if visit_idx is None:
        return None
    try:
        vi = int(visit_idx)
    except (TypeError, ValueError):
        return None
    if vi < 0:
        return None
    pos = visit_start + vi
    if pos >= len(out):          # at or past the visit's tail: the append it already was
        return None
    return pos


def _place_after_on_visit_last(out, visit_start, after, from_pos=None):
    """Put `after` on the last throw of the current visit; null the afters of
    the darts from the amended slot (`from_pos`) up to it.

    A correction/void's remaining is the visit AFTER replaying every surviving
    dart. Storing it on an earlier dart (or leaving later darts' pre-edit
    snapshots) makes replay_match diverge. Darts BEFORE the amended slot are
    untouched by the edit — their snapshots stay, and stay verified: nulling
    the whole visit switched divergence detection off for every earlier dart
    of every corrected visit. Keep in step with
    the hosted match view's placement after the last dart of a visit.
    """
    last = len(out) - 1
    if last < visit_start:
        return
    start = visit_start if from_pos is None else max(visit_start, int(from_pos))
    for i in range(start, last):
        nxt = dict(out[i])
        nxt["after"] = None
        out[i] = nxt
    last_row = dict(out[last])
    last_row["after"] = after
    out[last] = last_row


def effective_throws(match_events):
    """The visit as THROWN: corrections merged, voids removed, late darts re-inserted.

    Rows carry `_origin` (the journal ordinal of the `throw_committed` they came from)
    and `_visit` (which visit segment they belong to — the counter `throw_plan` walks
    the journal with). The returned order is NOT the journal's: a row with
    `visit_idx` lands at its slot, so callers that replay must consume `throw_plan`,
    not an `_origin`-keyed dict.
    """
    match_events = apply_rewinds(match_events)
    out, idx = [], -1
    visit_start, visit = 0, 0
    for e in match_events:
        t = e.get("type")
        if t == "throw_committed":
            idx += 1
            row = dict(e)
            row["_origin"] = idx
            row["_visit"] = visit
            pos = _insert_pos(out, visit_start, e.get("visit_idx"))
            if pos is None:
                out.append(row)
            else:
                # An insert invalidates the snapshots of every dart AFTER it exactly the
                # way a correction does — reuse that machinery. The row's own `after` is
                # the whole visit's, so it rides to the visit's last dart; the darts
                # BEFORE the slot are untouched by the insert and stay verified.
                aft = row.get("after")
                out.insert(pos, row)
                _place_after_on_visit_last(out, visit_start, aft, pos)
        elif t == "throw_corrected":
            pos = _amend_pos(out, visit_start, e.get("visit_idx"))
            if pos is None:
                continue
            merged = dict(out[pos])
            merged.update({k: e[k] for k in ("score", "sector", "ring", "x", "y") if k in e})
            out[pos] = merged
            if "after" in e:
                _place_after_on_visit_last(out, visit_start, e["after"], pos)
        elif t == "throw_voided":
            pos = _amend_pos(out, visit_start, e.get("visit_idx"))
            if pos is not None:
                out.pop(pos)
                if "after" in e:
                    _place_after_on_visit_last(out, visit_start, e["after"], pos)
        elif t in ("visit_pull", "visit_ended", "match_started"):
            visit_start = len(out)
            visit += 1
    return out


def throw_plan(match_events):
    """Journal throw-ordinal -> the effective row to apply at that step (None = skip).

    Replaces the old `{row["_origin"]: row for row in effective_throws(..)}`: with
    inserts the journal's order of a visit is no longer the order it was thrown in, so
    the rows must be handed out in EFFECTIVE order. Within a visit the k-th journal
    `throw_committed` gets the k-th surviving dart, and any leftover journal steps get
    None (a void shortens the visit, it never lengthens it).

    Identical to the old map whenever nothing was inserted: a visit is applied as one
    contiguous block (replay ignores every non-game row between its darts), so which
    step a surviving row rides on cannot change the game state or the snapshot it is
    checked against — only the ORDER can, and that is what this preserves.
    """
    match_events = apply_rewinds(match_events)
    by_visit = {}
    for row in effective_throws(match_events):
        by_visit.setdefault(row.get("_visit", 0), []).append(row)
    plan, idx, visit = {}, -1, 0
    for e in match_events:
        t = e.get("type")
        if t == "throw_committed":
            idx += 1
            q = by_visit.get(visit)
            plan[idx] = q.pop(0) if q else None
        elif t in ("visit_pull", "visit_ended", "match_started"):
            visit += 1
    return plan


def _snapshot(g):
    return {"cur": g.cur, "legs": list(g.legs), "remaining": [s.score for s in g.games]}


def replay_match(cfg, players, match_events, on_throw=None):
    """Rebuild the match from its journal. `on_throw(row, ctx, game_events, visit)` — when
    given — sees every applied dart with its PRE-apply throw_context and the events the
    engine returned, exactly what a local commit stamps (journal_streams uses it)."""
    g = new_game(cfg, players)
    # rewinds must be applied to BOTH walks from the same cleaned list, or the origin
    # indices desync between the effective view and the structural walk below
    match_events = apply_rewinds(match_events)
    surviving = throw_plan(match_events)
    idx = -1
    visit = 1                     # the hub's round_idx convention (recap_from_journal)
    for e in match_events:
        t = e.get("type")
        if t == "starter_resolved":
            # Decider re-roll / bulloff handover: force who throws next. Applied even mid-match
            # (after a level match point) so resume matches the live re-decision.
            pick = int(e["starter"])
            if cfg.get("teams"):
                g._set_leg_opener(pick)      # the opener moves on over four seats from here
                continue
            g.leg_starter = pick
            g.cur = pick
            continue
        if t == "throw_committed":
            idx += 1
            row = surviving.get(idx)
            if row is None:
                continue
            ctx = (dict(g.throw_context() or {})
                   if on_throw is not None and hasattr(g, "throw_context") else None)
            gev = g.apply_throw(Throw(row["score"], row.get("sector"), row["ring"],
                                      row.get("x"), row.get("y")))
            if on_throw is not None:
                on_throw(row, ctx, gev, visit)
            aft = row.get("after")
            if aft is not None:
                got = _snapshot(g)
                if got != aft:
                    raise ReplayDivergence(row.get("seq"), aft, got)
        elif t == "visit_ended":
            g.commit_visit_end()
            visit += 1
        elif t == "visit_pull":
            g.new_visit()
            visit += 1
    return g


def journal_streams(cfg, players, match_events, skip_seats=()) -> dict:
    """Per-player throw streams of a hub match, shaped like stats.db `throws` rows — the
    post-match recap of an ONLINE match is built from these, not from stats.db.

    Each board used to recap from its OWN records (its darts in full, the
    opponent's only as far as it had seen them), so the two players read different
    averages for the same match. The journal is the one record both boards share; same
    journal in, same numbers out. The fields mirror the hub's own recap streams
    (hub/recap_from_journal._streams: round_idx from 1, +1 per visit boundary;
    dart_in_visit from darts_left; bust also from a busted score_update) so the board's
    numbers equal ocdarts.com's. Rows never enter stats.db — that keeps only this
    board's own darts. Returns {player display name: [row, ...]} in throw order."""
    from trainer.session import context_outcome
    names = list(players)
    skip = set(int(s) for s in skip_seats)
    out = {n: [] for i, n in enumerate(names) if i not in skip}

    def _on(row, ctx, gev, visit):
        seat = row.get("entrant")
        seat = 0 if seat is None else int(seat)
        if seat in skip or not (0 <= seat < len(names)):
            return
        c = dict(ctx or {})
        darts_left = int(c.get("darts_left") or 3)
        c.setdefault("thrower", names[seat])
        c.update(context_outcome(gev or []))
        c["bust"] = bool(c.get("bust")) or any(
            getattr(e, "type", "") == "score_update" and (e.payload or {}).get("busted")
            for e in (gev or []))
        c["leg_won"] = bool(c.get("leg_won"))
        c["remote"] = True
        out[names[seat]].append({
            "score": row.get("score"), "sector": row.get("sector"), "ring": row.get("ring"),
            "x_mm": row.get("x"), "y_mm": row.get("y"), "round_idx": int(visit),
            "dart_in_visit": max(1, 3 - darts_left + 1),
            "captured_ts": row.get("ts"), "voided": 0, "bounce": 0,
            "source": "hub", "corrected": 0, "context": c})

    replay_match(cfg, names, list(match_events), on_throw=_on)
    return out


def journal_chalk(cfg, players, match_events, game, open_seat=None) -> dict:
    """The x01 chalkboard of a journalled match, shaped like trainer.stats.chalk.view
    ({"leg", "cols"}) — for a match whose darts are not all in this board's stats.db (an
    online match keeps only its own there). `game` is the replayed game (the leg in play,
    or over); `open_seat` is the seat whose visit still stands in a board — that visit is
    left out until it is pulled, like the local chalkboard. {} when there is no board."""
    from trainer.stats import chalk
    names = [str(n) for n in players]
    if not chalk.is_x01(game) or len(set(names)) != len(names):
        return {}
    streams = journal_streams(cfg, names, match_events)
    throws = []
    for seat, name in enumerate(names):
        rows = streams.get(name) or []
        if open_seat is not None and int(open_seat) == seat and rows:
            standing = rows[-1].get("round_idx")
            rows = [r for r in rows if r.get("round_idx") != standing]
        # `-pN` is how the chalkboard reads a row's seat (chalk._seat)
        throws.extend({**r, "run_id": "journal-p%d" % seat} for r in rows)
    over = bool(getattr(game, "is_over", False))
    legs = [int(c["leg"]) for t in throws if isinstance(c := t.get("context"), dict)
            and c.get("leg") is not None]
    leg = (max(legs) if legs else 1) if over else sum(getattr(game, "legs", None) or ()) + 1
    subs = getattr(game, "games", None) or [game]
    start = int(getattr(subs[0], "start", 501))
    cols = chalk.columns(throws, names, start, leg=leg)
    chalk.stamp_prior(cols, throws, names, start, leg)
    return {"leg": leg, "cols": cols, "out": chalk.out_rule(game)}
