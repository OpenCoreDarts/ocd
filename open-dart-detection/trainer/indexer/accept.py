"""Which signed results count, and why the others do not.

Pure: no clock, no disk, no network. Two readers with the same events get the same answer, whatever
order the events came in. That is why only the times inside the events are used, never the time a
reader received one.
"""
from __future__ import annotations

import json
from collections.abc import Collection, Iterable
from dataclasses import dataclass

from trainer.ocd_verify import (
    LIST_NAME, RULES_ID, BoardEntry, BoardList, EndView, ResultView, RetireView, RulesError, check_board_list, check_event,
    check_pass_end, check_retirement, effective_end, find_equivocations, is_hex64, verify_amendment, verify_result)

RESULT, END, AMEND, RETIRE, BOARD_LIST = 1701, 1703, 1706, 1716, 30704
_LAST_SECOND = 253_402_300_799     # the last second of the year 9999, in UTC
_KINDS = {RESULT, END, AMEND, RETIRE, BOARD_LIST}

# Why an event that is valid by itself is left out. Every other code comes from ocd_verify.
CODES = {
    "replaced": "a newer valid version of it counts",
    "equivocation": "the board signed two different 1701 events for one game",
    "no_original": "the result it corrects is missing or does not count",
    "no_pass": "no result here was played under this pass",
    "retired_key": "signed after the board had retired this key",
    "time_unknown": "the board did not know the time",
    "bad_time": "the game ended before 1970 or after the year 9999",
    "unpinned_rules": "the rules of this game have no fixed version yet",
    "not_finished": "nobody finished the game",
    "not_chosen": "a board list the reader did not choose",
}


class Everyone:
    """Every named player may be shown. A type of its own, so no slip can mean it."""

    def __repr__(self) -> str:
        return "EVERYONE"


EVERYONE = Everyone()


@dataclass(frozen=True, order=True)
class Refusal:
    event_id: str
    code: str
    by: str = ""             # the end or the key change without which it would not have this code


@dataclass(frozen=True)
class AcceptedResult:
    """A result that counts: the version that is valid now, and the 1701 it goes back to."""

    view: ResultView
    created_at: int
    root_id: str
    verified: bool


@dataclass(frozen=True)
class Accepted:
    results: tuple[AcceptedResult, ...]          # by (ended_ts, event id)
    refusals: tuple[Refusal, ...]                # one per event left out, by event id
    unreadable: int                              # entries without an event id
    lists: tuple[str, ...]                       # ids of the board lists in use
    show: frozenset[str] | Everyone

    def may_show(self, pk: str) -> bool:
        return isinstance(self.show, Everyone) or pk in self.show


@dataclass(frozen=True)
class _Version:
    view: ResultView
    created_at: int
    event: dict[str, object]


def _created(evt: dict[str, object]) -> int:
    at = evt["created_at"]
    assert type(at) is int                       # check_event accepted it
    return at


def _tag(evt: dict[str, object], at: int, name: str) -> str | None:
    """The value of the tag at this place, or None when another tag is there."""
    tags = evt["tags"]
    tag = tags[at] if isinstance(tags, list) and tags else None
    if isinstance(tag, list) and len(tag) == 2 and tag[0] == name and isinstance(tag[1], str):
        return tag[1]
    return None


def _show(show: object) -> frozenset[str] | Everyone:
    if isinstance(show, Everyone):
        return show
    if isinstance(show, (list, tuple, set, frozenset)) and all(type(pk) is str and is_hex64(pk) for pk in show):
        return frozenset(show)
    raise ValueError("show: player keys, or EVERYONE")


def _curators(curators: object) -> frozenset[tuple[str, str]]:
    chosen = set()
    if not isinstance(curators, (list, tuple, set, frozenset)):
        raise ValueError("curators: pairs of a key and the name of a list")
    for pair in curators:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError("curators: pairs of a key and the name of a list")
        key, name = pair
        if type(key) is not str or not is_hex64(key) or type(name) is not str or LIST_NAME.fullmatch(name) is None:
            raise ValueError("curators: pairs of a key and the name of a list")
        chosen.add((key, name))
    return frozenset(chosen)


class _Book:
    """The boards on the lists the reader chose."""

    def __init__(self, lists: Iterable[BoardList]):
        self._entries: dict[str, list[BoardEntry]] = {}
        for one in lists:
            for entry in one.entries:
                self._entries.setdefault(entry.board, []).append(entry)

    def verified(self, view: ResultView, created_at: int) -> bool:
        entries = self._entries.get(view.pubkey, [])
        if any(e.tainted_from is not None and max(created_at, view.played_ts) >= e.tainted_from for e in entries):
            return False
        return any(e.since <= view.played_ts and (e.until is None or view.ended_ts <= e.until) for e in entries)


class _Run:
    """One pass over the events. Every step reads them by id, so their order does not matter."""

    def __init__(self, events: Iterable[object]):
        self.refused: dict[str, str] = {}
        self.by: dict[str, str] = {}
        self.unreadable = 0
        self.by_kind: dict[int, dict[str, dict[str, object]]] = {kind: {} for kind in _KINDS}
        failed: dict[str, set[str]] = {}
        for item in events:
            eid = item.get("id") if isinstance(item, dict) else None
            if type(eid) is not str or not is_hex64(eid):
                self.unreadable += 1
                continue
            if any(eid in known for known in self.by_kind.values()):
                continue
            try:
                evt = check_event(item, kinds=_KINDS)
            except RulesError as why:
                failed.setdefault(eid, set()).add(why.code)
                continue
            kind = evt["kind"]
            assert type(kind) is int
            self.by_kind[kind][eid] = evt
        for eid, codes in failed.items():
            if not any(eid in known for known in self.by_kind.values()):
                self.refused[eid] = min(codes)

    def events(self, kind: int) -> list[tuple[str, dict[str, object]]]:
        return sorted(self.by_kind[kind].items())

    # ── board lists ─────────────────────────────────────────────────────────────────────────
    def board_lists(self, chosen: frozenset[tuple[str, str]]) -> list[BoardList]:
        newest: dict[tuple[str, str], BoardList] = {}
        for eid, evt in self.events(BOARD_LIST):
            try:
                one = check_board_list(evt)
            except RulesError as why:
                self.refused[eid] = why.code
                continue
            key = (one.curator, one.name)
            if key not in chosen:
                self.refused[eid] = "not_chosen"
                continue
            other = newest.get(key)              # the ids come in order, so a tie keeps the lower one
            if other is not None and other.created_at >= one.created_at:
                self.refused[eid] = "replaced"
                continue
            if other is not None:
                self.refused[other.event_id] = "replaced"
            newest[key] = one
        return [newest[key] for key in sorted(newest)]

    # ── results and their corrections ───────────────────────────────────────────────────────
    def versions(self) -> dict[str, list[_Version]]:
        """The versions of each game that may count, by the id of the original."""
        gone = self._retired()

        def late(evt: dict[str, object]) -> RetireView | None:
            """The retirement of the key this event was signed with, when that came first."""
            one = gone.get(str(evt["pubkey"]))
            return one if one is not None and _created(evt) > one.created_at else None

        def too_late(one: _Version) -> bool:
            retired = late(one.event)
            if retired is not None:
                self.refused[one.view.event_id] = "retired_key"
                self.by[one.view.event_id] = retired.retire_id
            return retired is not None

        valid: dict[str, _Version] = {}
        for eid, evt in self.events(RESULT):
            try:
                valid[eid] = _Version(verify_result(evt), _created(evt), evt)
            except RulesError as why:
                self.refused[eid] = why.code
        # Without those signed too late: a key somebody else got hold of must not cancel old games.
        twice = find_equivocations([evt for _, evt in self.events(RESULT) if late(evt) is None])
        may: dict[str, list[_Version]] = {}
        for eid, one in valid.items():
            if too_late(one):
                continue
            if (one.view.pubkey, one.view.gid) in twice:
                self.refused[eid] = "equivocation"
            else:
                may[eid] = [one]
        self.signed = list(valid.values())       # every valid version, also those that do not count
        for eid, evt in self.events(AMEND):
            root = _tag(evt, -1, "corrects")
            if root is None:
                self.refused[eid] = "bad_tags"
            elif root not in valid:
                self.refused[eid] = "no_original"
            else:
                try:
                    one = _Version(verify_amendment(evt, valid[root].event, orig_verified=True), _created(evt), evt)
                except RulesError as why:
                    self.refused[eid] = why.code
                    continue
                self.signed.append(one)
                if root not in may:
                    self.refused[eid] = "no_original"
                elif not too_late(one):
                    may[root].append(one)
        return may

    # ── keys and passes that end ────────────────────────────────────────────────────────────
    def _retired(self) -> dict[str, RetireView]:
        """The earliest retirement of each key."""
        first: dict[str, RetireView] = {}
        for eid, evt in self.events(RETIRE):
            try:
                one = check_retirement(evt)
            except RulesError as why:
                self.refused[eid] = why.code
                continue
            other = first.get(one.signer)
            if other is None or one.created_at < other.created_at:
                first[one.signer] = one
        return first

    def ends(self) -> dict[str, tuple[int | None, list[tuple[int, str]]]]:
        """Per pass: when it runs out by itself, and every end as (from when it counts, event id)."""
        passes: dict[str, dict[str, object]] = {}
        newest: dict[str, int] = {}
        for one in self.signed:
            held = [seat.pass_id for seat in one.view.seats if seat.pass_id is not None]
            for pass_id in held:
                newest[pass_id] = max(newest.get(pass_id, 0), one.created_at)
            if any(pass_id not in passes for pass_id in held):
                passes.update((p["id"], p) for p in json.loads(str(one.event["content"]))["passes"])
        ended: dict[str, list[tuple[int, str]]] = {}
        for eid, evt in self.events(END):
            of = passes.get(_tag(evt, 0, "e") or "")
            if of is None:
                self.refused[eid] = "no_pass"
                continue
            try:
                view: EndView = check_pass_end(evt, of)
            except RulesError as why:
                self.refused[eid] = why.code
                continue
            when = effective_end(of, [evt], max_result_ts=newest[view.pass_id])
            assert when is not None
            ended.setdefault(view.pass_id, []).append((when, eid))
        return {pass_id: (effective_end(of, []), sorted(ended.get(pass_id, []))) for pass_id, of in passes.items()}


def _kept_out(view: ResultView) -> str | None:
    if view.time_unknown:
        return "time_unknown"
    if not 0 <= view.ended_ts <= _LAST_SECOND:
        return "bad_time"
    if view.rules != RULES_ID:
        return "unpinned_rules"
    return None if view.outcome == "finished" else "not_finished"


def accept(events: Iterable[object], *, curators: Collection[tuple[str, str]] = (),
           show: Collection[str] | Everyone = frozenset()) -> Accepted:
    """The results that count, and one line for every event that does not.

    `curators` are the board lists the reader chose, as (key of the curator, name of the list).
    Without one no result is `verified`. `show` are the keys of the players a list may show; nobody
    by default, everybody only with `EVERYONE`.
    """
    shown, chosen = _show(show), _curators(curators)
    run = _Run(events)
    lists = run.board_lists(chosen)
    book = _Book(lists)
    versions = run.versions()
    ends = run.ends()
    results: list[AcceptedResult] = []

    def ended(view: ResultView) -> str | None:
        """The end that kept this game out, "" when a pass had run out by itself, None when neither did."""
        first: list[tuple[int, str]] = []
        for seat in view.seats:
            if seat.pass_id is not None:
                runs_out, signed = ends[seat.pass_id]
                if runs_out is not None and view.played_ts >= runs_out:
                    return ""
                first += [one for one in signed[:1] if view.played_ts >= one[0]]
        return min(first)[1] if first else None

    for root_id, all_of_it in versions.items():
        now = min(all_of_it, key=lambda one: (-one.created_at, one.view.event_id))
        run.refused.update((one.view.event_id, "replaced") for one in all_of_it if one is not now)
        view = now.view
        code = _kept_out(view)
        if code is None:
            by = ended(view)
            if by is None:
                results.append(AcceptedResult(view, now.created_at, root_id, book.verified(view, now.created_at)))
                continue
            code = "ended"
            if by:
                run.by[view.event_id] = by
        run.refused[view.event_id] = code
    return Accepted(
        results=tuple(sorted(results, key=lambda r: (r.view.ended_ts, r.view.event_id))),
        refusals=tuple(sorted(Refusal(eid, code, run.by.get(eid, "")) for eid, code in run.refused.items())),
        unreadable=run.unreadable,
        lists=tuple(one.event_id for one in lists), show=shown,
    )
