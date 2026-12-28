"""Signed games for the indexer's tests and vectors: synthetic keys, synthetic names.

A key is the SHA-256 of its label, so a second run makes the same keys. Signatures use a fixed
32-byte aux, so a second run writes the same bytes.
"""
from __future__ import annotations

import functools
import hashlib
import json
import random
from collections.abc import Sequence
from typing import Any

from trainer import identity, ocd_verify
from trainer.games.registry import make_game

T0 = 1_790_000_000            # a day in September 2026
DAY = 86_400
_AUX = b"\x00" * 32

# One seat's visits of a 501 leg, checkout last.
NINE = ("T20,T20,T20", "T20,T20,T20", "T20,T19,D12")
ELEVEN = ("T20,T20,T20", "T20,T20,T20", "S20,S20,S20", "T19,D12")
FIFTEEN = ("T20,S20,S20", "T20,S20,S20", "T20,S20,S20", "T20,S20,S20", "T17,S10,D20")


@functools.lru_cache(maxsize=None)
def key(label: str) -> identity.Identity:
    return identity.Identity(hashlib.sha256(b"ocd-index:" + label.encode()).digest())


@functools.lru_cache(maxsize=None)
def pub(label: str) -> str:
    return key(label).pubkey_xonly.hex()


def sign(label: str, kind: int, created_at: int, tags: list, content: str = "") -> dict:
    from coincurve import PrivateKey
    evt: dict = {"pubkey": pub(label), "created_at": created_at, "kind": kind, "tags": tags, "content": content}
    evt["id"] = ocd_verify.event_id(evt)
    evt["sig"] = PrivateKey(key(label)._secret).sign_schnorr(bytes.fromhex(evt["id"]), _AUX).hex()
    return evt


@functools.lru_cache(maxsize=None)
def _pass(player: str, board: str, created_at: int, expires: int | None, name: str) -> str:
    third = ["length", "permanent"] if expires is None else ["expiration", str(expires)]
    seed = hashlib.sha256(("%s/%s/%d" % (player, board, created_at)).encode()).hexdigest()
    return json.dumps(sign(player, 31210, created_at, [
        ["d", seed[:32]], ["guest", pub("visit of " + player)], ["venue", board], third,
        ["scope", "play"], ["scope", "stats:write"], ["name", name], ["nonce", seed[32:]],
    ], "ocd-consent:v1:" + pub(board)))


def pass_for(player: str, board: str, *, created_at: int = T0 - 400 * DAY, expires: int | None = None,
             name: str | None = None) -> dict:
    """The player's pass for the board: permanent, or until `expires`."""
    return json.loads(_pass(player, board, created_at, expires, name or player.capitalize()))


def game(board: str, run: str, seats: Sequence[str | dict | None], legs: list[dict], *, mode: str = "x01",
         mp: dict | None = None, played: int = T0, ended: int | None = None, created: int | None = None,
         outcome: str = "finished", rules: str = "ocd-rules-1", unknown_time: bool = False,
         signer: str | None = None) -> dict:
    """One kind-1701. A seat is a player's label, a pass, or None for a seat nobody is named on."""
    if mp is None:
        mp = {"start": 501, "double_out": True}
        if mode == "match501":
            mp["legs_to_win"] = (len(legs) + 1) // 2
        elif len(seats) > 1:
            mp["catch_up"] = False
    ended = played + 900 if ended is None else ended
    created = ended + 5 if created is None else created
    passes, pl = [], []
    for i, who in enumerate(seats):
        if who is None:
            pl.append({"seat": i, "anon": True})
            continue
        held = pass_for(who, board) if isinstance(who, str) else who
        passes.append(held)
        pl.append({"seat": i, "pk": held["pubkey"], "name": held["tags"][6][1], "pass": held["id"]})
    win = None
    if outcome == "finished" and rules == ocd_verify.RULES_ID:
        win = ocd_verify.replay_legs(mode, mp, len(seats), legs).win
    body: dict = {
        "v": 1, "gid": run, "rig": board, "mode": mode, "rules": rules, "mp": mp, "outcome": outcome,
        "played_ts": played, "ended_ts": ended, "dur": max(0, ended - played), "pl": pl, "legs": legs,
        "win": win, "cor": ocd_verify.count_corrected(legs) if legs else 0, "passes": passes,
    }
    tags = [["v", "1"], ["run", run], ["m", mode]]
    tags += [["p", p["pubkey"]] for p in passes] + [["e", p["id"]] for p in passes]
    if unknown_time:
        body["tu"] = True
        tags.append(["tu", "1"])
    return sign(signer or board, 1701, created, tags, ocd_verify.canonical_json(body))


def correction(original: dict, legs: list[dict], *, created: int, signer: str, ended: int | None = None,
               outcome: str = "finished") -> dict:
    """The whole result again with other darts: kind 1706."""
    body = json.loads(original["content"])
    body["legs"], body["outcome"] = legs, outcome
    body["ended_ts"] = body["ended_ts"] if ended is None else ended
    body["dur"] = max(0, body["ended_ts"] - body["played_ts"])
    body["cor"] = ocd_verify.count_corrected(legs)
    body["win"] = (ocd_verify.replay_legs(body["mode"], body["mp"], len(body["pl"]), legs).win
                   if outcome == "finished" else None)
    return sign(signer, 1706, created, original["tags"] + [["corrects", original["id"]]],
                ocd_verify.canonical_json(body))


def end_of(held: dict, *, by: str, created: int) -> dict:
    return sign(by, 1703, created, [["e", held["id"]], ["venue", held["tags"][2][1]]])


def new_key(board: str, successor: str, *, created: int) -> dict:
    return sign(board, 1716, created, [["p", pub(successor)], ["venue", board]])


def board_list(curator: str, name: str, *entries: Sequence, created: int = T0) -> dict:
    """`entries`: (board label, since, until or None, tainted_from or None); the last two may be left out."""
    made: dict[str, Any] = ocd_verify.build_board_list(name, [
        ocd_verify.BoardEntry(pub(e[0]), e[1], *(tuple(e[2:]) + (None, None))[:2]) for e in entries])
    return sign(curator, made["kind"], created, made["tags"], made["content"])


def leg(*seats: Sequence[str], starter: int = 0) -> dict:
    """A leg where the seats throw in turn. It ends with the last visit of the first seat that runs out."""
    visits: list[str] = []
    n = len(seats)
    for i in range(10_000):
        seat = (starter + i) % n
        at = i // n
        visits.append("%d:%s" % (seat, seats[seat][at]))
        if at == len(seats[seat]) - 1:
            return {"s": starter, "t": "|".join(visits)}
    raise AssertionError("leg")


def random_leg(rng: random.Random, seats: int, *, starter: int = 0, start: int = 501, double_out: bool = True,
               double_in: bool = False) -> dict:
    """A leg thrown at random but aimed at a way out. It ends with the first checkout."""
    solo = [make_game("x01", {"start": start, "double_out": double_out, "double_in": double_in})
            for _ in range(seats)]
    visits: list[str] = []
    seat = starter
    while True:
        one: Any = solo[seat]
        darts: list[str] = []
        for _ in range(rng.choice((3, 3, 3, 3, 2))):
            left = one.score
            if double_in and not one.opened:
                tok = rng.choice(("D20", "S20"))
            elif left <= 40 and left % 2 == 0:
                tok = rng.choice(("D%d" % (left // 2), "0", "S1"))
            elif left <= 60:
                tok = rng.choice(("S1", "S3", "S10", "T20", "0"))
            else:
                tok = rng.choice(("T20", "T20", "S20", "T19", "S5", "25", "50", "0", "S20!"))
            darts.append(tok)
            one.apply_throw(ocd_verify.token_throw(tok))
            if one.is_over:
                break
        visits.append("%d:%s" % (seat, ",".join(darts)))
        if one.is_over:
            return {"s": starter, "t": "|".join(visits)}
        one.new_visit()
        seat = (seat + 1) % seats
