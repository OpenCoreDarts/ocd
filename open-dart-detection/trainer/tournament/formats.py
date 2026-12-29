"""Pure tournament format engine. stdlib ONLY — no trainer imports, no I/O, no clock,
no randomness. Folds results into bracket state and says who plays next; ocdarts.com later
reuses this module verbatim for online tournaments, so keep it host-agnostic."""
from __future__ import annotations

import itertools
from dataclasses import dataclass, replace
from fractions import Fraction


@dataclass(frozen=True)
class Slot:
    slot_id: str
    a: str | None          # entrant_id; None = source slot not yet decided (or a bye edge)
    b: str | None
    legs_to_win: int
    ranked_allowed: bool   # first-to-1 is never ranked
    higher_seed_starts: bool = False   # seat `a` (the higher seed) throws first


@dataclass(frozen=True)
class Result:
    slot_id: str
    winner: str            # entrant_id
    legs: tuple            # (winner_legs, loser_legs); walkovers use (0, 0)


def _ready(slots, busy=None) -> list:
    """Slots with both entrants known and none busy, in the given order."""
    out = set(busy or ())
    return [s for s in slots if s.a is not None and s.b is not None
            and s.a not in out and s.b not in out]


def _disjoint(slots, busy=None) -> list:
    """Slots with both entrants known, none busy, pairwise disjoint — greedily, in the given order."""
    taken = set(busy or ())
    out = []
    for s in slots:
        if s.a is None or s.b is None or s.a in taken or s.b in taken:
            continue
        out.append(s)
        taken |= {s.a, s.b}
    return out


def _next_pow2(n: int) -> int:
    p = 1
    while p < n:
        p *= 2
    return p


SEEDINGS = ("standard", "append")


def _seat_draw(ordered: list, size: int, seeding: str) -> list:
    """The first round's seats, `size` long, None = a bye.

    "standard" (first-round byes only, to the top seeds): the usual bracket positions —
    seed 1 meets the lowest seed, 1 and 2 can only meet in the final — so the byes go to seeds
    1..(size - n) and every first-round pairing holds at least one entrant. Nobody skips more
    than one round on byes.

    "append" is the layout before 0.11.37: the draw order, byes padded at the END. It left whole
    empty half-brackets the last entrant walked through (5 entrants: #5 into the final without a
    match). Kept only so a journal drawn under it folds to the same bracket."""
    if seeding == "append":
        return list(ordered) + [None] * (size - len(ordered))
    if seeding != "standard":
        raise ValueError("unknown seeding %s" % seeding)
    pos = [1]
    while len(pos) < size:
        n = 2 * len(pos)
        pos = [x for s in pos for x in (s, n + 1 - s)]
    return [ordered[s - 1] if s <= len(ordered) else None for s in pos]


class SingleElim:
    name = "single_elim"

    def __init__(self, ordered: list[str], legs_to_win: int, final_legs_to_win: int | None = None,
                 seeding: str = "standard"):
        if len(ordered) < 2:
            raise ValueError("need at least 2 entrants")
        self.legs_to_win = int(legs_to_win)
        self.final_legs_to_win = int(final_legs_to_win) if final_legs_to_win else None
        size = _next_pow2(len(ordered))
        padded = _seat_draw(ordered, size, seeding)
        self.rounds = []
        self.rounds.append(padded)
        r, width = 1, size // 2
        while width >= 1:
            self.rounds.append([None] * width)
            width //= 2
            r += 1
        self.results: dict[str, Result] = {}
        self._byes: list[tuple[str, str]] = []
        self.n_rounds = len(self.rounds) - 1
        # Pad byes + empty half-bracket cascade (None–None R1 leaves holes that must
        # auto-advance). Rebuilt after every record/void so state stays consistent.
        self._rebuild_advances()

    def _advance(self, to_round: int, idx: int, entrant: str | None) -> None:
        self.rounds[to_round][idx] = entrant

    def _pos_empty(self, r: int, idx: int) -> bool:
        """True if rounds[r][idx] can never receive an entrant (padding / empty subtree)."""
        if self.rounds[r][idx] is not None:
            return False
        if r == 0:
            return True
        sid = "se-r%d-m%d" % (r, idx)
        # A recorded result or bye will fill this slot — not permanently empty
        # (during rebuild, results exist before re-advance; do not treat as empty).
        if sid in self.results or any(sid == b for b, _ in self._byes):
            return False
        return self._pos_empty(r - 1, 2 * idx) and self._pos_empty(r - 1, 2 * idx + 1)

    def _cascade_empty_byes(self) -> None:
        """Auto-advance any slot with one entrant and one permanently empty side."""
        changed = True
        while changed:
            changed = False
            for r in range(1, self.n_rounds + 1):
                for m in range(len(self.rounds[r])):
                    sid = "se-r%d-m%d" % (r, m)
                    if sid in self.results or any(sid == b for b, _ in self._byes):
                        continue
                    a, b = self._pair(r, m)
                    a_empty = a is None and self._pos_empty(r - 1, 2 * m)
                    b_empty = b is None and self._pos_empty(r - 1, 2 * m + 1)
                    if a is not None and b_empty:
                        self._advance(r, m, a)
                        self._byes.append((sid, a))
                        changed = True
                    elif b is not None and a_empty:
                        self._advance(r, m, b)
                        self._byes.append((sid, b))
                        changed = True

    def _rebuild_advances(self) -> None:
        """Recompute rounds[1:] and byes from pad + recorded results."""
        for r in range(1, len(self.rounds)):
            self.rounds[r] = [None] * len(self.rounds[r])
        self._byes = []
        size = len(self.rounds[0])
        for i in range(0, size, 2):
            a, b = self.rounds[0][i], self.rounds[0][i + 1]
            if a is not None and b is None:
                self._advance(1, i // 2, a)
                self._byes.append(("se-r1-m%d" % (i // 2), a))
            elif a is None and b is not None:
                self._advance(1, i // 2, b)
                self._byes.append(("se-r1-m%d" % (i // 2), b))
        self._cascade_empty_byes()
        for r in range(1, self.n_rounds + 1):
            for m in range(len(self.rounds[r])):
                sid = "se-r%d-m%d" % (r, m)
                if sid in self.results:
                    self._advance(r, m, self.results[sid].winner)
            self._cascade_empty_byes()

    def _slot_legs(self, slot_id: str) -> int:
        if self.final_legs_to_win and slot_id == self._final_id():
            return self.final_legs_to_win
        return self.legs_to_win

    def _final_id(self) -> str:
        return "se-r%d-m0" % self.n_rounds

    def _pair(self, r: int, m: int):
        return self.rounds[r - 1][2 * m], self.rounds[r - 1][2 * m + 1]

    def _slot(self, r: int, m: int) -> Slot:
        sid = "se-r%d-m%d" % (r, m)
        a, b = self._pair(r, m)
        legs = self._slot_legs(sid)
        return Slot(sid, a, b, legs, legs >= 2)

    def byes(self):
        return list(self._byes)

    def next_match(self):
        slots = self.playable_slots()
        return slots[0] if slots else None

    def playable_slots(self, busy=None):
        """Every match that can be played now, the suggested one first."""
        out = []
        byes = {b for b, _ in self._byes}
        for r in range(1, self.n_rounds + 1):
            for m in range(len(self.rounds[r])):
                sid = "se-r%d-m%d" % (r, m)
                if sid not in self.results and sid not in byes:
                    out.append(self._slot(r, m))
        return _ready(out, busy)

    def playable_matches(self, busy=None):
        """Matches that can run at the same time, on several boards."""
        return _disjoint(self.playable_slots(), busy)

    def record_result(self, res: Result) -> None:
        r, m = self._parse(res.slot_id)
        a, b = self._pair(r, m)
        if res.slot_id in self.results:
            raise ValueError("slot already has a result: %s" % res.slot_id)
        if any(res.slot_id == bsid for bsid, _ in self._byes):
            raise ValueError("slot is a bye: %s" % res.slot_id)
        if res.winner not in (a, b):
            raise ValueError("winner %s not in slot %s" % (res.winner, res.slot_id))
        self.results[res.slot_id] = res
        self._rebuild_advances()

    def void_result(self, slot_id: str) -> None:
        if slot_id not in self.results:
            raise ValueError("no result at %s" % slot_id)
        r, m = self._parse(slot_id)
        if r < self.n_rounds:
            down = "se-r%d-m%d" % (r + 1, m // 2)
            if down in self.results:
                raise ValueError("downstream %s already played — void it first" % down)
        del self.results[slot_id]
        self._rebuild_advances()

    def retire(self, entrant_id: str):
        """One WAVE of walkovers. PURE — records nothing. Caller records each Result then calls again until []."""
        out = []
        for r in range(1, self.n_rounds + 1):
            for m in range(len(self.rounds[r])):
                sid = "se-r%d-m%d" % (r, m)
                if sid in self.results:
                    continue
                a, b = self._pair(r, m)
                if entrant_id in (a, b) and a is not None and b is not None:
                    opp = b if a == entrant_id else a
                    out.append(Result(sid, opp, (0, 0)))
        return out

    def standings(self):
        reach: dict[str, int] = {}
        for e in self.rounds[0]:
            if e is not None:
                reach[e] = 0
        for r in range(1, self.n_rounds + 1):
            for e in self.rounds[r]:
                if e is not None:
                    reach[e] = r
        # W/L from recorded results (walkovers included; byes are facts, not matches)
        wins: dict[str, int] = {}
        losses: dict[str, int] = {}
        for sid, res in self.results.items():
            r, m = self._parse(sid)
            a, b = self._pair(r, m)
            loser = b if res.winner == a else a
            wins[res.winner] = wins.get(res.winner, 0) + 1
            if loser is not None:
                losses[loser] = losses.get(loser, 0) + 1
        rows = sorted(reach.items(), key=lambda kv: -kv[1])
        return [{"entrant": e, "rank": i + 1,
                 "wins": wins.get(e, 0), "losses": losses.get(e, 0),
                 "note": "winner" if (i == 0 and self.is_complete()) else "round %d" % rr}
                for i, (e, rr) in enumerate(rows)]

    def is_complete(self):
        return self.rounds[self.n_rounds][0] is not None

    def state(self):
        return {"format": self.name, "n_rounds": self.n_rounds,
                "rounds": self.rounds,
                "results": {k: {"winner": v.winner, "legs": list(v.legs)}
                            for k, v in self.results.items()},
                "byes": self._byes, "complete": self.is_complete()}

    @staticmethod
    def _parse(slot_id: str):
        parts = slot_id.split("-")
        return int(parts[1][1:]), int(parts[2][1:])


class RoundRobin:
    name = "round_robin"

    def __init__(self, ordered: list[str], legs_to_win: int, final_legs_to_win=None):
        if len(ordered) < 2:
            raise ValueError("need at least 2 entrants")
        self.seed_order = list(ordered)
        self.legs_to_win = int(legs_to_win)
        seats = list(ordered) + ([None] if len(ordered) % 2 else [])
        half = len(seats) // 2
        self.schedule = []
        rot = seats[1:]
        for _ in range(len(seats) - 1):
            row = [seats[0]] + rot
            for i in range(half):
                a, b = row[i], row[-1 - i]
                if a is not None and b is not None:
                    self.schedule.append((a, b))
            rot = rot[-1:] + rot[:-1]
        self.results: dict[str, Result] = {}
        self.tb_slots: list[Slot] = []

    def byes(self):
        return []

    def _slot(self, i: int) -> Slot:
        a, b = self.schedule[i]
        return Slot("rr-m%d" % i, a, b, self.legs_to_win, self.legs_to_win >= 2)

    def next_match(self):
        slots = self.playable_slots()
        return slots[0] if slots else None

    def playable_slots(self, busy=None):
        open_ = [self._slot(i) for i in range(len(self.schedule))
                 if "rr-m%d" % i not in self.results]
        if not open_:                       # deciding legs only once the schedule is done
            self._maybe_schedule_tiebreaks()
            open_ = [t for t in self.tb_slots if t.slot_id not in self.results]
        return _ready(open_, busy)

    def playable_matches(self, busy=None):
        return _disjoint(self.playable_slots(), busy)

    def record_result(self, res: Result) -> None:
        if res.slot_id.startswith("rr-tb"):
            # read back from a journal nobody asked for the next match in between: make the
            # deciding legs this one was picked from
            self._maybe_schedule_tiebreaks()
        known = {("rr-m%d" % i) for i in range(len(self.schedule))} | {s.slot_id for s in self.tb_slots}
        if res.slot_id not in known:
            raise ValueError("unknown slot %s" % res.slot_id)
        if res.slot_id in self.results:
            raise ValueError("slot already has a result: %s" % res.slot_id)
        self.results[res.slot_id] = res

    def void_result(self, slot_id: str) -> None:
        if slot_id not in self.results:
            raise ValueError("no result at %s" % slot_id)
        del self.results[slot_id]

    def retire(self, entrant_id: str):
        out = []
        for i, (a, b) in enumerate(self.schedule):
            sid = "rr-m%d" % i
            if sid in self.results or entrant_id not in (a, b):
                continue
            out.append(Result(sid, b if a == entrant_id else a, (0, 0)))
        return out

    def _keys(self):
        wins = {e: 0 for e in self.seed_order}
        diff = {e: 0 for e in self.seed_order}
        for res in self.results.values():
            if res.slot_id.startswith("rr-tb"):
                continue
            wl, ll = res.legs
            loser = self._loser_of(res)
            wins[res.winner] += 1
            diff[res.winner] += wl - ll
            diff[loser] += ll - wl
        return wins, diff

    def _tb_wins(self):
        tb = {e: 0 for e in self.seed_order}
        for res in self.results.values():
            if res.slot_id.startswith("rr-tb"):
                tb[res.winner] += 1
        return tb

    def _h2h_orders(self, group):
        counts = {e: 0 for e in group}
        for a, b in itertools.combinations(group, 2):
            w = self._h2h(a, b)
            if w is None:
                return None
            counts[w] += 1
        if len(set(counts.values())) != len(group):
            return None
        return sorted(group, key=lambda e: -counts[e])

    def _loser_of(self, res: Result) -> str:
        if res.slot_id.startswith("rr-tb"):
            s = next(t for t in self.tb_slots if t.slot_id == res.slot_id)
            if s.a is None or s.b is None:     # a result is only ever recorded on a filled slot
                raise ValueError("tie-break %s has a result but no pairing" % res.slot_id)
            return s.b if res.winner == s.a else s.a
        i = int(res.slot_id.split("m")[1])
        a, b = self.schedule[i]
        return b if res.winner == a else a

    def _h2h(self, a: str, b: str):
        for res in self.results.values():
            if res.slot_id.startswith("rr-tb"):
                continue
            i = int(res.slot_id.split("m")[1])
            if frozenset(self.schedule[i]) == frozenset((a, b)):
                return res.winner
        return None

    def _schedule_done(self):
        return all(("rr-m%d" % i) in self.results for i in range(len(self.schedule)))

    def _sorted_entrants(self):
        wins, diff = self._keys()
        tb = self._tb_wins()
        groups: dict[int, list] = {}
        for e in self.seed_order:
            groups.setdefault(wins[e], []).append(e)
        ranked = []
        for w in sorted(groups, reverse=True):
            group = groups[w]
            by_h2h = self._h2h_orders(group) if len(group) > 1 else group
            if by_h2h is not None:
                ranked.extend(by_h2h)
            else:
                ranked.extend(sorted(group, key=lambda e: (-diff[e], -tb[e],
                                                           self.seed_order.index(e))))
        return ranked, wins, diff, tb

    def _tied_pairs(self):
        ranked, wins, diff, tb = self._sorted_entrants()
        out = []
        for i in range(len(ranked) - 1):
            a, b = ranked[i], ranked[i + 1]
            if wins[a] != wins[b]:
                continue
            group = [e for e in ranked if wins[e] == wins[a]]
            if self._h2h_orders(group) is not None:
                continue
            if diff[a] == diff[b] and tb[a] == tb[b]:
                out.append((a, b))
        return out

    def _maybe_schedule_tiebreaks(self):
        if not self._schedule_done():
            return
        for a, b in self._tied_pairs():
            if any({s.a, s.b} == {a, b} and s.slot_id not in self.results
                   for s in self.tb_slots):
                continue
            sid = "rr-tb-%d" % len(self.tb_slots)
            self.tb_slots.append(Slot(sid, a, b, 1, False))

    def standings(self):
        ranked, wins, diff, _tb = self._sorted_entrants()
        losses = {e: 0 for e in self.seed_order}
        for res in self.results.values():
            if res.slot_id.startswith("rr-tb"):
                continue          # deciding legs order the table; they are not schedule matches
            losses[self._loser_of(res)] += 1
        tied = {e for pair in (self._tied_pairs() if self._schedule_done() else []) for e in pair}
        return [{"entrant": e, "rank": i + 1, "wins": wins[e], "losses": losses[e],
                 "leg_diff": diff[e],
                 "note": "TBD — deciding leg" if e in tied else ""}
                for i, e in enumerate(ranked)]

    def is_complete(self):
        if not self._schedule_done():
            return False
        self._maybe_schedule_tiebreaks()
        return (not self._tied_pairs()
                and all(s.slot_id in self.results for s in self.tb_slots))

    def state(self):
        return {"format": self.name,
                "schedule": [{"slot_id": "rr-m%d" % i, "a": a, "b": b}
                             for i, (a, b) in enumerate(self.schedule)],
                "tb": [{"slot_id": s.slot_id, "a": s.a, "b": s.b} for s in self.tb_slots],
                "results": {k: {"winner": v.winner, "legs": list(v.legs)}
                            for k, v in self.results.items()},
                "standings": self.standings(), "complete": self.is_complete()}


class DoubleElim:
    name = "double_elim"

    def __init__(self, ordered: list[str], legs_to_win: int, final_legs_to_win=None,
                 seeding: str = "standard"):
        if len(ordered) < 2:
            raise ValueError("need at least 2 entrants")
        self.legs_to_win = int(legs_to_win)
        self.final_legs_to_win = int(final_legs_to_win) if final_legs_to_win else None
        size = _next_pow2(len(ordered))
        self.k = size.bit_length() - 1                     # WB rounds
        # seats: slot_id -> [a, b]; edges: slot_id -> dest; dest=(slot_id, seat)
        self.seats: dict[str, list] = {}
        self.win_to: dict[str, tuple] = {}
        self.lose_to: dict[str, tuple] = {}
        self.results: dict[str, Result] = {}
        self._byes: list[tuple[str, str]] = []
        self._build(size)
        padded = _seat_draw(ordered, size, seeding)
        for i in range(0, size, 2):
            sid = "wb-r1-m%d" % (i // 2)
            self.seats[sid] = [padded[i], padded[i + 1]]
        self._resolve_byes()

    def _build(self, size):
        # WB slots + winner edges (like SingleElim)
        for r in range(1, self.k + 1):
            for m in range(size >> r):
                sid = "wb-r%d-m%d" % (r, m)
                self.seats[sid] = [None, None]
                if r < self.k:
                    self.win_to[sid] = ("wb-r%d-m%d" % (r + 1, m // 2), m % 2)
                else:
                    self.win_to[sid] = ("gf", 0)
        # LB slots
        lb_rounds = 2 * (self.k - 1) if self.k > 1 else 0
        w = max(size >> 2, 1) if self.k > 1 else 0
        widths = []
        for j in range(1, lb_rounds + 1):
            widths.append(w)
            if j % 2 == 0:
                w = max(w // 2, 1)
        for j in range(1, lb_rounds + 1):
            for m in range(widths[j - 1]):
                sid = "lb-r%d-m%d" % (j, m)
                self.seats[sid] = [None, None]
                if j < lb_rounds:
                    if j % 2 == 1:                          # internal -> even round, seat 0
                        self.win_to[sid] = ("lb-r%d-m%d" % (j + 1, m), 0)
                    else:                                   # mixed -> next internal, pack pairs
                        self.win_to[sid] = ("lb-r%d-m%d" % (j + 1, m // 2), m % 2)
                else:
                    self.win_to[sid] = ("gf", 1)
        self.seats["gf"] = [None, None]
        # loser edges: WB r1 losers fill lb-r1 pairwise; WB r>1 losers drop into
        # lb-r(2(r-1)), seat 1, REVERSED order
        if self.k > 1:
            for m in range(size >> 1):
                self.lose_to["wb-r1-m%d" % m] = ("lb-r1-m%d" % (m // 2), m % 2)
            for r in range(2, self.k + 1):
                n_l = size >> r
                for m in range(n_l):
                    dest_round = 2 * (r - 1)
                    self.lose_to["wb-r%d-m%d" % (r, m)] = (
                        "lb-r%d-m%d" % (dest_round, n_l - 1 - m), 1)
        else:                                               # 2 entrants: WB final loser -> gf seat 1
            self.lose_to["wb-r1-m0"] = ("gf", 1)

    def _resolve_byes(self):
        """A None seat auto-advances its opponent; the phantom 'loser' just vanishes downstream."""
        changed = True
        while changed:
            changed = False
            for sid, (a, b) in list(self.seats.items()):
                if sid in self.results:
                    continue
                real = [x for x in (a, b) if x is not None]
                if len(real) == 1 and self._seat_final(sid):
                    self._push(self.win_to.get(sid), real[0])
                    self.results[sid] = Result(sid, real[0], (0, 0))
                    self._byes.append((sid, real[0]))
                    changed = True

    def _seat_final(self, sid):
        """True once no future push can still fill this slot's empty seat."""
        empties = [i for i, x in enumerate(self.seats[sid]) if x is None]
        if not empties:
            return False
        feeders = [f for f, (dest, seat) in list(self.win_to.items()) + list(self.lose_to.items())
                   if dest == sid and seat in empties and f not in self.results]
        # a feeder that can still produce someone keeps the seat open — except a feeder that is
        # itself an all-None ghost pairing (or only fed by ghosts)
        live = [f for f in feeders if self._can_produce(f)]
        return not live

    def _can_produce(self, sid, _seen=None):
        """True if sid can still yield a real entrant (has one, or live upstream feeders)."""
        if _seen is None:
            _seen = set()
        if sid in _seen:
            return False
        _seen.add(sid)
        if any(x is not None for x in self.seats[sid]):
            return True
        if sid in self.results:
            return False
        for f, (dest, _seat) in list(self.win_to.items()) + list(self.lose_to.items()):
            if dest == sid and f not in self.results and self._can_produce(f, _seen):
                return True
        return False

    def _upstream(self, sid):
        out = []
        for f, (dest, _seat) in list(self.win_to.items()) + list(self.lose_to.items()):
            if dest == sid:
                out.extend(self.seats[f])
        return out

    def _push(self, dest, entrant):
        if dest is None:
            return
        sid, seat = dest
        self.seats[sid][seat] = entrant

    def loser_of(self, res: Result) -> str | None:
        a, b = self.seats[res.slot_id]
        if a is None or b is None:
            return None                                     # bye/walkover — no real loser
        return b if res.winner == a else a

    def _slot_legs(self, sid):
        if sid == "gf" and self.final_legs_to_win:
            return self.final_legs_to_win
        return self.legs_to_win

    def next_match(self):
        slots = self.playable_slots()
        return slots[0] if slots else None

    def playable_slots(self, busy=None):
        out = []
        for sid in sorted(self.seats.keys(), key=self._order_key):
            if sid not in self.results:
                a, b = self.seats[sid]
                legs = self._slot_legs(sid)
                out.append(Slot(sid, a, b, legs, legs >= 2))
        return _ready(out, busy)

    def playable_matches(self, busy=None):
        return _disjoint(self.playable_slots(), busy)

    @staticmethod
    def _order_key(sid):
        if sid == "gf":
            return (99, 0, 0)
        kind, r, m = sid.split("-")
        return (int(r[1:]) * 2 + (0 if kind == "wb" else 1), 0 if kind == "wb" else 1, int(m[1:]))

    def record_result(self, res: Result) -> None:
        if res.slot_id in self.results:
            raise ValueError("slot already has a result: %s" % res.slot_id)
        a, b = self.seats[res.slot_id]
        if res.winner not in (a, b):
            raise ValueError("winner %s not in slot %s" % (res.winner, res.slot_id))
        self.results[res.slot_id] = res
        self._push(self.win_to.get(res.slot_id), res.winner)
        loser = self.loser_of(res)
        if loser is not None:
            self._push(self.lose_to.get(res.slot_id), loser)
        self._resolve_byes()

    def void_result(self, slot_id: str) -> None:
        if slot_id not in self.results:
            raise ValueError("no result at %s" % slot_id)
        for dest in (self.win_to.get(slot_id), self.lose_to.get(slot_id)):
            if dest:
                dsid, seat = dest
                if dsid in self.results:
                    raise ValueError("downstream %s already played — void it first" % dsid)
                self.seats[dsid][seat] = None
        del self.results[slot_id]

    def retire(self, entrant_id: str):
        # PURE wave — caller records each Result then calls again until [].
        out = []
        for sid in sorted(self.seats, key=self._order_key):
            if sid in self.results:
                continue
            a, b = self.seats[sid]
            if entrant_id in (a, b) and a is not None and b is not None:
                opp = b if a == entrant_id else a
                out.append(Result(sid, opp, (0, 0)))
        return out

    def byes(self):
        return list(self._byes)

    def is_complete(self):
        return "gf" in self.results

    def standings(self):
        elim_at = {}
        wins: dict[str, int] = {}
        losses: dict[str, int] = {}
        for sid, res in self.results.items():
            wins[res.winner] = wins.get(res.winner, 0) + 1
            loser = self.loser_of(res)
            if loser is not None:
                losses[loser] = losses.get(loser, 0) + 1
                elim_at.setdefault(loser, []).append(self._order_key(sid))
        rows = []
        if self.is_complete():
            w = self.results["gf"].winner
            rows.append({"entrant": w, "rank": 1, "wins": wins.get(w, 0),
                         "losses": losses.get(w, 0), "note": "winner"})
        rest = sorted(((max(v), e) for e, v in elim_at.items()
                       if not rows or e != rows[0]["entrant"]), reverse=True)
        for i, (_k, e) in enumerate(rest):
            rows.append({"entrant": e, "rank": len(rows) + 1,
                         "wins": wins.get(e, 0), "losses": losses.get(e, 0), "note": ""})
        return rows

    def state(self):
        return {"format": self.name, "k": self.k,
                "seats": {k: list(v) for k, v in self.seats.items()},
                "results": {k: {"winner": v.winner, "legs": list(v.legs)}
                            for k, v in self.results.items()},
                "byes": self._byes, "complete": self.is_complete()}


# Group round orders (index = seat in the group's seed order; a pair is always (higher, lower)).
# 4 seats: the cups round order. 5 seats: the standard 6-seat Berger table with seat 5 as the rest
# (each round player-disjoint, round 1 disjoint). 3 seats: the 4-seat table minus seat 3.
_RR4 = (((0, 1), (2, 3)), ((0, 2), (1, 3)), ((0, 3), (1, 2)))
_RR6 = (((1, 4), (2, 3), (0, 5)), ((2, 4), (0, 1), (3, 5)), ((0, 2), (3, 4), (1, 5)),
        ((0, 3), (1, 2), (4, 5)), ((1, 3), (0, 4), (2, 5)))


def _group_rounds(size: int):
    table = _RR4 if size <= 4 else _RR6
    return [[(i, j) for i, j in rnd if j < size] for rnd in table]


class GroupKnockout:
    """Online cups: one round-robin group (3-5 entrants) or two snake-seeded groups (6-8),
    then semis + final (+ optional bronze). Everything is DERIVED from (results, tiebreak stats) on
    every read, so the order of record_result / set_tiebreak_stats calls never changes the state.

    Group ranking: wins -> leg diff -> head-to-head (only when it orders the whole tied block) ->
    group 3-dart average -> deadlock. This intentionally differs from RoundRobin (wins -> h2h ->
    leg diff -> decider): a cup group ranks like a league table, and averages are known online.

    A deadlock straddling the group's cut line (who is eliminated, or who gets the N=3 bye) is
    settled by first-to-1 deciders g<k>-tb-<n>: a ladder in seed order that extracts the best
    (from the bottom up) or the worst (from the top down), whichever needs fewer extractions.
    Any other deadlock changes nothing about who advances and only orders by original seed.
    Decider and knockout results are accepted without checking the derived pairing (it may not be
    derivable yet, e.g. before set_tiebreak_stats); one whose winner is not in the slot as derived
    is kept but ignored, listed in state()["ignored_results"], and may be overwritten."""
    name = "group_knockout"

    def __init__(self, ordered: list[str], legs_to_win: int, final_legs_to_win=None, *,
                 ko_legs_to_win=None, bronze=False, seed_adv_semis=True):
        n = len(ordered)
        if n < 3 or n > 8:
            raise ValueError("group_knockout needs 3 to 8 entrants, got %d" % n)
        if len(set(ordered)) != n:
            raise ValueError("duplicate entrant")
        self.seed_order = list(ordered)
        self._seed = {e: i for i, e in enumerate(ordered)}
        self.legs_to_win = int(legs_to_win)
        self.ko_legs_to_win = int(ko_legs_to_win) if ko_legs_to_win else self.legs_to_win
        self.final_legs_to_win = (int(final_legs_to_win) if final_legs_to_win
                                  else self.ko_legs_to_win)
        self.bronze = bool(bronze)
        self.seed_adv_semis = bool(seed_adv_semis)
        if n <= 5:
            self.groups = [list(ordered)]
        else:                                   # snake: seeds alternate A,B,B,A,A,B,B,A
            self.groups = [[e for i, e in enumerate(ordered) if "ABBAABBA"[i] == g] for g in "AB"]
        # How many of a group stand above the line that eliminates or awards a bye (None: no line)
        self.cut = {3: 1, 4: None, 5: 4}.get(n, 2)
        self.schedule: list[tuple] = []         # (slot_id, group, round, a, b) in play order
        per_group = [_group_rounds(len(g)) for g in self.groups]
        count = [0] * len(self.groups)
        for r in range(max(len(x) for x in per_group)):
            for k, rounds in enumerate(per_group):
                for i, j in (rounds[r] if r < len(rounds) else []):
                    self.schedule.append(("g%d-m%d" % (k, count[k]), k, r,
                                          self.groups[k][i], self.groups[k][j]))
                    count[k] += 1
        self._match = {sid: (k, a, b) for sid, k, _r, a, b in self.schedule}
        two = n != 3
        self.ko_ids = (["ko-sf0"] + (["ko-sf1"] if two else [])
                       + (["ko-bronze"] if self.bronze and two else []) + ["ko-final"])
        self.results: dict[str, Result] = {}
        self.avg: dict[str, float] = {}

    # -- inputs ----------------------------------------------------------------------------------
    def set_tiebreak_stats(self, avg_map: dict) -> None:
        """Group-stage 3-dart averages. Replaces the previous map; a missing entrant = not usable."""
        self.avg = {e: float(v) for e, v in (avg_map or {}).items()
                    if e in self._seed and isinstance(v, (int, float)) and v == v}

    def _is_tb(self, sid: str) -> bool:
        parts = sid.split("-")
        return (len(parts) == 3 and parts[1] == "tb" and parts[0][:1] == "g"
                and parts[0][1:].isdigit() and int(parts[0][1:]) < len(self.groups)
                and parts[2].isdigit())

    def record_result(self, res: Result) -> None:
        sid = res.slot_id
        if sid in self._match:
            _k, a, b = self._match[sid]
            if sid in self.results:
                raise ValueError("slot already has a result: %s" % sid)
            if res.winner not in (a, b):
                raise ValueError("winner %s not in slot %s" % (res.winner, sid))
        elif self._is_tb(sid) or sid in self.ko_ids:
            if sid in self.results and sid not in self._view()["ignored"]:
                raise ValueError("slot already has a result: %s" % sid)
            if self._is_tb(sid) and res.winner not in self.groups[int(sid.split("-")[0][1:])]:
                raise ValueError("winner %s not in group of %s" % (res.winner, sid))
            if res.winner not in self._seed:
                raise ValueError("unknown entrant %s" % res.winner)
        else:
            raise ValueError("unknown slot %s" % sid)
        self.results[sid] = res

    def void_result(self, slot_id: str) -> None:
        if slot_id not in self.results:
            raise ValueError("no result at %s" % slot_id)
        ko_played = [k for k in self.ko_ids if k in self.results]
        if slot_id in self._match or self._is_tb(slot_id):
            grp = slot_id.split("-")[0]
            n = int(slot_id.split("-")[2]) if self._is_tb(slot_id) else -1
            later = [s for s in self.results if s.startswith(grp + "-tb-")
                     and int(s.split("-")[2]) > n]
            if later or ko_played:
                raise ValueError("downstream %s already played — void it first"
                                 % (later or ko_played)[0])
        elif slot_id.startswith("ko-sf"):
            down = [k for k in ("ko-final", "ko-bronze") if k in self.results]
            if down:
                raise ValueError("downstream %s already played — void it first" % down[0])
        del self.results[slot_id]

    # -- derivation ------------------------------------------------------------------------------
    def _table(self, k):
        wins = {e: 0 for e in self.groups[k]}
        diff = dict(wins)
        for sid, (kk, a, b) in self._match.items():
            res = self.results.get(sid)
            if kk != k or res is None:
                continue
            loser = b if res.winner == a else a
            wl, ll = res.legs
            wins[res.winner] += 1
            diff[res.winner] += wl - ll
            diff[loser] += ll - wl
        return wins, diff

    def _h2h_orders(self, block, k):
        """Same rule as RoundRobin._h2h_orders: only an order of the WHOLE block counts."""
        counts = {e: 0 for e in block}
        for a, b in itertools.combinations(block, 2):
            w = next((r.winner for sid, (kk, x, y) in self._match.items()
                      if kk == k and {x, y} == {a, b} and (r := self.results.get(sid))), None)
            if w is None:
                return None
            counts[w] += 1
        if len(set(counts.values())) != len(block):
            return None
        return sorted(block, key=lambda e: -counts[e])

    def _split(self, block, k):
        """A (wins, diff) block -> ordered sub-blocks; a sub-block of 2+ is still tied (seed order)."""
        if len(block) == 1:
            return [block]
        by_h2h = self._h2h_orders(block, k)
        if by_h2h is not None:
            return [[e] for e in by_h2h]
        if all(e in self.avg for e in block):
            srt = sorted(block, key=lambda e: (-self.avg[e], self._seed[e]))
            return [list(g) for _v, g in itertools.groupby(srt, key=lambda e: self.avg[e])]
        return [block]

    def _decide(self, k, block, need):
        """Decider ladder for `need` of `block` (seed order) above the cut.
        Returns (above or None, chain [(sid, a, b, winner)], pending Slot or None)."""
        best = need <= len(block) - need
        remaining, picked, chain = list(block), [], []
        for _ in range(need if best else len(block) - need):
            holder = remaining[-1] if best else remaining[0]
            for e in (list(reversed(remaining[:-1])) if best else remaining[1:]):
                a, b = sorted((holder, e), key=self._seed.__getitem__)
                sid = "g%d-tb-%d" % (k, len(chain))
                res = self.results.get(sid)
                w = res.winner if res is not None and res.winner in (a, b) else None
                chain.append((sid, a, b, w))
                if w is None:
                    return None, chain, Slot(sid, a, b, 1, False)
                holder = w if best else (b if w == a else a)
            picked.append(holder)
            remaining.remove(holder)
        above = picked if best else [e for e in block if e not in picked]
        return sorted(above, key=self._seed.__getitem__), chain, None

    def _group_view(self, k):
        wins, diff = self._table(k)
        srt = sorted(self.groups[k], key=lambda e: (-wins[e], -diff[e], self._seed[e]))
        done = all(sid in self.results for sid, (kk, _a, _b) in self._match.items() if kk == k)
        order, chain, pending, tied, lo = [], [], None, set(), 0
        for _key, grp in itertools.groupby(srt, key=lambda e: (wins[e], diff[e])):
            for blk in self._split(list(grp), k):
                hi = lo + len(blk)
                if done and self.cut is not None and lo < self.cut < hi:
                    above, chain, pending = self._decide(k, blk, self.cut - lo)
                    if above is None:
                        tied = set(blk)
                        order.extend(blk)
                    else:
                        order.extend(above + [e for e in blk if e not in above])
                else:
                    order.extend(blk)
                lo = hi
        return {"order": order, "wins": wins, "diff": diff, "done": done, "chain": chain,
                "pending": pending, "tied": tied}

    def _ko_view(self, orders):
        n = len(self.seed_order)
        if n == 3:
            r = orders[0]
            pairs = [("ko-sf0", r[1], r[2])]
        elif n <= 5:
            r = orders[0]
            pairs = [("ko-sf0", r[0], r[3]), ("ko-sf1", r[1], r[2])]
        else:
            ga, gb = orders
            pairs = [("ko-sf0", ga[0], gb[1]), ("ko-sf1", gb[0], ga[1])]
        slots, win, lose = [], {}, {}

        def add(sid, a, b, legs, flag=False):
            slots.append(Slot(sid, a, b, legs, legs >= 2, flag))
            res = self.results.get(sid)
            if a is not None and b is not None and res is not None and res.winner in (a, b):
                win[sid], lose[sid] = res.winner, (b if res.winner == a else a)

        for sid, a, b in pairs:
            add(sid, a, b, self.ko_legs_to_win, self.seed_adv_semis)
        if "ko-bronze" in self.ko_ids:
            add("ko-bronze", lose.get("ko-sf0"), lose.get("ko-sf1"), self.ko_legs_to_win)
        top = orders[0][0] if n == 3 else win.get("ko-sf0")
        add("ko-final", top, win.get("ko-sf0" if n == 3 else "ko-sf1"), self.final_legs_to_win)
        return {"slots": slots, "win": win, "lose": lose}

    def _view(self):
        groups = [self._group_view(k) for k in range(len(self.groups))]
        applied = {sid for sid in self._match if sid in self.results}
        for gv in groups:
            applied |= {sid for sid, _a, _b, w in gv["chain"] if w is not None}
        stage_done = all(gv["done"] and gv["pending"] is None for gv in groups)
        ko = self._ko_view([gv["order"] for gv in groups]) if stage_done else None
        if ko:
            applied |= set(ko["win"])
        return {"groups": groups, "stage_done": stage_done, "ko": ko,
                "ignored": sorted(set(self.results) - applied)}

    def _open_slots(self, v):
        out = [Slot(sid, a, b, self.legs_to_win, self.legs_to_win >= 2)
               for sid, _k, _r, a, b in self.schedule if sid not in self.results]
        out += [gv["pending"] for gv in v["groups"] if gv["pending"] is not None]
        if v["ko"]:
            out += [s for s in v["ko"]["slots"] if s.a is not None and s.b is not None
                    and s.slot_id not in v["ko"]["win"]]
        return out

    # -- outputs ---------------------------------------------------------------------------------
    def playable_slots(self, busy=None):
        return _ready(self._open_slots(self._view()), busy)

    def playable_matches(self, busy=None):
        return _disjoint(self.playable_slots(), busy)

    def next_match(self):
        slots = self.playable_slots()
        return slots[0] if slots else None

    def retire(self, entrant_id: str):
        """One WAVE of walkovers. PURE — records nothing. Caller records each Result then calls
        again until []. Knockout slots appear only once the group stage is done, so a caller that
        retires an entrant earlier must call again once the knockout seats them."""
        out = []
        for s in self._open_slots(self._view()):
            if entrant_id in (s.a, s.b) and s.a is not None and s.b is not None:
                out.append(Result(s.slot_id, s.b if s.a == entrant_id else s.a, (0, 0)))
        return out

    def byes(self):
        v = self._view()
        if len(self.seed_order) == 3 and v["ko"]:
            return [("ko-final", v["groups"][0]["order"][0])]
        return []

    def is_complete(self):
        ko = self._view()["ko"]
        return bool(ko) and all(k in ko["win"] for k in ("ko-final", "ko-bronze")
                                if k in self.ko_ids)

    def standings(self):
        v = self._view()
        ko = v["ko"]
        pos = {e: (i, k) for k, gv in enumerate(v["groups"]) for i, e in enumerate(gv["order"])}
        # wins / losses / leg_diff are GROUP-STAGE columns (the watch page and lobby print them
        # under each group's table); knockout progress is carried by rank alone.
        wins = {e: 0 for e in self.seed_order}
        losses = dict(wins)
        diff = {e: d for gv in v["groups"] for e, d in gv["diff"].items()}
        for sid, (_k, a, b) in self._match.items():
            if sid in self.results:
                w = self.results[sid].winner
                wins[w] += 1
                losses[b if w == a else a] += 1
        tier = {e: 4 for e in self.seed_order}  # 4 = out in the group stage (or not decided yet)
        if ko:
            for s in ko["slots"]:
                for e in (s.a, s.b):
                    if e is not None and s.slot_id != "ko-bronze":
                        tier[e] = min(tier[e], 0)
            for sid in ("ko-sf0", "ko-sf1"):
                if sid in ko["lose"]:
                    tier[ko["lose"][sid]] = 2
            for sid, (tw, tl) in (("ko-final", (0, 1)), ("ko-bronze", (2, 3))):
                if sid in ko["win"]:
                    tier[ko["win"][sid]], tier[ko["lose"][sid]] = tw, tl
        tied = set().union(*(gv["tied"] for gv in v["groups"]))
        done = self.is_complete()
        rows = sorted(self.seed_order, key=lambda e: (tier[e], pos[e]))
        return [{"entrant": e, "rank": i + 1, "wins": wins[e], "losses": losses[e],
                 "leg_diff": diff[e], "group": pos[e][1], "group_rank": pos[e][0] + 1,
                 "note": ("winner" if done and i == 0 else
                          "TBD — deciding leg" if e in tied else "")}
                for i, e in enumerate(rows)]

    def state(self):
        v = self._view()
        ko = v["ko"]
        ko_slots = {s.slot_id: s for s in (ko["slots"] if ko else [])}
        return {"format": self.name,
                "groups": [list(g) for g in self.groups],
                "schedule": [{"slot_id": sid, "group": k, "round": r, "a": a, "b": b}
                             for sid, k, r, a, b in self.schedule],
                "results": {k: {"winner": r.winner, "legs": list(r.legs)}
                            for k, r in self.results.items()},
                "tiebreak_stats": dict(sorted(self.avg.items())),
                "group_order": [gv["order"] for gv in v["groups"]],
                "deciders": [{"slot_id": sid, "group": k, "a": a, "b": b, "winner": w}
                             for k, gv in enumerate(v["groups"]) for sid, a, b, w in gv["chain"]],
                "knockout": [{"slot_id": sid,
                              "a": ko_slots[sid].a if sid in ko_slots else None,
                              "b": ko_slots[sid].b if sid in ko_slots else None,
                              "legs_to_win": (self.final_legs_to_win if sid == "ko-final"
                                              else self.ko_legs_to_win),
                              "higher_seed_starts": sid.startswith("ko-sf") and self.seed_adv_semis,
                              "winner": ko["win"].get(sid) if ko else None}
                             for sid in self.ko_ids],
                "byes": self.byes(), "ignored_results": v["ignored"],
                "standings": self.standings(), "complete": self.is_complete()}


PLAYOFF_SIZES = (0, 2, 4, 8)     # 0 = no playoffs: the table leader wins
_PO, _BRONZE = "po-", "po-bronze"


class OpenPool:
    """One pool for an evening where people come and go, then playoffs whose size is picked on the
    evening.

    Pool: every pair meets at most once, in any order; a new entrant can join at any time, and
    whoever leaves stops being offered (their played matches stand, nobody is given a win). The
    pool never ends by itself: start_playoffs closes it, with a bracket (2, 4 or 8) or by crowning
    the leader (0). Everything but the entrants is derived from the results, whose order is the
    order they were played in.

    Table: enough games (2, once anyone has 2) -> win rate -> wins -> leg difference per game ->
    the match between two who are still level -> who joined first."""
    name = "open_pool"

    def __init__(self, ordered: list[str], legs_to_win: int, final_legs_to_win=None):
        if len(ordered) < 2:
            raise ValueError("need at least 2 entrants")
        if len(set(ordered)) != len(ordered):
            raise ValueError("duplicate entrant")
        self.entrants = list(ordered)                   # in the order they joined
        self.legs_to_win = int(legs_to_win)
        self.left: set[str] = set()
        self.results: dict[str, Result] = {}            # in the order they were played
        self.playoff_size: int | None = None            # None = still in the pool
        self.playoff_seeds: list[str] = []
        self.bronze = False
        self.bracket: SingleElim | None = None

    @property
    def phase(self) -> str:
        return "pool" if self.playoff_size is None else "playoffs"

    # -- who plays -------------------------------------------------------------------------------
    def add_entrant(self, entrant_id: str) -> None:
        if self.phase != "pool":
            raise ValueError("the playoffs have started — nobody can join any more")
        if entrant_id in self.entrants:
            raise ValueError("duplicate entrant")
        self.entrants.append(entrant_id)

    def retire_entrant(self, entrant_id: str) -> None:
        if entrant_id not in self.entrants:
            raise ValueError("unknown entrant %s" % entrant_id)
        self.left.add(entrant_id)

    def return_entrant(self, entrant_id: str) -> None:
        self.left.discard(entrant_id)

    def still_in(self, entrant_id: str) -> bool:
        """True while a match can still come up for this entrant."""
        if self.phase == "pool":
            return entrant_id not in self.left
        if self.bracket is None or entrant_id not in self.playoff_seeds:
            return False
        lost = [sid for sid, res in self.bracket.results.items()
                if entrant_id in self.bracket._pair(*self.bracket._parse(sid))
                and res.winner != entrant_id]
        if not lost:
            return not self.bracket.is_complete()
        return self.bronze and _BRONZE not in self.results and lost[0] != self.bracket._final_id()

    # -- the pool --------------------------------------------------------------------------------
    def _pool_pair(self, slot_id: str) -> tuple[str, str] | None:
        parts = slot_id.split("-")
        if len(parts) != 3 or parts[0] != "pool" or not (parts[1].isdigit() and parts[2].isdigit()):
            return None
        i, j = int(parts[1]), int(parts[2])
        return (self.entrants[i], self.entrants[j]) if i < j < len(self.entrants) else None

    def _games(self) -> list[tuple[str, str, Result]]:
        """(winner, loser, result) of every pool match, in the order they were played."""
        out = []
        for sid, res in self.results.items():
            pair = self._pool_pair(sid)
            if pair is not None:
                out.append((res.winner, pair[1] if res.winner == pair[0] else pair[0], res))
        return out

    def played(self) -> dict[str, int]:
        n = dict.fromkeys(self.entrants, 0)
        for w, l, _res in self._games():
            n[w] += 1
            n[l] += 1
        return n

    def _pool_slots(self) -> list[Slot]:
        games = self._games()
        played, last = self.played(), dict.fromkeys(self.entrants, 0)
        for k, (w, l, _res) in enumerate(games, 1):
            last[w] = last[l] = k
        just = set(games[-1][:2]) if games else set()
        rows = []
        for (i, a), (j, b) in itertools.combinations(enumerate(self.entrants), 2):
            sid = "pool-%d-%d" % (i, j)
            if sid in self.results or a in self.left or b in self.left:
                continue
            # fewest games first, nobody twice in a row, then whoever has waited longest
            key = (played[a] + played[b], max(played[a], played[b]), (a in just) + (b in just),
                   last[a] + last[b], i, j)
            rows.append((key, Slot(sid, a, b, self.legs_to_win, self.legs_to_win >= 2)))
        return [s for _key, s in sorted(rows, key=lambda r: r[0])]

    def table(self) -> list[dict]:
        """The pool's table, everybody in it, whoever left included."""
        played = self.played()
        wins, diff = dict.fromkeys(self.entrants, 0), dict.fromkeys(self.entrants, 0)
        met = {}
        for w, l, res in self._games():
            wins[w] += 1
            diff[w] += res.legs[0] - res.legs[1]
            diff[l] += res.legs[1] - res.legs[0]
            met[frozenset((w, l))] = w
        need = min(2, max(played.values()))

        def level(e):
            n = played[e] or 1
            return (played[e] < need, -Fraction(wins[e], n), -wins[e], -Fraction(diff[e], n))

        order = []
        for _k, grp in itertools.groupby(sorted(self.entrants, key=level), key=level):
            block = list(grp)                            # sorted() is stable: who joined first
            if len(block) == 2 and met.get(frozenset(block)) == block[1]:
                block.reverse()
            order.extend(block)
        return [{"entrant": e, "rank": i + 1, "wins": wins[e], "losses": played[e] - wins[e],
                 "played": played[e], "win_pct": round(100 * wins[e] / (played[e] or 1)),
                 "leg_diff": diff[e], "qualified": played[e] >= need, "left": e in self.left,
                 "note": ""}
                for i, e in enumerate(order)]

    def seeds(self) -> list[str]:
        """Who the playoffs would take, best first: the table without whoever left."""
        return [r["entrant"] for r in self.table() if not r["left"]]

    # -- the playoffs ----------------------------------------------------------------------------
    def start_playoffs(self, size: int, legs_to_win: int, final_legs_to_win: int | None = None,
                       bronze: bool = False, seeds: list[str] | None = None) -> None:
        """Close the pool. `seeds` (as journaled) wins over the table, so a refold can never seat
        the bracket differently."""
        if self.phase != "pool":
            raise ValueError("the playoffs have already started")
        if size not in PLAYOFF_SIZES:
            raise ValueError("playoffs are for the top 2, 4 or 8")
        if int(legs_to_win) < 1:
            raise ValueError("legs_to_win must be at least 1")
        if size == 0 and not self._games():
            raise ValueError("play a match first")
        picked = list(self.seeds() if seeds is None else seeds)[:size or 1]
        if len(picked) < (size or 1):
            raise ValueError("not enough players for the top %d" % (size or 1))
        if len(set(picked)) != len(picked) or not set(picked) <= set(self.entrants):
            raise ValueError("the playoffs need players of this pool, each once")
        if bronze and size < 4:
            raise ValueError("a match for third place needs the top 4 or more")
        if size:
            self.bracket = SingleElim(picked, legs_to_win, final_legs_to_win)
        self.playoff_size, self.playoff_seeds, self.bronze = size, picked, bool(bronze)

    def _bronze_pair(self) -> tuple[str | None, str | None]:
        """The two beaten semi-finalists, None while a semi-final is open."""
        br = self.bracket
        if br is None:
            return None, None
        out: list[str | None] = []
        for m in (0, 1):
            res = br.results.get("se-r%d-m%d" % (br.n_rounds - 1, m))
            a, b = br._pair(br.n_rounds - 1, m)
            out.append(None if res is None else (b if res.winner == a else a))
        return out[0], out[1]

    def _playoff_slots(self) -> list[Slot]:
        if self.bracket is None:
            return []
        out = [replace(s, slot_id=_PO + s.slot_id) for s in self.bracket.playable_slots()]
        if self.bronze and _BRONZE not in self.results:
            a, b = self._bronze_pair()
            legs = self.bracket.legs_to_win
            at = next((i for i, s in enumerate(out)
                       if s.slot_id == _PO + self.bracket._final_id()), len(out))
            out.insert(at, Slot(_BRONZE, a, b, legs, legs >= 2))     # the final comes last
        return out

    # -- the format interface --------------------------------------------------------------------
    def playable_slots(self, busy=None):
        return _ready(self._pool_slots() if self.phase == "pool" else self._playoff_slots(), busy)

    def playable_matches(self, busy=None):
        return _disjoint(self.playable_slots(), busy)

    def next_match(self):
        slots = self.playable_slots()
        return slots[0] if slots else None

    def record_result(self, res: Result) -> None:
        sid = res.slot_id
        if sid in self.results:
            raise ValueError("slot already has a result: %s" % sid)
        pair = self._pool_pair(sid)
        if pair is not None and self.phase == "pool":
            if res.winner not in pair:
                raise ValueError("winner %s not in slot %s" % (res.winner, sid))
        elif sid == _BRONZE and self.bronze:
            if res.winner is None or res.winner not in self._bronze_pair():
                raise ValueError("winner %s not in slot %s" % (res.winner, sid))
        elif sid.startswith(_PO + "se-") and self.bracket is not None:
            self.bracket.record_result(replace(res, slot_id=sid[len(_PO):]))
        else:
            raise ValueError("unknown slot %s" % sid)
        self.results[sid] = res

    def void_result(self, slot_id: str) -> None:
        if slot_id not in self.results:
            raise ValueError("no result at %s" % slot_id)
        if slot_id.startswith(_PO + "se-") and self.bracket is not None:
            inner = slot_id[len(_PO):]
            semi = self.bracket._parse(inner)[0] == self.bracket.n_rounds - 1
            if semi and _BRONZE in self.results:
                raise ValueError("downstream %s already played — void it first" % _BRONZE)
            self.bracket.void_result(inner)
        elif slot_id != _BRONZE and self.phase != "pool":
            raise ValueError("the playoffs have started — the pool's results stand")
        del self.results[slot_id]

    def retire(self, entrant_id: str):
        """One WAVE of walkovers, in the playoffs only. PURE — records nothing."""
        return [Result(s.slot_id, s.b if s.a == entrant_id else s.a, (0, 0))
                for s in self._playoff_slots() if s.a is not None and s.b is not None
                and entrant_id in (s.a, s.b)]

    def byes(self):
        return []

    def is_complete(self):
        if self.phase == "pool":
            return False
        if self.bracket is None:
            return True                                  # the leader was crowned
        return self.bracket.is_complete() and (not self.bronze or _BRONZE in self.results)

    def standings(self):
        """The pool's table; once the playoffs run, the bracket's order on top of it."""
        rows = self.table()
        if self.phase == "pool":
            return rows
        if self.bracket is None:
            top = list(self.playoff_seeds)
        else:
            top = [r["entrant"] for r in self.bracket.standings()]
            if _BRONZE in self.results:
                a, b = self._bronze_pair()
                third = self.results[_BRONZE].winner
                fourth = b if third == a else a
                top = [e for e in top if e not in (a, b)]
                top[2:2] = [e for e in (third, fourth) if e is not None]
        by_id = {r["entrant"]: r for r in rows}
        order = top + [r["entrant"] for r in rows if r["entrant"] not in top]
        done = self.is_complete()
        return [{**by_id[e], "rank": i + 1, "note": "winner" if done and i == 0 else ""}
                for i, e in enumerate(order)]

    def state(self):
        br = self.bracket
        results = {k: {"winner": v.winner, "legs": list(v.legs)} for k, v in self.results.items()}
        a, b = self._bronze_pair() if self.bronze else (None, None)
        return {"format": self.name, "phase": self.phase,
                "results": {k: v for k, v in results.items() if not k.startswith(_PO)},
                "open_pairs": len(_ready(self._pool_slots())) if self.phase == "pool" else 0,
                "playoffs": None if self.playoff_size is None else {
                    "size": self.playoff_size, "seeds": list(self.playoff_seeds),
                    "legs_to_win": br.legs_to_win if br else None,
                    "final_legs_to_win": br.final_legs_to_win if br else None,
                    "n_rounds": br.n_rounds if br else 0,
                    "rounds": br.rounds if br else [],
                    "results": {k: v for k, v in results.items() if k.startswith(_PO)},
                    "bronze": self.bronze, "bronze_pair": [a, b]},
                "complete": self.is_complete()}


def make_format(name: str, ordered: list[str], legs_to_win: int, final_legs_to_win=None,
                **params) -> "Engine":
    for cls in _FORMATS:
        if cls.name == name:
            return cls(ordered, legs_to_win, final_legs_to_win, **params)
    raise ValueError("unknown format: %s" % name)


_FORMATS = [SingleElim, RoundRobin, DoubleElim, GroupKnockout, OpenPool]
# A running format: whichever of these make_format built.
Engine = SingleElim | RoundRobin | DoubleElim | GroupKnockout | OpenPool
# The offline trainer's tournaments; group_knockout is ocdarts.com's online cups only.
OFFLINE_FORMATS = ("single_elim", "round_robin", "double_elim", "open_pool")
