"""The scorer's chalkboard: every visit of the running x01 leg, as "scored | left" per player.

Read from the board's OWN stats store (the throws it already keeps to resume a game after a
restart), so it works with no network at all and survives a restart with the game. The game
rules are not touched — they keep no visit history, and a change there would have to be copied
into the central service.

The rows follow what a scorer writes: a visit appears once the darts are pulled, a bust scores
nothing and leaves the number where it was, a corrected dart corrects its row (the store holds
the corrected label), an undone dart is gone (voided rows are not read).
"""
from __future__ import annotations

import re

from trainer.games.base import dart_points

MAX_ROWS = 12            # per player on the wire — the hosted page's /poll rides a 15 KiB tunnel
_P = re.compile(r"-p(\d+)$")


def is_x01(game) -> bool:
    """Solo x01, or a multi-player game whose sub-game is x01 (match501, the x01 race)."""
    if game is None:
        return False
    return getattr(game, "base", None) == "x01" or getattr(game, "name", None) == "x01"


def run_ids(game, run_id: str) -> list[str]:
    """The stats rows this game writes its darts to (trainer.pipeline.score.commit): one per
    player (`-pN`) for a race, ONE shared run for a legged match and for a solo game."""
    if getattr(game, "per_player_stats", False):
        return ["%s-p%d" % (run_id, i) for i in range(len(game.players))]
    return [run_id]


def _seat(t: dict, names: list[str]) -> int:
    """Whose dart: the `-pN` row it sits in, else the thrower a legged match stamped on it."""
    m = _P.search(t.get("run_id") or "")
    if m:
        return int(m.group(1))
    who = (t.get("context") or {}).get("thrower")
    return names.index(who) if who in names else 0


def _start_of(start: int | list[int], seat: int) -> int:
    return start[seat] if isinstance(start, list) else start


def columns(throws: list[dict], names: list[str], start: int | list[int], *,
            leg: int | None = None, open_round: int | None = None) -> list[dict]:
    """One column per player: {"name", "start", "n", "rows": [[scored, left, bust], …]}.

    `throws` are live rows of the game's run family, oldest first. `leg` keeps one leg of a
    legged match (context.leg); `open_round` is the visit still on the board, which is left out
    until it is pulled. `start`: one for everybody, or one per player. `n` counts every visit of the leg, `rows` holds the last MAX_ROWS.
    """
    visits: list[dict[int | None, list[dict]]] = [dict() for _ in names]   # keyed by round_idx
    for t in throws:
        if t.get("voided"):
            continue
        seat = _seat(t, names)
        if seat >= len(names):
            continue
        ctx = t.get("context") or {}
        if leg is not None and ctx.get("leg") is not None and int(ctx["leg"]) != leg:
            continue
        ri = t.get("round_idx")
        if open_round is not None and ri == open_round:
            continue
        visits[seat].setdefault(ri, []).append(t)
    out = []
    for i, (name, by) in enumerate(zip(names, visits)):
        begin = _start_of(start, i)
        rows, left, first = [], begin, None
        per_dart: list[int] = []                         # each dart's points, a bust's as 0
        at_dbl = hit_dbl = 0
        for darts in by.values():                       # dicts keep the insert (= throw) order
            ctx0 = darts[0].get("context") or {}
            # what the visit started on, as the game stamped it; the running number is the
            # fallback for rows from before that stamp existed
            before = ctx0.get("visit_start")
            if isinstance(before, (int, float)):
                left = int(before)
            if first is None:
                first = left
            bust = any((d.get("context") or {}).get("bust") for d in darts)
            worth = [0 if bust else dart_points(d["score"], d.get("context")) for d in darts]
            scored = sum(worth)
            left -= scored
            per_dart.extend(worth)
            for d in darts:
                c = d.get("context") or {}
                if c.get("at_double"):
                    at_dbl += 1
                    hit_dbl += 1 if (c.get("won") or c.get("leg_won")) else 0
            # the darts as the player threw them (the sheet a tapped card opens)
            rows.append([scored, left, 1 if bust else 0, [label(d) for d in darts]])
        n = len(per_dart)
        f9 = per_dart[:9]
        out.append({"name": name, "start": begin if first is None else first,
                    "n": len(rows), "rows": rows[-MAX_ROWS:],
                    "darts": n,
                    "avg": round(sum(per_dart) / n * 3, 1) if n else None,
                    "first9": round(sum(f9) / len(f9) * 3, 1) if f9 else None,
                    "dbl": [hit_dbl, at_dbl]})
    return out


def stamp_prior(cols: list[dict], throws: list[dict], names: list[str], start: int | list[int],
                leg: int | None) -> None:
    """Earlier legs of a legged match, one summary each, on the column that has one.

    The wire keeps the running leg's rows (15 KiB). A finished leg is `{"leg", "darts",
    "dbl", "won", "left", "avg"}`: the sheet says "won in N darts" or "lost · N left",
    with the leg's Ø and darts at a double. No key
    when there is no earlier leg, so a one-leg column stays exactly what `columns` returns.
    """
    if leg is None:
        return
    seen = sorted({
        int(c["leg"])
        for t in throws
        if isinstance(c := t.get("context"), dict) and c.get("leg") is not None
        and int(c["leg"]) < int(leg)
    })
    if not seen:
        return
    per: list[list[dict]] = [[] for _ in names]
    won = {(int(c["leg"]), _seat(t, names))
           for t in throws
           if not t.get("voided") and isinstance(c := t.get("context"), dict)
           and c.get("leg") is not None and (c.get("won") or c.get("leg_won"))}
    for n in seen:
        for i, col in enumerate(columns(throws, names, start, leg=n)):
            rows = col.get("rows") or []
            left = int(rows[-1][1]) if rows else int(col.get("start") or _start_of(start, i))
            # `won`: this player checked the leg out. A leg they did not is LOST (a leg only
            # ends on a checkout) with `left` to go — its darts were thrown, never a finish.
            # `avg` is the leg's Ø.
            per[i].append({"leg": n, "darts": col["darts"], "dbl": list(col["dbl"]),
                           "won": (n, i) in won, "left": 0 if (n, i) in won else left,
                           "avg": col.get("avg")})
    for col, prior in zip(cols, per):
        if prior:
            col["prior"] = prior


def out_rule(game) -> str:
    """The x01 out rule, "double" or "straight": it says which numbers have a checkout, and there
    the board strikes the last score so the number left stands alone."""
    return _outs(game)[0]


def _outs(game) -> list[str]:
    return ["double" if getattr(sub, "double_out", True) else "straight"
            for sub in (getattr(game, "games", None) or [game])]


def label(t: dict) -> str:
    """A dart as the sheet writes it: the stored label, a bounce-out as BO."""
    if t.get("bounce"):
        return "BO"
    return str(t.get("score") or "")


def is_cricket(game) -> bool:
    return getattr(game, "name", None) == "cricket"


def supported(game) -> bool:
    return is_x01(game) or is_cricket(game)


_SYMBOL = {1: "/", 2: "✕"}


def _cricket_hit(lbl: str):
    """(target, marks) a dart makes in Cricket, or None (a miss, a number not in play)."""
    if lbl == "BULL":
        return "Bull", 2
    if lbl == "25":
        return "Bull", 1
    if len(lbl) >= 2 and lbl[0] in "SDT" and lbl[1:].isdigit():
        n = int(lbl[1:])
        if 15 <= n <= 20:
            return n, {"S": 1, "D": 2, "T": 3}[lbl[0]]
    return None


def cricket_columns(throws: list[dict], names: list[str], *, variant: str = "score",
                    now_points=None, open_round: int | None = None) -> list[dict]:
    """One column per player for Cricket: {"name", "n", "rows": [[darts, marks, points], …],
    "darts", "mpr", "closed", "points"}. `marks` says what each number got in the round (a closing
    one reads ⊗, marks past it "+N"); `points` is what the round scored for this player — only in
    the score variant (cut-throat's points land on the opponents, no-score has none): the points
    stamped before the next round's first dart minus those before this round's (the last round:
    the game's points now, `now_points`)."""
    visits: list[dict[int | None, list[dict]]] = [dict() for _ in names]   # keyed by round_idx
    for t in throws:
        if t.get("voided"):
            continue
        seat = _seat(t, names)
        if seat >= len(names):
            continue
        ri = t.get("round_idx")
        if open_round is not None and ri == open_round:
            continue
        visits[seat].setdefault(ri, []).append(t)
    scoring = variant == "score"
    out = []
    for i, (name, by) in enumerate(zip(names, visits)):
        running: dict = {}
        rows, marks_total, darts_n = [], 0, 0
        vlist = list(by.values())
        for k, darts in enumerate(vlist):
            parts, got = [], {}
            for d in darts:
                hit = None if d.get("bounce") else _cricket_hit(str(d.get("score") or ""))
                if hit is None:
                    continue
                tgt, mk = hit
                got[tgt] = got.get(tgt, 0) + mk
            for tgt, mk in got.items():
                before = running.get(tgt, 0)
                after = before + mk
                running[tgt] = after
                marks_total += mk
                if before >= 3:
                    parts.append("%s +%d" % (tgt, mk))
                elif after >= 3:
                    parts.append("%s ⊗%s" % (tgt, (" +%d" % (after - 3)) if after > 3 else ""))
                else:
                    parts.append("%s %s" % (tgt, _SYMBOL.get(after, "/")))
            pts = None
            if scoring:
                p0 = (darts[0].get("context") or {}).get("points")
                if k + 1 < len(vlist):
                    p1 = (vlist[k + 1][0].get("context") or {}).get("points")
                else:
                    p1 = now_points[i] if now_points and i < len(now_points) else None
                if isinstance(p0, (int, float)) and isinstance(p1, (int, float)):
                    pts = int(p1 - p0)
            darts_n += len(darts)
            rows.append([[label(d) for d in darts], " · ".join(parts), pts])
        closed = [t for t in TARGETS_ORDER if running.get(t, 0) >= 3]
        out.append({"name": name, "n": len(rows), "rows": rows[-MAX_ROWS:], "darts": darts_n,
                    "mpr": round(marks_total / len(rows), 1) if rows else None,
                    "closed": closed,
                    "points": now_points[i] if scoring and now_points and i < len(now_points) else None})
    return out


TARGETS_ORDER = [20, 19, 18, 17, 16, 15, "Bull"]


def view(game, stats, run_id: str | None, round_idx: int) -> dict | None:
    """The `chalk` field of the status envelope, or None when the game has no chalkboard."""
    if stats is None or not run_id or not supported(game):
        return None
    if is_cricket(game):
        names = [str(p) for p in (getattr(game, "players", None) or [])] or [""]
        throws = stats.throws_for_runs(run_ids(game, run_id))
        cols = cricket_columns(throws, names, variant=getattr(game, "variant", "score"),
                               now_points=list(getattr(game, "points", None) or []),
                               open_round=None if game.is_over else round_idx)
        return {"kind": "cricket", "leg": None, "cols": cols}
    subs = getattr(game, "games", None) or [game]
    names = [str(p) for p in (getattr(game, "players", None) or [])] or [""]
    legged = bool(getattr(game, "legged", False))
    over = bool(game.is_over)
    throws = stats.throws_for_runs(run_ids(game, run_id))
    leg = None
    if legged:
        legs = [int(c["leg"]) for c in (t.get("context") or {} for t in throws)
                if c.get("leg") is not None]
        # a finished match keeps its last leg on the board; a running one shows the leg in play
        leg = (max(legs) if legs else 1) if over else sum(game.legs) + 1
    start = [int(getattr(sub, "start", 501)) for sub in subs]
    who = names[:len(subs)]
    if pairs := getattr(game, "teams", None):
        # one score per pair, one column per score: the visits of both partners, as they were thrown
        who = [" + ".join(pair) for pair in pairs]
        throws = [{**t, "run_id": "-p%d" % (_seat(t, names) % len(who))} for t in throws]
    cols = columns(throws, who, start, leg=leg, open_round=None if over else round_idx)
    if legged:
        stamp_prior(cols, throws, who, start, leg)
    outs = _outs(game)
    if len(set(outs)) > 1:                 # each player their own out rule: their column says it
        for col, out in zip(cols, outs):
            col["out"] = out
    return {"leg": leg, "cols": cols, "out": out_rule(game)}


class Cache:
    """One remembered board. /poll asks about once a second and the answer only changes when
    the store is written or the visit moves on, so the store is read then and not otherwise."""

    def __init__(self):
        self._key = None
        self._val = None

    def get(self, game, stats, run_id, round_idx):
        if stats is None or not run_id or not supported(game):
            self._key = None
            return None
        key = (id(stats), getattr(stats, "writes", None), run_id, round_idx, bool(game.is_over),
               tuple(getattr(game, "legs", None) or ()))
        if key != self._key or key[1] is None:
            self._val = view(game, stats, run_id, round_idx)
            self._key = key
        return self._val
