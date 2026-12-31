"""Pure tournament format engine. stdlib ONLY — no trainer imports, no I/O, no clock,
no randomness. Folds results into bracket state and says who plays next; ocdarts.com later
reuses this module verbatim for online tournaments, so keep it host-agnostic."""
from __future__ import annotations

import functools
import heapq
import itertools
import re
from collections import Counter
from collections.abc import Mapping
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
    a2: str | None = None  # doubles: a plays with a2, b with b2
    b2: str | None = None

    @property
    def entrants(self) -> tuple[str, ...]:
        """Everybody in it, in the order they throw: a, b and in doubles then their partners."""
        return tuple(e for e in (self.a, self.b, self.a2, self.b2) if e is not None)


@dataclass(frozen=True)
class Result:
    slot_id: str
    winner: str            # entrant_id
    legs: tuple            # (winner_legs, loser_legs); walkovers use (0, 0)


def _ready(slots, busy=None) -> list:
    """Slots with both entrants known and none busy, in the given order."""
    out = set(busy or ())
    return [s for s in slots if s.a is not None and s.b is not None and not out & set(s.entrants)]


def _disjoint(slots, busy=None) -> list:
    """Slots with both entrants known, none busy, pairwise disjoint — greedily, in the given order."""
    taken = set(busy or ())
    out = []
    for s in slots:
        if s.a is None or s.b is None or taken & set(s.entrants):
            continue
        out.append(s)
        taken |= set(s.entrants)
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
        self.seed_order = list(ordered)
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
        # out in the same round: as they were seeded, not by where they stood in the bracket
        rows = sorted(reach.items(), key=lambda kv: (-kv[1], self.seed_order.index(kv[0])))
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
        # the deciding legs too: the schedule is done without them
        out += [Result(s.slot_id, str(s.b if s.a == entrant_id else s.a), (0, 0)) for s in self.playable_slots()
                if s.slot_id.startswith("rr-tb") and entrant_id in (s.a, s.b)]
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


def _group_schedule(groups: list[list[str]]) -> list[tuple]:
    """(slot_id, group, round, a, b) in play order, the groups taking turns round by round."""
    out: list[tuple] = []
    per_group = [_group_rounds(len(g)) for g in groups]
    count = [0] * len(groups)
    for r in range(max(len(x) for x in per_group)):
        for k, rounds in enumerate(per_group):
            for i, j in (rounds[r] if r < len(rounds) else []):
                out.append(("g%d-m%d" % (k, count[k]), k, r, groups[k][i], groups[k][j]))
                count[k] += 1
    return out


class _GroupTable:
    """Who stands where in a round-robin group: wins -> leg difference -> the match between those
    still level (only when it orders all of them) -> the better average.

    A class that uses it has `groups` (lists of entrants), `_match` {slot_id: (group, a, b)},
    `results`, `_seed` {entrant: place in the draw} and `_averages()`."""
    groups: list[list[str]]
    results: dict[str, Result]
    _match: dict[str, tuple[int, str, str]]
    _seed: dict[str, int]

    def _averages(self) -> dict[str, float]:
        """{entrant: three-dart average}, without those who have none."""
        raise NotImplementedError

    def _form(self) -> Mapping[str, Fraction | float]:
        """What orders players who are level after everything else: the average, or whatever stands
        for it where averages do not compare."""
        return self._averages()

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
        form = self._form()
        if all(e in form for e in block):
            srt = sorted(block, key=lambda e: (-form[e], self._seed[e]))
            return [list(g) for _v, g in itertools.groupby(srt, key=lambda e: form[e])]
        return [block]


class GroupKnockout(_GroupTable):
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
        self.schedule = _group_schedule(self.groups)
        self._match = {sid: (k, a, b) for sid, k, _r, a, b in self.schedule}
        two = n != 3
        self.ko_ids = (["ko-sf0"] + (["ko-sf1"] if two else [])
                       + (["ko-bronze"] if self.bronze and two else []) + ["ko-final"])
        self.results: dict[str, Result] = {}
        self.avg: dict[str, float] = {}

    # -- inputs ----------------------------------------------------------------------------------
    def _averages(self) -> dict[str, float]:
        return self.avg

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


PLAYOFF_MAX = 8                  # with more, most of them would rest in the first round
_PO, _BRONZE = "po-", "po-bronze"


class Pool:
    """An evening where people come and go: what a pool of singles and one of doubles share. Every
    match gives each person in it a win or a loss, and one table of persons orders them. The pool
    never ends by itself: start_playoffs closes it, or crowns the leader (0).

    Everything but the entrants is derived from the results, whose order is the order they were
    played in, and the match totals.

    Table: win rate, over at least `_need` games, so that a short run does not lead -> wins -> leg
    difference per game -> the matches between all who are still level (singles, and only when they
    order all of them) -> the better average -> who beat the better players -> who met the better
    players -> who joined first. With a handicap averages do not compare: there the last figure before
    who joined first is the average against the start it was played from (`by_start`).

    Somebody can be away for a while: no match is suggested for them, and nothing else changes."""
    name = ""
    FEWEST = 2                    # people a match takes
    OWN_MATCHES = True            # the matches between level players order them

    def __init__(self, ordered: list[str], legs_to_win: int, final_legs_to_win=None, *,
                 handicap: bool = False, by_start: bool = False):
        if len(ordered) < self.FEWEST:
            raise ValueError("need at least %d entrants" % self.FEWEST)
        if len(set(ordered)) != len(ordered):
            raise ValueError("duplicate entrant")
        self.entrants = list(ordered)                   # in the order they joined
        self.legs_to_win = int(legs_to_win)
        self.handicap = bool(handicap)
        self.by_start = bool(by_start)
        self.left: set[str] = set()
        self.away: set[str] = set()                     # still in the pool, not at the board
        self.results: dict[str, Result] = {}            # in the order they were played
        self.totals: dict[str, dict[str, tuple[int, int]]] = {}     # slot -> entrant -> points, darts
        self.starts: dict[str, dict[str, int]] = {}     # slot -> entrant -> the start they had in it
        self.playoff_size: int | None = None            # None = still in the pool
        self.playoff_seeds: list[str] = []
        self.bronze = False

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
        self.away.discard(entrant_id)

    def return_entrant(self, entrant_id: str) -> None:
        self.left.discard(entrant_id)
        self.away.discard(entrant_id)

    def set_away(self, entrant_id: str, away: bool) -> None:
        """Away for a while, or back. In the pool only: a bracket waits for its players."""
        if entrant_id not in self.entrants or entrant_id in self.left:
            raise ValueError("unknown entrant %s" % entrant_id)
        if self.phase == "pool":
            (self.away.add if away else self.away.discard)(entrant_id)

    def _here(self) -> list[str]:
        """Who can be given a match now, in the order they joined."""
        return [e for e in self.entrants if e not in self.left and e not in self.away]

    # -- what the two kinds say themselves -------------------------------------------------------
    def _sides(self, slot_id: str) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
        """Who plays whom in a pool match; None = not the id of one."""
        raise NotImplementedError

    def _pool_slots(self) -> list[Slot]:
        raise NotImplementedError

    def _playoff_slots(self) -> list[Slot]:
        raise NotImplementedError

    def is_complete(self) -> bool:
        raise NotImplementedError

    def _playoffs_state(self) -> dict:
        raise NotImplementedError

    # -- the matches -----------------------------------------------------------------------------
    def games(self) -> list[tuple[tuple[str, ...], tuple[str, ...], Result]]:
        """(winners, losers, result) of every pool match, in the order they were played."""
        out = []
        for sid, res in self.results.items():
            sides = self._sides(sid)
            if sides is not None:
                a, b = sides
                out.append((a, b, res) if res.winner in a else (b, a, res))
        return out

    def played(self) -> dict[str, int]:
        n = dict.fromkeys(self.entrants, 0)
        for w, l, _res in self.games():
            for e in w + l:
                n[e] += 1
        return n

    def playable_slots(self, busy=None):
        return _ready(self._pool_slots() if self.phase == "pool" else self._playoff_slots(), busy)

    def playable_matches(self, busy=None):
        return _disjoint(self.playable_slots(), busy)

    def next_match(self):
        slots = self.playable_slots()
        return slots[0] if slots else None

    def open_slot(self, slot_id: str) -> Slot | None:
        """The match with this id, if it can be started now."""
        return next((s for s in self.playable_slots() if s.slot_id == slot_id), None)

    def add_totals(self, slot_id: str, totals: dict, starts: dict[str, int] | None = None) -> None:
        """Points and darts of a played match, counted by the game: {entrant: (points, darts)}, and
        the start each had in it."""
        self.totals[slot_id] = {e: (int(p), int(d)) for e, (p, d) in totals.items()
                                if e in self.entrants}
        self.starts[slot_id] = dict(starts or {})

    def byes(self):
        return []

    # -- the table -------------------------------------------------------------------------------
    def _need(self, played: dict[str, int]) -> int:
        """The fewest games a win rate is taken over: 2 once anybody has 2, 3 once most have 4."""
        if max(played.values()) < 2:
            return max(played.values())
        n = sorted(played[e] for e in self.entrants if played[e] and e not in self.left)
        return min(3, max(2, n[len(n) // 2] - 1)) if n else 2

    def _averages(self) -> dict[str, float]:
        """The pool matches' three-dart average; whoever has no counted darts there has none."""
        out = {}
        for e in self.entrants:
            rows = [t[e] for sid, t in self.totals.items() if e in t and self._sides(sid)]
            darts = sum(d for _p, d in rows)
            if darts:
                out[e] = 3.0 * sum(p for p, _d in rows) / darts
        return out

    def _form(self) -> dict[str, Fraction]:
        """How much of a leg each dart of the pool was worth: the average against the start of each
        match, which can change when somebody leaves and comes back."""
        out = {}
        for e in self.entrants:
            rows = [(*t[e], self.starts[sid][e]) for sid, t in self.totals.items()
                    if e in t and self._sides(sid) and self.starts.get(sid, {}).get(e)]
            darts = sum(d for _p, d, _s in rows)
            if darts:
                out[e] = sum((Fraction(p, s) for p, _d, s in rows), Fraction(0)) / darts
        return out

    def _ranked(self) -> tuple[list[list[str]], dict[str, dict]]:
        """(the order, as blocks: whoever shares one is level after every rule, in the order they
        joined; each player's numbers)."""
        games, played = self.games(), self.played()
        need, avg = self._need(played), self._averages()
        wins, diff = dict.fromkeys(self.entrants, 0), dict.fromkeys(self.entrants, 0)
        beat: dict[str, list[str]] = {e: [] for e in self.entrants}
        lost_to: dict[str, list[str]] = {e: [] for e in self.entrants}
        for w, l, res in games:
            for e in w:
                wins[e] += 1
                diff[e] += res.legs[0] - res.legs[1]
                beat[e].extend(l)
            for e in l:
                diff[e] += res.legs[1] - res.legs[0]
                lost_to[e].extend(w)
        rate = {e: Fraction(wins[e], max(played[e], need, 1)) for e in self.entrants}
        form = self._form() if self.handicap and self.by_start else {}
        by_form: set[str] = set()                       # whom only the average against the start orders

        def strength(who: list[str]):
            return sum(rate[o] for o in who) / len(who) if who else Fraction(0)

        def level(e):
            n = played[e] or 1
            return (not played[e], -rate[e], -wins[e], -Fraction(diff[e], n))

        def split(block: list[str]) -> list[list[str]]:
            if len(block) == 1:
                return [block]
            won = {e: sum(o in beat[e] for o in block) for e in block}
            all_met = sum(won.values()) == len(block) * (len(block) - 1) // 2
            if self.OWN_MATCHES and all_met and len(set(won.values())) == len(block):
                return [[e] for e in sorted(block, key=lambda e: -won[e])]
            by_avg = not self.handicap and all(e in avg for e in block)

            has_form = all(e in form for e in block)

            def met(e):
                return -avg[e] if by_avg else 0, -strength(beat[e]), -strength(beat[e] + lost_to[e])

            def then(e):
                return *met(e), -form[e] if has_form else 0
            if has_form:
                for _k, g in itertools.groupby(sorted(block, key=met), key=met):
                    same = list(g)
                    if len({form[e] for e in same}) > 1:
                        by_form.update(same)
            parts = [list(g) for _k, g in itertools.groupby(sorted(block, key=then), key=then)]
            return [block] if len(parts) == 1 else [b for part in parts for b in split(part)]

        blocks = [b for _k, g in itertools.groupby(sorted(self.entrants, key=level), key=level)
                  for b in split(list(g))]
        return blocks, {e: {"wins": wins[e], "losses": played[e] - wins[e], "played": played[e],
                            "win_pct": round(100 * wins[e] / (played[e] or 1)), "leg_diff": diff[e],
                            "qualified": played[e] >= need,
                            **({"avg": round(avg[e], 1)} if e in avg else {}),
                            **({"by_start": True} if e in by_form else {})}
                        for e in self.entrants}

    def table(self) -> list[dict]:
        """The pool's table, everybody in it, whoever left after a match included."""
        blocks, numbers = self._ranked()
        return [{"entrant": e, "rank": i, **numbers[e], "left": e in self.left, "note": ""}
                for i, e in enumerate((e for b in blocks for e in b if e not in self.left
                                       or numbers[e]["played"] or e in self.playoff_seeds), 1)]

    def level(self) -> list[list[int]]:
        """Who is level after every rule, block by block, as places in seeds(): only who joined
        first orders them. Before the first match everybody is, and that says nothing."""
        out, at = [], 0
        for b in self._ranked()[0] if self.games() else []:
            n = sum(e not in self.left for e in b)
            if n > 1:
                out.append(list(range(at, at + n)))
            at += n
        return out

    def seeds(self) -> list[str]:
        """Who the playoffs would take, best first: the table without whoever left."""
        return [r["entrant"] for r in self.table() if not r["left"]]

    # -- the playoffs ----------------------------------------------------------------------------
    def _seeded(self, size: int, legs_to_win: int, seeds: list[str] | None) -> list[str]:
        """Who the playoffs take, best first, or a refusal. `seeds` (as journaled) wins over the
        table, so a refold can never seat them differently."""
        if self.phase != "pool":
            raise ValueError("the playoffs have already started")
        if int(legs_to_win) < 1:
            raise ValueError("legs_to_win must be at least 1")
        if size == 0 and not self.games():
            raise ValueError("play a match first")
        picked = list(self.seeds() if seeds is None else seeds)[:size or 1]
        if len(picked) < (size or 1):
            raise ValueError("not enough players for the top %d" % (size or 1))
        if len(set(picked)) != len(picked) or not set(picked) <= set(self.entrants):
            raise ValueError("the playoffs need players of this pool, each once")
        self.away.clear()                                # whoever was away keeps their place
        return picked

    def _in_order(self, top: list[str], winners: int = 1) -> list[dict]:
        """The table with `top` on top of it."""
        by_id = {r["entrant"]: r for r in self.table()}
        order = top + [e for e in by_id if e not in top]
        done = self.is_complete()
        return [{**by_id[e], "rank": i + 1, "note": "winner" if done and i < winners else ""}
                for i, e in enumerate(order)]

    def state(self):
        results = {k: {"winner": v.winner, "legs": list(v.legs)} for k, v in self.results.items()}
        pool = self.phase == "pool"
        return {"format": self.name, "phase": self.phase,
                "results": {k: v for k, v in results.items() if not k.startswith(_PO)},
                "open_pairs": len(_ready(self._pool_slots())) if pool else 0,
                "away": [e for e in self.entrants if e in self.away],
                "need": self._need(self.played()), "level": self.level() if pool else [],
                "playoffs": None if pool else {
                    "size": self.playoff_size, "seeds": list(self.playoff_seeds),
                    "results": {k: v for k, v in results.items() if k.startswith(_PO)},
                    "bronze": self.bronze, **self._playoffs_state()},
                "complete": self.is_complete()}


class OpenPool(Pool):
    """One pool of singles, then playoffs whose size is picked on the evening: every pair meets at
    most once, in any order; a new entrant can join at any time, and whoever leaves stops being
    offered (their played matches stand, nobody is given a win). start_playoffs seats a bracket for
    2 to 8 or crowns the leader (0)."""
    name = "open_pool"

    def __init__(self, ordered: list[str], legs_to_win: int, final_legs_to_win=None, *,
                 handicap: bool = False, by_start: bool = False):
        super().__init__(ordered, legs_to_win, final_legs_to_win, handicap=handicap, by_start=by_start)
        self.bracket: SingleElim | None = None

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
        semi = self.bracket._parse(lost[0])[0] == self.bracket.n_rounds - 1
        return semi and self.bronze and _BRONZE not in self.results     # they play for third place

    # -- the pool --------------------------------------------------------------------------------
    def _sides(self, slot_id: str) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
        parts = slot_id.split("-")
        if len(parts) != 3 or parts[0] != "pool" or not (parts[1].isdigit() and parts[2].isdigit()):
            return None
        i, j = int(parts[1]), int(parts[2])
        return ((self.entrants[i],), (self.entrants[j],)) if i < j < len(self.entrants) else None

    def _pool_slots(self) -> list[Slot]:
        games = self.games()
        played, last = self.played(), dict.fromkeys(self.entrants, 0)
        for k, (w, l, _res) in enumerate(games, 1):
            last.update(dict.fromkeys(w + l, k))
        just = set(games[-1][0] + games[-1][1]) if games else set()
        met = {frozenset(w + l) for w, l, _res in games}
        here = self._here()
        fewest = tuple(e for e in here if played[e] == min(played[x] for x in here))

        @functools.lru_cache(None)
        def pair_up(who: tuple[str, ...]) -> bool:
            """Can they all play each other in new pairs? With an odd number one stays over."""
            if len(who) < 2:
                return True
            a, rest = who[0], who[1:]
            return (any(pair_up(tuple(x for x in rest if x != b))
                        for b in rest if frozenset((a, b)) not in met)
                    or (len(who) % 2 == 1 and pair_up(rest)))

        def strands(a, b):
            """This pair would leave others with the fewest games who cannot be paired up any more."""
            return (a in fewest and b in fewest
                    and not pair_up(tuple(e for e in fewest if e not in (a, b))))

        rows = []
        for (i, a), (j, b) in itertools.combinations(enumerate(self.entrants), 2):
            sid = "pool-%d-%d" % (i, j)
            if sid in self.results or a not in here or b not in here:
                continue
            # nobody twice in a row, not even to catch up, then fewest games, nobody left over, and
            # whoever has waited longest
            key = ((a in just) + (b in just), played[a] + played[b], max(played[a], played[b]),
                   strands(a, b), last[a] + last[b], i, j)
            rows.append((key, Slot(sid, a, b, self.legs_to_win, self.legs_to_win >= 2)))
        return [s for _key, s in sorted(rows, key=lambda r: r[0])]

    # -- the playoffs ----------------------------------------------------------------------------
    def start_playoffs(self, size: int, legs_to_win: int, final_legs_to_win: int | None = None,
                       bronze: bool = False, seeds: list[str] | None = None) -> None:
        """Close the pool."""
        if self.phase == "pool" and size and not 2 <= size <= PLAYOFF_MAX:
            raise ValueError("playoffs are for 2 to %d players" % PLAYOFF_MAX)
        picked = self._seeded(size, legs_to_win, seeds)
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

    def record_result(self, res: Result) -> None:
        sid = res.slot_id
        if sid in self.results:
            raise ValueError("slot already has a result: %s" % sid)
        sides = self._sides(sid)
        if sides is not None and self.phase == "pool":
            if res.winner not in sides[0] + sides[1]:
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
        self.totals.pop(slot_id, None)

    def retire(self, entrant_id: str):
        """One WAVE of walkovers, in the playoffs only. PURE — records nothing."""
        return [Result(s.slot_id, s.b if s.a == entrant_id else s.a, (0, 0))
                for s in self._playoff_slots() if s.a is not None and s.b is not None
                and entrant_id in (s.a, s.b)]

    def is_complete(self):
        if self.phase == "pool":
            return False
        if self.bracket is None:
            return True                                  # the leader was crowned
        return self.bracket.is_complete() and (not self.bronze or _BRONZE in self.results)

    def standings(self):
        """The pool's table; once the playoffs run, the bracket's order on top of it."""
        if self.phase == "pool":
            return self.table()
        if self.bracket is None:
            return self._in_order(list(self.playoff_seeds))
        top = [r["entrant"] for r in self.bracket.standings()]
        if _BRONZE in self.results:
            a, b = self._bronze_pair()
            third = self.results[_BRONZE].winner
            fourth = b if third == a else a
            top = [e for e in top if e not in (a, b)]
            top[2:2] = [e for e in (third, fourth) if e is not None]
        return self._in_order(top)

    def _playoffs_state(self) -> dict:
        br = self.bracket
        return {"legs_to_win": br.legs_to_win if br else None,
                "final_legs_to_win": br.final_legs_to_win if br else None,
                "n_rounds": br.n_rounds if br else 0, "rounds": br.rounds if br else [],
                "bronze_pair": list(self._bronze_pair()) if self.bronze else [None, None]}


_FINAL = _PO + "final"


class DoublesPool(Pool):
    """A pool of doubles for people who enter alone: partners change every match, and everybody has
    their own row in the table. At the end the top four play one final, 1st and 4th against 2nd and
    3rd, or the leader is crowned.

    Any four who are here can play, and the same four again: with four people there are only three
    different matches. So a match's id carries its number: dbl-<number>-<i>.<j>-<k>.<l>, the
    entrants by the order they joined, first pair and second pair."""
    name = "open_doubles"
    FEWEST = 4
    OWN_MATCHES = False           # two people were partners as often as opponents
    SHORT_LIST = 6

    def __init__(self, ordered: list[str], legs_to_win: int, final_legs_to_win=None):
        super().__init__(ordered, legs_to_win, final_legs_to_win)
        self._final_legs = 1

    def still_in(self, entrant_id: str) -> bool:
        """True while a match can still come up for this entrant."""
        if self.phase == "pool":
            return entrant_id not in self.left
        return entrant_id in self.playoff_seeds and not self.is_complete()

    # -- the pool --------------------------------------------------------------------------------
    @staticmethod
    def _parse(slot_id: str) -> tuple[int, list[int]] | None:
        m = re.fullmatch(r"dbl-(\d{1,4})-(\d{1,3})\.(\d{1,3})-(\d{1,3})\.(\d{1,3})", slot_id, re.ASCII)
        return (int(m[1]), [int(m[i]) for i in range(2, 6)]) if m else None

    def _sides(self, slot_id: str) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
        at = self._parse(slot_id)
        if at is None or len(set(at[1])) < 4 or max(at[1]) >= len(self.entrants):
            return None
        a, a2, b, b2 = (self.entrants[i] for i in at[1])
        return (a, a2), (b, b2)

    def _number(self) -> int:
        """The next match's number."""
        return 1 + max((at[0] for sid in self.results if (at := self._parse(sid))), default=0)

    def _slot(self, a: str, a2: str, b: str, b2: str) -> Slot:
        i, j, k, l = (self.entrants.index(e) for e in (a, a2, b, b2))
        return Slot("dbl-%d-%d.%d-%d.%d" % (self._number(), i, j, k, l), a, b, self.legs_to_win,
                    False, a2=a2, b2=b2)

    def matches(self, who: list[str] | tuple[str, ...] = (), limit: int = SHORT_LIST) -> list[Slot]:
        """The matches with everybody of `who` in them, the best first. Four people can play in
        three ways, and all three are listed; with fewer named, every match has other people."""
        here = self._here()
        if self.phase != "pool" or len(here) < 4 or len(who) > 4 or not set(who) <= set(here):
            return []
        games = self.games()
        played, last = self.played(), dict.fromkeys(self.entrants, 0)
        mates: Counter = Counter()
        foes: Counter = Counter()
        for n, (w, l, _res) in enumerate(games, 1):
            last.update(dict.fromkeys(w + l, n))
            mates.update((frozenset(w), frozenset(l)))
            foes.update(frozenset((x, y)) for x in w for y in l)
        just = set(games[-1][0] + games[-1][1]) if games else set()
        same = {frozenset(games[-1][0]), frozenset(games[-1][1])} if games else set()
        # eight people would be the same two groups of four all evening: there two may stay on
        may_stay = 2 if len(here) == 8 else 0

        def waits(four):
            """Nobody twice in a row, not even to catch up, then the fewest games."""
            return (max(0, sum(e in just for e in four) - may_stay), sum(played[e] for e in four),
                    max(played[e] for e in four))

        def pairs(s, t):
            """Another partner than just now, one they had least often, and new opponents."""
            had = (mates[frozenset(s)], mates[frozenset(t)])
            return ((frozenset(s) in same) + (frozenset(t) in same), max(had), sum(had),
                    sum(foes[frozenset((x, y))] for x in s for y in t))

        rest = [e for e in here if e not in who]
        rows = []
        for more in itertools.combinations(rest, 4 - len(who)):
            four = sorted((*who, *more), key=self.entrants.index)
            a, b, c, d = four
            ways = sorted(((pairs(s, t), s, t) for s, t in (((a, b), (c, d)), ((a, c), (b, d)), ((a, d), (b, c)))),
                          key=lambda w: w[0])           # level: as they joined, an id says nothing
            for way, s, t in ways if len(who) == 4 else ways[:1]:
                rows.append((waits(four), way, sum(last[e] for e in four),
                             [self.entrants.index(e) for e in s + t], s + t))
        return [self._slot(*r[4]) for r in heapq.nsmallest(limit, rows)]

    def _pool_slots(self) -> list[Slot]:
        return self.matches()

    def open_slot(self, slot_id: str) -> Slot | None:
        """Any four who are here can play, whether the match was suggested or not."""
        if self.phase != "pool":
            return super().open_slot(slot_id)
        sides, at = self._sides(slot_id), self._parse(slot_id)
        if sides is None or at is None or at[0] != self._number() or not set(sides[0] + sides[1]) <= set(self._here()):
            return None
        return self._slot(*sides[0], *sides[1])

    # -- the final -------------------------------------------------------------------------------
    def start_playoffs(self, size: int, legs_to_win: int, final_legs_to_win: int | None = None,
                       bronze: bool = False, seeds: list[str] | None = None) -> None:
        """Close the pool."""
        if self.phase == "pool" and size not in (0, 4):
            raise ValueError("open doubles end with one final of the top 4")
        if bronze:
            raise ValueError("one final has no match for third place")
        picked = self._seeded(size, legs_to_win, seeds)
        self.playoff_size, self.playoff_seeds = size, picked
        self._final_legs = int(final_legs_to_win or legs_to_win)

    def final(self) -> Slot | None:
        """The one match at the end, before it is played and after."""
        if not self.playoff_size:
            return None
        first, second, third, fourth = self.playoff_seeds
        return Slot(_FINAL, first, second, self._final_legs, False, a2=fourth, b2=third)

    def _playoff_slots(self) -> list[Slot]:
        last = self.final()
        return [last] if last and _FINAL not in self.results else []

    def is_complete(self) -> bool:
        return self.phase != "pool" and (not self.playoff_size or _FINAL in self.results)

    def retire(self, entrant_id: str):
        """The final without one of its four is the other pair's. PURE — records nothing."""
        return [Result(s.slot_id, str(s.b if entrant_id in (s.a, s.a2) else s.a), (0, 0))
                for s in self._playoff_slots() if entrant_id in s.entrants]

    def record_result(self, res: Result) -> None:
        sid = res.slot_id
        if sid in self.results:
            raise ValueError("slot already has a result: %s" % sid)
        sides = self._sides(sid) if self.phase == "pool" else None
        if sides is not None:
            # whoever went away during the match has still played it
            who = sides[0] + sides[1]
        else:
            slot = self.open_slot(sid) if self.phase != "pool" else None
            if slot is None:
                raise ValueError("unknown slot %s" % sid)
            who = tuple(slot.entrants)
        if res.winner not in who:
            raise ValueError("winner %s not in slot %s" % (res.winner, sid))
        self.results[sid] = res

    def void_result(self, slot_id: str) -> None:
        if slot_id not in self.results:
            raise ValueError("no result at %s" % slot_id)
        if slot_id != _FINAL and self.phase != "pool":
            raise ValueError("the playoffs have started — the pool's results stand")
        del self.results[slot_id]
        self.totals.pop(slot_id, None)

    def standings(self):
        """The table; once the final is played, its winners on top, both of them first."""
        if self.phase == "pool":
            return self.table()
        if not self.playoff_size or _FINAL not in self.results:
            return self._in_order(list(self.playoff_seeds))
        first, second, third, fourth = self.playoff_seeds
        a, b = [first, fourth], [second, third]
        won = self.results[_FINAL].winner in a
        rows = self._in_order(a + b if won else b + a, winners=2)
        for i in (1, 3):
            rows[i]["rank"] = i                     # a pair shares its place
        return rows

    def _playoffs_state(self) -> dict:
        if not self.playoff_size:
            return {"final": None, "legs_to_win": None}
        first, second, third, fourth = self.playoff_seeds
        return {"final": [first, second, fourth, third], "legs_to_win": self._final_legs}


@dataclass(frozen=True)
class PlaceMatch:
    """A match after the groups. `a` and `b` say where its players come from: ("group", k, i) = the
    i-th of group k, ("win", slot_id), ("lose", slot_id). `place` is what it decides: its winner is
    `place`, its loser the next one; a semi-final decides nothing by itself, and the three matches of
    a block of three (`table`) decide `place` to `place` + 2 together."""
    slot_id: str
    kind: str              # "semi" | "place" | "table"
    place: int
    a: tuple
    b: tuple


class GroupsFinals(_GroupTable):
    """Two groups, everybody meets everybody in their group, then a match for every place, so that
    nobody is out early and everybody gets about the same number of games.

    With `semis` the two best of each group play crossed semi-finals (1st A - 2nd B, 1st B - 2nd A),
    then the final and the match for 3rd; the next two of each group do the same for the places below.
    Without them each place is one match, 1st against 1st down to last against last. Whatever is left
    over at the bottom: two players one match, three everybody against everybody, one is last.

    The matches after the groups wait for start_finals: how they are played can still change once the
    groups are done, until the first of them was played.

    Everything is derived from the results and the match totals on every read. Players still level
    after the average stand in the order of the draw. `starts` {entrant: start} is for a handicap:
    the average then counts against the player's own start."""
    name = "groups_finals"
    MIN, MAX = 6, 10

    def __init__(self, ordered: list[str], legs_to_win: int, final_legs_to_win=None, *,
                 semis: bool = True, starts: dict[str, int] | None = None):
        n = len(ordered)
        if not self.MIN <= n <= self.MAX:
            raise ValueError("Groups and finals is for %d to %d players" % (self.MIN, self.MAX))
        if len(set(ordered)) != n:
            raise ValueError("duplicate entrant")
        self.seed_order = list(ordered)
        self._seed = {e: i for i, e in enumerate(ordered)}
        self.legs_to_win = int(legs_to_win)
        self.final_legs_to_win = int(final_legs_to_win) if final_legs_to_win else self.legs_to_win
        self.semis = bool(semis)
        self.starts = dict(starts or {})
        self.finals_legs_to_win = self.legs_to_win      # every match after the groups but the final
        self.finals_open = False
        # the draw folds back at the end (A B B A A B B A ...); with an odd number A is the bigger group
        self.groups = [[e for i, e in enumerate(ordered) if (i % 4 in (0, 3)) == (k == 0)] for k in (0, 1)]
        if len(self.groups[0]) < len(self.groups[1]):
            self.groups.reverse()
        self.schedule = self._rested(_group_schedule(self.groups))
        self._match = {sid: (k, a, b) for sid, k, _r, a, b in self.schedule}
        self.after: list[PlaceMatch] = self._places()       # the matches after the groups, in play order
        self._after = {m.slot_id: m for m in self.after}
        self.results: dict[str, Result] = {}
        self.totals: dict[str, dict[str, tuple[int, int]]] = {}     # slot -> entrant -> points, darts

    # -- the plan --------------------------------------------------------------------------------
    @staticmethod
    def _rested(schedule: list[tuple]) -> list[tuple]:
        """The group matches in an order in which nobody plays twice in a row, those with the fewest
        games first. There is one for every size; a search that found none would keep the old order."""
        def search(done: list[tuple], left: list[tuple], n: dict[str, int]) -> list[tuple] | None:
            if not left:
                return done
            last = set(done[-1][3:]) if done else set()
            for m in sorted(left, key=lambda m: (n[m[3]] + n[m[4]], max(n[m[3]], n[m[4]]))):
                if last & {m[3], m[4]}:
                    continue
                found = search(done + [m], [x for x in left if x is not m],
                               {**n, m[3]: n[m[3]] + 1, m[4]: n[m[4]] + 1})
                if found is not None:
                    return found
            return None

        return search([], schedule, dict.fromkeys((e for m in schedule for e in m[3:]), 0)) or schedule

    def _places(self) -> list[PlaceMatch]:
        big, small = len(self.groups[0]), len(self.groups[1])
        first, last = [], []                        # semi-finals and tables, then the place matches
        rank = 0
        while rank < small:
            place = 2 * rank + 1
            left = big + small - 2 * rank
            a, b = ("group", 0, rank), ("group", 1, rank)
            if left == 3 and self.semis:
                c = ("group", 0, rank + 1)
                first.append([PlaceMatch("p%d-t%d" % (place, i), "table", place, x, y)
                              for i, (x, y) in enumerate(((a, c), (b, c), (a, b)))])
                break
            if self.semis and rank + 1 < small:
                s0, s1 = "p%d-s0" % place, "p%d-s1" % place
                first.append([
                    PlaceMatch(s0, "semi", place, a, ("group", 1, rank + 1)),
                    PlaceMatch(s1, "semi", place, b, ("group", 0, rank + 1))])
                last.append([
                    PlaceMatch("p%d-m" % (place + 2), "place", place + 2, ("lose", s0), ("lose", s1)),
                    PlaceMatch("p%d-m" % place, "place", place, ("win", s0), ("win", s1))])
                rank += 2
            else:
                last.append([PlaceMatch("p%d-m" % place, "place", place, a, b)])
                rank += 1
        # the lowest places first: the final is the last match of the evening. A block of three takes
        # turns with the semi-finals, or one of the three would play twice in a row.
        first.reverse()
        if any(m.kind == "table" for block in first for m in block):
            first = [[m for row in itertools.zip_longest(*first) for m in row if m is not None]]
        return [m for part in (first, last[::-1]) for block in part for m in block]

    def games_each(self) -> tuple[int, int]:
        """The fewest and the most games a player gets."""
        n = {(k, i): len(g) - 1 for k, g in enumerate(self.groups) for i in range(len(g))}
        for m in self.after:
            for src in (m.a, m.b):
                if src[0] == "group":
                    n[src[1:]] += 2 if m.kind == "semi" else 1
        return min(n.values()), max(n.values())

    # -- who sits where --------------------------------------------------------------------------
    def _averages(self) -> dict[str, float]:
        """The group matches' three-dart average; whoever threw no dart there has none."""
        return {e: 3.0 * points / darts for e, (points, darts) in self._group_totals().items()}

    def _group_totals(self) -> dict[str, tuple[int, int]]:
        """{entrant: (points, darts)} over the group matches, without whoever threw no dart there."""
        out = {}
        for e in self.seed_order:
            rows = [t[e] for sid, t in self.totals.items() if sid in self._match and e in t]
            darts = sum(d for _p, d in rows)
            if darts:
                out[e] = (sum(p for p, _d in rows), darts)
        return out

    def _form(self) -> dict[str, Fraction]:
        """How much of a leg each dart was worth: the average against the player's own start. 30 a
        visit is more on 170 than 60 on 501. Where all have one start it orders like the average."""
        return {e: Fraction(points, darts * self.starts.get(e, 1))
                for e, (points, darts) in self._group_totals().items()}

    def _group_order(self, k: int) -> list[str]:
        wins, diff = self._table(k)
        srt = sorted(self.groups[k], key=lambda e: (-wins[e], -diff[e], self._seed[e]))
        return [e for _k, grp in itertools.groupby(srt, key=lambda e: (wins[e], diff[e]))
                for blk in self._split(list(grp), k) for e in blk]

    def groups_done(self) -> bool:
        return all(sid in self.results for sid in self._match)

    def _pairs(self) -> dict[str, tuple[str | None, str | None]]:
        """Who plays every match after the groups; None while that is still open."""
        if not self.groups_done():
            return {m.slot_id: (None, None) for m in self.after}
        orders = [self._group_order(k) for k in (0, 1)]
        pairs: dict[str, tuple[str | None, str | None]] = {}

        def seat(src):
            if src[0] == "group":
                return orders[src[1]][src[2]]
            res, (a, b) = self.results.get(src[1]), pairs[src[1]]
            if res is None:
                return None
            return res.winner if src[0] == "win" else (b if res.winner == a else a)

        for m in self.after:
            pairs[m.slot_id] = (seat(m.a), seat(m.b))
        return pairs

    def _legs(self, slot_id: str) -> int:
        if slot_id == "p1-m":
            return self.final_legs_to_win
        return self.legs_to_win if slot_id in self._match else self.finals_legs_to_win

    # -- the finals ------------------------------------------------------------------------------
    def _finals_played(self) -> list[str]:
        """The matches after the groups that were played; a walkover has no legs."""
        return [m.slot_id for m in self.after if m.slot_id in self.results
                and any(self.results[m.slot_id].legs)]

    def _drop_finals(self) -> None:
        for m in self.after:                        # walkovers at most: see _finals_played
            self.results.pop(m.slot_id, None)

    def start_finals(self, semis: bool, legs_to_win: int, final_legs_to_win: int | None = None) -> None:
        """How the matches after the groups are played. Said again it replaces the last answer, with
        the walkovers that came of it, until one of the matches was played."""
        if not self.groups_done():
            raise ValueError("the groups are not finished yet")
        if self._finals_played():
            raise ValueError("a match of the finals has already been played")
        final = legs_to_win if final_legs_to_win is None else final_legs_to_win
        if int(legs_to_win) < 1 or int(final) < 1:
            raise ValueError("legs_to_win must be at least 1")
        self._drop_finals()
        self.semis = bool(semis)
        self.finals_legs_to_win, self.final_legs_to_win = int(legs_to_win), int(final)
        self.after = self._places()
        self._after = {m.slot_id: m for m in self.after}
        self.finals_open = True

    def _open_slots(self) -> list[Slot]:
        """Every match without a result, in play order."""
        rows = [(sid, a, b) for sid, _k, _r, a, b in self.schedule]
        if self.finals_open:
            rows += [(sid, a, b) for sid, (a, b) in self._pairs().items()]
        return [Slot(sid, a, b, self._legs(sid), self._legs(sid) >= 2)
                for sid, a, b in rows if sid not in self.results]

    # -- the format interface --------------------------------------------------------------------
    def playable_slots(self, busy=None):
        """Every match that can be played now. The suggested one comes first: the plan's order, but
        nobody twice in a row while there is another match, and the final last."""
        slots = _ready(self._open_slots(), busy)
        last = next((sid for sid, r in reversed(self.results.items()) if any(r.legs)), None)
        just: set[str | None] = set()
        if last is not None:
            just = set(self._match[last][1:] if last in self._match else self._pairs()[last])
        return sorted(slots, key=lambda s: (s.slot_id == "p1-m", (s.a in just) + (s.b in just)))

    def playable_matches(self, busy=None):
        return _disjoint(self.playable_slots(), busy)

    def next_match(self):
        slots = self.playable_slots()
        return slots[0] if slots else None

    def record_result(self, res: Result) -> None:
        sid = res.slot_id
        if sid in self.results:
            raise ValueError("slot already has a result: %s" % sid)
        if sid in self._match:
            pair = self._match[sid][1:]
        elif sid in self._after:
            pair = self._pairs()[sid]
        else:
            raise ValueError("unknown slot %s" % sid)
        if None in pair or res.winner not in pair:
            raise ValueError("winner %s not in slot %s" % (res.winner, sid))
        self.results[sid] = res

    def add_totals(self, slot_id: str, totals: dict) -> None:
        """Points and darts of a played match, counted by the game: {entrant: (points, darts)}."""
        self.totals[slot_id] = {e: (int(p), int(d)) for e, (p, d) in totals.items()
                                if e in self._seed}

    def void_result(self, slot_id: str) -> None:
        if slot_id not in self.results:
            raise ValueError("no result at %s" % slot_id)
        if slot_id in self._match:
            built_on = self._finals_played()
        else:
            built_on = [m.slot_id for m in self.after if m.slot_id in self.results
                        and slot_id in (m.a[1], m.b[1])]
        if built_on:
            raise ValueError("downstream %s already played — void it first" % built_on[0])
        del self.results[slot_id]
        self.totals.pop(slot_id, None)
        if slot_id in self._match:                  # the tables can change, so the finals are set again
            self._drop_finals()
            self.finals_open = False

    def retire(self, entrant_id: str):
        """One WAVE of walkovers. PURE — records nothing. Caller records each Result then calls
        again until []; a match after the groups appears only once its players are known."""
        return [Result(s.slot_id, s.b if s.a == entrant_id else s.a, (0, 0))
                for s in self._open_slots() if s.a is not None and s.b is not None
                and entrant_id in (s.a, s.b)]

    def still_in(self, entrant_id: str) -> bool:
        """True while a match can still come up for this entrant."""
        if not self.finals_open:
            return True
        pairs = self._pairs()
        for m in self.after:
            if m.slot_id in self.results:
                continue
            if entrant_id in pairs[m.slot_id]:
                return True
            for src in (m.a, m.b):                  # seated once their open semi-final is played
                if src[0] != "group" and src[1] not in self.results and entrant_id in pairs[src[1]]:
                    return True
        return False

    def byes(self):
        return []

    def is_complete(self):
        return len(self.results) == len(self.schedule) + len(self.after)

    # -- outputs ---------------------------------------------------------------------------------
    def _lost(self) -> dict[str, int]:
        losses = dict.fromkeys(self.seed_order, 0)
        for sid, (_k, a, b) in self._match.items():
            res = self.results.get(sid)
            if res is not None:
                losses[b if res.winner == a else a] += 1
        return losses

    def group_tables(self) -> list[list[dict]]:
        """Each group's table, best first."""
        avg, lost, out = self._averages(), self._lost(), []
        for k in (0, 1):
            wins, diff = self._table(k)
            out.append([{"entrant": e, "rank": i + 1, "wins": wins[e], "losses": lost[e],
                         "leg_diff": diff[e], "avg": round(avg[e], 1) if e in avg else None}
                        for i, e in enumerate(self._group_order(k))])
        return out

    def _table_order(self, place: int, players: list[str]) -> list[str]:
        """The block of three: wins, leg difference, then the order they came in with. Level on
        both, nobody beat everybody, so the match between them can not decide."""
        wins, diff = dict.fromkeys(players, 0), dict.fromkeys(players, 0)
        pairs = self._pairs()
        for m in self.after:
            res = self.results.get(m.slot_id)
            if m.kind != "table" or m.place != place or res is None:
                continue
            a, b = pairs[m.slot_id]
            loser = b if res.winner == a else a
            wins[res.winner] += 1
            for e, d in ((res.winner, res.legs[0] - res.legs[1]), (loser, res.legs[1] - res.legs[0])):
                if e is not None:
                    diff[e] += d
        return sorted(players, key=lambda e: (-wins[e], -diff[e], players.index(e)))

    def standings(self):
        """Everybody by the place they have, or by the best one they can still get."""
        tables = self.group_tables()
        rows = {r["entrant"]: {**r, "group": k, "group_rank": r["rank"]}
                for k, t in enumerate(tables) for r in t}
        order = [e for pair in itertools.zip_longest(*[[r["entrant"] for r in t] for t in tables])
                 for e in pair if e is not None]
        if not self.groups_done():
            order.sort(key=lambda e: (rows[e]["group_rank"], -rows[e]["wins"], -rows[e]["leg_diff"]))
        best = {e: i + 1 for i, e in enumerate(order)}
        pairs = self._pairs()
        for m in self.after:
            res, pair = self.results.get(m.slot_id), pairs[m.slot_id]
            for e in pair:
                if e is None or m.kind == "table":
                    continue
                if res is None:
                    best[e] = m.place
                elif m.kind == "semi":
                    best[e] = m.place if e == res.winner else m.place + 2
                else:
                    best[e] = m.place if e == res.winner else m.place + 1
        for place in {m.place for m in self.after if m.kind == "table"}:
            block = [e for e in order if best[e] >= place]
            for i, e in enumerate(self._table_order(place, block)):
                best[e] = place + i
        done = self.is_complete()
        srt = sorted(order, key=lambda e: best[e])  # stable: the group places decide while level
        wins, losses = dict.fromkeys(order, 0), dict.fromkeys(order, 0)     # of all matches, not the group's
        for sid, res in self.results.items():
            for e in self._match[sid][1:] if sid in self._match else pairs[sid]:
                if e is not None:
                    (wins if e == res.winner else losses)[e] += 1
        return [{**rows[e], "wins": wins[e], "losses": losses[e], "rank": i + 1,
                 "note": "winner" if done and i == 0 else ""} for i, e in enumerate(srt)]

    def state(self):
        return {"format": self.name, "semis": self.semis, "groups": [list(g) for g in self.groups],
                "tables": self.group_tables(), "groups_done": self.groups_done(),
                "finals": {"open": self.finals_open, "fixed": bool(self._finals_played()),
                           "legs_to_win": self.finals_legs_to_win,
                           "final_legs_to_win": self.final_legs_to_win},
                "results": {k: {"winner": r.winner, "legs": list(r.legs)}
                            for k, r in self.results.items()},
                "complete": self.is_complete()}


def make_format(name: str, ordered: list[str], legs_to_win: int, final_legs_to_win=None,
                **params) -> "Engine":
    for cls in _FORMATS:
        if cls.name == name:
            return cls(ordered, legs_to_win, final_legs_to_win, **params)
    raise ValueError("unknown format: %s" % name)


_FORMATS = [SingleElim, RoundRobin, DoubleElim, GroupKnockout, OpenPool, DoublesPool, GroupsFinals]
# A running format: whichever of these make_format built.
AnyPool = OpenPool | DoublesPool
Engine = SingleElim | RoundRobin | DoubleElim | GroupKnockout | AnyPool | GroupsFinals
# The offline trainer's tournaments; group_knockout is ocdarts.com's online cups only.
OFFLINE_FORMATS = ("single_elim", "round_robin", "double_elim", "open_pool", "open_doubles", "groups_finals")
