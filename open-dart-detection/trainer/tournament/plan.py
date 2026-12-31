"""Who plays whom, for any format: one list of sections, rounds and matches that a page can draw
without knowing the format. The overview before the start and the running tournament are the same
list; results only fill the empty seats. Pure, like formats.py.

A match: {"id", "n", "a", "b"}. `n` is its number in the order of play. A seat nobody is in yet is
None and says where its player comes from ("a_from": "Winner of 3", "1st A"). `legs` is there only when
it is not the length of the others, `label` when the match decides something. A row with a `note` instead of
a number is no match: a bye, or a place that needs none."""
from __future__ import annotations

import copy
import itertools
from typing import Any

from trainer.tournament.formats import (AnyPool, DoubleElim, DoublesPool, Engine, GroupsFinals, OpenPool,
                                        Result, RoundRobin, SingleElim, Slot)

Row = dict[str, Any]
ORD = ("1st", "2nd", "3rd", "4th", "5th")
BRONZE = "po-bronze"


def _match(sid: str, n: int, a, b, legs: int, base: int) -> Row:
    out: Row = {"id": sid, "n": n}
    for seat, who in (("a", a), ("b", b)):
        known = who is None or isinstance(who, str)
        out[seat] = who if known else None
        if not known:
            out[seat + "_from"] = who[0]
    if legs != base:
        out["legs"] = legs
    return out


def _wrap(sections: list[Row], games) -> Row:
    n = sum("n" in m for s in sections for r in s["rounds"] for m in r["matches"])
    return {"matches": n, "games": list(games), "sections": sections}


# -- knockouts ---------------------------------------------------------------------------------------

class _Tree:
    """A bracket as seats and where they are fed from, with the matches nobody has to play (one
    player only, or none) taken out."""

    def __init__(self, seats: dict[str, list], feed: dict[tuple[str, int], tuple[str, str]], order: list[str]):
        self.seats, self.feed = seats, feed
        self.numbers: dict[str, int] = {}
        for sid in order:
            if len(self.players(sid)) == 2:
                self.numbers[sid] = len(self.numbers) + 1

    def _seat(self, sid: str, i: int):
        """An entrant, ("win" | "lose", match) or None: nobody will ever sit here."""
        if self.seats[sid][i] is not None:
            return self.seats[sid][i]
        src = self.feed.get((sid, i))
        if src is None:
            return None
        who = self.players(src[1])
        if len(who) == 2:
            return src
        return who[0] if who and src[0] == "win" else None

    def players(self, sid: str) -> list:
        return [x for x in (self._seat(sid, 0), self._seat(sid, 1)) if x is not None]

    def row(self, sid: str, legs: int, base: int, byes: bool = False) -> Row | None:
        who = self.players(sid)
        if len(who) == 2:
            a, b = [x if isinstance(x, str) else
                    ("%s of %d" % ("Winner" if x[0] == "win" else "Loser", self.numbers[x[1]]),) for x in who]
            return _match(sid, self.numbers[sid], a, b, legs, base)
        if byes and who and isinstance(who[0], str):
            return {"id": sid, "a": who[0], "note": "bye"}
        return None

    def most_games(self, sid: str) -> int:
        """The longest way to and through this match."""
        return 1 + max(0 if isinstance(x, str) else self.most_games(x[1]) for x in self.players(sid))


def _single(eng: SingleElim, prefix: str = "", bronze: bool = False, third=None) -> Row:
    seats, feed, order = {}, {}, []
    for r in range(1, eng.n_rounds + 1):
        for m in range(len(eng.rounds[r])):
            sid = "se-r%d-m%d" % (r, m)
            seats[sid] = list(eng._pair(r, m))
            order.append(sid)
            if r > 1:
                feed[(sid, 0)], feed[(sid, 1)] = [("win", "se-r%d-m%d" % (r - 1, 2 * m + i)) for i in (0, 1)]
    if bronze:                                         # before the final, which ends the evening
        order.insert(-1, BRONZE)
        seats[BRONZE] = list(third or (None, None))
        semi = eng.n_rounds - 1
        feed[(BRONZE, 0)], feed[(BRONZE, 1)] = [("lose", "se-r%d-m%d" % (semi, i)) for i in (0, 1)]
    tree = _Tree(seats, feed, order)
    names = {1: "Final", 2: "Semi-finals", 4: "Quarter-finals"}
    rounds: list[Row] = []
    for r in range(1, eng.n_rounds + 1):
        rows = [tree.row("se-r%d-m%d" % (r, m), eng._slot_legs("se-r%d-m%d" % (r, m)), eng.legs_to_win,
                         byes=r == 1) for m in range(len(eng.rounds[r]))]
        rounds.append({"title": names.get(len(rows), "Round %d" % r), "matches": [x for x in rows if x]})
    for x in rounds:
        for m in x["matches"]:
            m["id"] = prefix + m["id"]
    if bronze:
        row = tree.row(BRONZE, eng.legs_to_win, eng.legs_to_win)
        if row is not None:
            rounds[-1]["matches"][0]["label"] = "Final"
            rounds[-1]["matches"].append({**row, "label": "Place 3"})
    return _wrap([{"title": "Knockout", "kind": "bracket", "rounds": rounds}],
                 (1, tree.most_games("se-r%d-m0" % eng.n_rounds)))


def _double(eng: DoubleElim) -> Row:
    feed = {dest: ("win", sid) for sid, dest in eng.win_to.items()}
    feed.update({dest: ("lose", sid) for sid, dest in eng.lose_to.items()})
    order = sorted(eng.seats, key=eng._order_key)
    tree = _Tree(eng.seats, feed, order)
    sections = []
    for title, kind in (("Winners", "wb"), ("Losers", "lb"), ("Final", "gf")):
        rounds: list[Row] = []
        for _r, sids in itertools.groupby([s for s in order if s.startswith(kind)],
                                          key=lambda s: s.split("-")[1] if "-" in s else s):
            rows = [tree.row(s, eng._slot_legs(s), eng.legs_to_win, byes=s.startswith("wb-r1-")) for s in sids]
            if any(rows):
                rounds.append({"title": "Round %d" % (len(rounds) + 1), "matches": [x for x in rows if x]})
        if rounds:
            rounds[-1]["title"] = {"gf": "Final"}.get(kind, title + "' final" if len(rounds) > 1 else "Round 1")
            # the losers' rounds take players in from the side: columns, but no tree
            sections.append({"title": title, "kind": "rounds" if kind == "lb" else "bracket", "rounds": rounds})
    return _wrap(sections, (2, tree.most_games("gf")))


# -- everybody against everybody ----------------------------------------------------------------------

def _round_robin(eng: RoundRobin) -> Row:
    per, legs = len(eng.seed_order) // 2, eng.legs_to_win
    rows = [_match("rr-m%d" % i, i + 1, a, b, legs, legs) for i, (a, b) in enumerate(eng.schedule)]
    rounds = [{"title": "Round %d" % (i // per + 1), "matches": rows[i:i + per]} for i in range(0, len(rows), per)]
    if eng.tb_slots:                                    # one leg between two who are level in everything
        rounds.append({"title": "Deciding leg", "matches": [
            _match(s.slot_id, len(rows) + i + 1, s.a, s.b, s.legs_to_win, legs)
            for i, s in enumerate(eng.tb_slots)]})
    each = len(eng.seed_order) - 1
    return _wrap([{"title": "Everybody plays everybody", "kind": "group", "players": list(eng.seed_order),
                   "rounds": rounds}], (each, each))


def _groups_finals(eng: GroupsFinals) -> Row:
    order = [sid for sid, *_ in eng.schedule] + [m.slot_id for m in eng.after]
    number = {sid: i + 1 for i, sid in enumerate(order)}
    base = eng.legs_to_win
    sections: list[Row] = [
        {"title": "Group " + "AB"[k], "kind": "group", "players": list(g), "rounds": [{"title": "", "matches": [
            _match(sid, number[sid], a, b, base, base) for sid, kk, _r, a, b in eng.schedule if kk == k]}]}
        for k, g in enumerate(eng.groups)]
    pairs, orders = eng._pairs(), [eng._group_order(k) for k in (0, 1)]

    def source(src) -> tuple[str]:
        if src[0] == "group":
            return ("%s %s" % (ORD[src[2]], "AB"[src[1]]),)
        return ("%s of %d" % ("Winner" if src[0] == "win" else "Loser", number[src[1]]),)

    def row(m) -> Row:
        a, b = [who if who is not None else source(src) for who, src in zip(pairs[m.slot_id], (m.a, m.b))]
        out = _match(m.slot_id, number[m.slot_id], a, b, eng._legs(m.slot_id), base)
        if m.kind == "place":
            out["label"] = "Final" if m.place == 1 else "Place %d" % m.place
        return out

    blocks: dict[int, list] = {}
    for m in eng.after:                                 # a semi-final and the matches it leads to
        place = m.place - 2 if m.kind == "place" and m.a[0] == "lose" else m.place
        blocks.setdefault(place, []).append(m)
    single = [b[0] for _p, b in sorted(blocks.items()) if len(b) == 1]
    n = len(eng.seed_order)
    alone = None
    if n % 2 and not any(m.kind == "table" for m in eng.after):
        i = len(eng.groups[0]) - 1
        alone = {"a": orders[0][i] if eng.groups_done() else None, "a_from": source(("group", 0, i))[0],
                 "note": "no match", "label": "Place %d" % n}
    if len(single) == len(blocks):                      # no semi-finals: one match for each place
        sections.append({"title": "Places", "kind": "places", "rounds": [
            {"title": "", "matches": [row(m) for m in single] + ([alone] if alone else [])}]})
        return _wrap(sections, eng.games_each())
    for place, block in sorted(blocks.items()):
        semis = [m for m in block if m.kind == "semi"]
        if semis:
            last = sorted((m for m in block if m.kind == "place"), key=lambda m: m.place)
            sections.append({"title": "Places %d–%d" % (place, place + 3), "kind": "bracket", "rounds": [
                {"title": "Semi-finals", "matches": [row(m) for m in semis]},
                {"title": "", "matches": [row(m) for m in last]}]})
        else:
            title = "Places %d–%d" % (place, place + 2) if len(block) == 3 else "Place %d" % place
            sections.append({"title": title, "kind": "places", "rounds": [
                {"title": "", "matches": [row(m) for m in block]}]})
    if alone:
        sections.append({"title": alone["label"], "kind": "places",
                         "rounds": [{"title": "", "matches": [alone]}]})
    return _wrap(sections, eng.games_each())


# -- the open pool -------------------------------------------------------------------------------------

def _of_slot(s: Slot, n: int, base: int) -> Row:
    """A match whose players are known: two people, or two pairs."""
    row = _match(s.slot_id, n, s.a, s.b, s.legs_to_win, base)
    return {**row, "a2": s.a2, "b2": s.b2} if s.a2 else row


def _pool(eng: AnyPool, target_games: int) -> Row:
    """The matches a pool suggests until everybody has their games. Looked ahead on a copy: who wins
    does not change the suggestions."""
    eng, rows = copy.deepcopy(eng), []
    while min(eng.played().values()) < target_games:
        s = eng.next_match()
        if s is None:
            break
        rows.append(_of_slot(s, len(rows) + 1, eng.legs_to_win))
        eng.record_result(Result(s.slot_id, s.a, (1, 0)))
    each = eng.played().values()
    return _wrap([{"title": "First matches", "kind": "pairs", "players": list(eng.entrants), "rounds": [{"title": "", "matches": rows}]}],
                 (min(each), max(each)))


def plan(eng: Engine, target_games: int | None = None) -> Row | None:
    """The plan of a drawn tournament. An open pool has one only as a look ahead (before the start) and
    for its playoffs."""
    if isinstance(eng, SingleElim):
        return _single(eng)
    if isinstance(eng, DoubleElim):
        return _double(eng)
    if isinstance(eng, RoundRobin):
        return _round_robin(eng)
    if isinstance(eng, GroupsFinals):
        return _groups_finals(eng)
    if isinstance(eng, AnyPool) and eng.phase == "pool":
        return _pool(eng, target_games or 3)
    if isinstance(eng, DoublesPool):
        last = eng.final()
        return _wrap([{"title": "Final", "kind": "pairs", "rounds": [
            {"title": "", "matches": [_of_slot(last, 1, last.legs_to_win)]}]}], (1, 1)) if last else None
    if isinstance(eng, OpenPool):
        if eng.bracket is not None:
            return _single(eng.bracket, "po-", eng.bronze, eng._bronze_pair() if eng.bronze else None)
    return None
