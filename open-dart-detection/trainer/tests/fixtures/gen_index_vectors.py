"""Write index_vectors.json: signed events, what the reader chose, and the lists that follow.

The keys and names are made up (trainer/tests/_index_games.py) and the signatures use a fixed aux,
so a second run writes the same bytes. The file is append-only: test_index_vectors.py pins every
row. To add a row, add it at the end of `rows()` and its digest to the test.

Run from open-dart-detection/:

    python3 trainer/tests/fixtures/gen_index_vectors.py
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))

from trainer.indexer.accept import EVERYONE, accept  # noqa: E402
from trainer.indexer.snapshots import build  # noqa: E402
from trainer.tests._index_games import (  # noqa: E402
    DAY, ELEVEN, FIFTEEN, NINE, T0, board_list, correction, end_of, game, leg, new_key, pass_for, pub, random_leg, sign)

ABOUT = ("Append-only. `events` in any order, `curators` and `show` as the reader chose them, and `periods` give "
         "exactly `expect`. docs/INDEX_FORMAT.md describes the lists.")
NEW_YEAR = 1_798_761_600      # midnight in UTC, the first second of 2027
CLUB = [[pub("curator"), "club"]]


def _row(name: str, events: list, *, curators: list | None = None, show: list[str] | None = None,
         periods: tuple[str, ...] = ("all",)) -> dict:
    """`show` None is everybody."""
    done = accept(events, curators=[(key, title) for key, title in curators or []],
                  show=EVERYONE if show is None else show)
    return {
        "name": name, "events": events, "curators": curators or [],
        "show": "everyone" if show is None else show, "periods": list(periods),
        "expect": {
            "results": [[r.root_id, r.view.event_id, r.verified] for r in done.results],
            "refused": [[one.event_id, one.code] for one in done.refusals],
            "unreadable": done.unreadable,
            "lists": [{"kind": s.kind, "tags": [list(tag) for tag in s.tags], "content": s.content}
                      for s in build(done, periods)]}}


def _solo(who: str = "ann", visits: tuple[str, ...] = NINE, run: str = "game-1", board: str = "board-a", **more) -> dict:
    return game(board, run, [who], [leg(visits)], **more)


def _long_match() -> list[dict]:
    """31 legs, won in turn, so the match goes to the last one."""
    rng = random.Random(31)
    legs: list[dict] = []
    while len(legs) < 31:
        seat = len(legs) % 2
        one = random_leg(rng, 2, starter=seat)
        if one["t"].rsplit("|", 1)[1].startswith("%d:" % seat):
            legs.append(one)
    return legs


def rows() -> list[dict]:
    ann = _solo()
    match = game("board-a", "match-1", ["ann", "bob"], [
        leg(ELEVEN, FIFTEEN), leg(FIFTEEN, NINE, starter=1), leg(ELEVEN, FIFTEEN)], mode="match501")
    lost = game("board-a", "game-1", ["ann", "bob"], [leg(NINE, FIFTEEN)])
    ends = pass_for("ann", "board-a")
    listed = board_list("curator", "club", ("board-a", 0, T0 + 5 * DAY), ("board-b", 0, None, T0 + 2 * DAY))
    return [
        _row("one game", [ann]),
        _row("a match", [match]),
        _row("copies and entries that are no events", [ann, _solo("bob", ELEVEN, "game-2"), ann, None, "x", {"id": 1}]),
        _row("two results for one game", [ann, _solo(visits=ELEVEN), _solo("bob", FIFTEEN, "game-2")]),
        _row("a correction changes the winner", [lost, correction(
            lost, [leg(FIFTEEN, ELEVEN)], created=lost["created_at"] + 60, signer="board-a")]),
        _row("a pass that had ended", [
            ann, _solo(run="game-2", played=T0 + 2 * DAY), end_of(ends, by="ann", created=T0 + DAY)]),
        _row("a key that was retired", [
            ann, _solo(run="game-2", played=T0 + 2 * DAY), new_key("board-a", "board-a2", created=T0 + DAY)]),
        _row("boards on a list", [
            ann, _solo("bob", ELEVEN, "game-2", "board-a", played=T0 + 6 * DAY),
            _solo("cat", ELEVEN, "game-3", "board-b"), _solo("cat", NINE, "game-4", "board-b", played=T0 + 3 * DAY),
            _solo("dan", NINE, "game-5", "board-c"), listed], curators=CLUB),
        _row("a clock the board did not trust", [ann, _solo("bob", run="game-2", unknown_time=True)]),
        _row("a player who is not shown", [match], show=[pub("bob")]),
        _row("the same number of darts", [
            _solo("ann", run="game-1", ended=T0 + 901), _solo("bob", run="game-2", ended=T0 + 900),
            _solo("cat", run="game-3", ended=T0 + 900)]),
        _row("double in", [game("board-a", "game-1", ["ann"], [
            {"s": 0, "t": "0:S20,D20,T20|0:T20,T20,T20|0:T20,T20,T17|0:50"}],
            mp={"start": 501, "double_out": True, "double_in": True})]),
        _row("straight out", [game("board-a", "game-1", ["ann"], [
            {"s": 0, "t": "0:T20,T20,T20|0:T20,T20,T20|0:T20,T20,S20|0:S1"}], mp={"start": 501, "double_out": False})]),
        _row("cricket cutthroat", [game("board-a", "game-1", ["ann", "bob"], [
            {"s": 0, "t": "0:T20,T20,T19|1:S18,0,0|0:T18,T17,T16|1:0,0,0|0:T15,50,25"}],
            mode="cricket", mp={"variant": "cutthroat", "targets_mode": "standard"})]),
        _row("a match with 31 legs", [game("board-a", "match-1", ["ann", "bob"], _long_match(), mode="match501")]),
        _row("a bust", [game("board-a", "match-1", ["ann", "bob"], [
            {"s": 0, "t": "0:T20,T20,T20|1:0,0,0|0:T20,T20,T20|1:0,0,0|0:T20,T20,S20|1:0,0,0|0:T20,T19,D12"}],
            mode="match501")]),
        _row("midnight in UTC, and week 53", [
            _solo("ann", ELEVEN, "game-1", played=NEW_YEAR - 600, ended=NEW_YEAR - 1),
            _solo("ann", NINE, "game-2", played=NEW_YEAR - 600, ended=NEW_YEAR),
            _solo("ann", FIFTEEN, "game-3", played=NEW_YEAR + 3 * DAY, ended=NEW_YEAR + 3 * DAY)],
            periods=("2026", "2026-12", "2026-W53", "2027", "2027-01", "2027-W01", "all")),
        _row("a second result signed with a retired key", [
            ann, new_key("board-a", "board-a2", created=T0 + DAY), _solo(visits=ELEVEN, played=T0 + 2 * DAY)]),
        _row("an end with an old date", [lost, end_of(pass_for("bob", "board-a"), by="bob", created=T0 - DAY)]),
        _row("a board that ends a pass for the past", [ann, end_of(ends, by="board-a", created=T0 - DAY)]),
        _row("a catch-up round in which both finish", [game("board-a", "game-1", ["ann", "bob"], [
            {"s": 0, "t": "|".join("%d:%s" % (seat, visit) for visit in NINE for seat in (0, 1))}],
            mp={"start": 501, "double_out": True, "catch_up": True})]),
        _row("ids that name a row of a game", [ann, *(
            _solo("bob", run=run) for run in ("game-2-p0", "game-2-l1", "game-2-fin", "", "g" * 129))]),
        _row("two names and one second", [ann, game(
            "board-b", "game-2", [pass_for("ann", "board-b", name="Annie")], [leg(ELEVEN)])]),
        _row("a second event that is no result", [
            ann, sign("board-a", 1701, ann["created_at"], [["run", "game-1"]]), _solo("bob", run="game-2")]),
        _row("darts after a checkout", [game("board-a", "game-1", ["ann", "bob"], [
            {"s": 0, "t": "0:T20,T20,T10|1:T20,T20,T10|0:D10,S5,S5|1:D10"}],
            mp={"start": 170, "double_out": True, "catch_up": True})]),
    ]


def document() -> str:
    return json.dumps({"_about": ABOUT, "rows": rows()}, indent=1, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    (HERE / "index_vectors.json").write_text(document(), encoding="utf-8", newline="\n")
