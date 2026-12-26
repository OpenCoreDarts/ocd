"""Synthetic and real-hub 2-player journal corpus helpers for the N-seat refactor.

Not a pytest module — imported by test_nseat_golden_synth.py and test_nseat_golden_hub.py.
"""
from __future__ import annotations

import copy
import hashlib
import json
import random
from typing import Any

from trainer.games.base import Throw
from trainer.games.registry import make_game
from trainer.tournament.replay import apply_rewinds, replay_match, throw_plan

SYNTH_SEEDS = range(300)

_HIGH_POOL = (
    "T20", "T20", "T20", "T19", "T19", "T18",
    "S20", "S20", "S19", "S18", "D20", "BULL", "25", "S5", "S1", "MISS",
)
_LOW_POOL = (
    "S20", "S16", "S10", "S8", "S4", "S2", "S1",
    "D20", "D16", "D10", "D8", "D4", "D2", "D1",
    "T20", "T19", "25", "BULL", "MISS",
)


def _snapshot(g) -> dict:
    return {"cur": g.cur, "legs": list(g.legs), "remaining": [s.score for s in g.games]}


def _parse_dart(label: str) -> Throw:
    s = str(label).strip().upper()
    if s in ("BULL", "DBULL", "D25"):
        return Throw("BULL", None, "bull")
    if s in ("25", "SBULL", "S25"):
        return Throw("25", None, "25")
    if s == "MISS":
        return Throw("MISS", None, "miss")
    if s[0] in ("S", "D", "T") and s[1:].isdigit():
        ring = {"S": "single", "D": "double", "T": "triple"}[s[0]]
        return Throw(s, int(s[1:]), ring)
    if s.isdigit():
        n = int(s)
        return Throw("S%d" % n, n, "single")
    raise ValueError("unexpected dart label: %r" % (label,))


def journal_digest(cfg: dict, players: list[str], events: list[dict]) -> str:
    """Canonical sha256 fingerprint of replaying a 2-player journal step-by-step.

    Also invokes replay_match() directly so its own snapshot/divergence checks are
    always exercised alongside per-throw state()/scoreboard() capture.
    """
    g_ref = replay_match(cfg, players, events)

    leg_starter = int(cfg.get("leg_starter", 0) or 0)
    g: Any = make_game("match501", {
        "players": list(players),
        "legs_to_win": int(cfg["legs_to_win"]),
        "start": int(cfg.get("start", 501)),
        "double_out": cfg.get("double_out", True),
        "ranked": False,
        "leg_starter": leg_starter,
    })

    cleaned = apply_rewinds(events)
    surviving = throw_plan(cleaned)
    steps: list = []
    idx = -1
    visit = 1
    for e in cleaned:
        t = e.get("type")
        if t == "starter_resolved":
            pick = int(e["starter"])
            g.leg_starter = pick
            g.cur = pick
            continue
        if t == "throw_committed":
            idx += 1
            row = surviving.get(idx)
            if row is None:
                continue
            ctx = copy.deepcopy(dict(g.throw_context() or {}))
            gev = g.apply_throw(Throw(row["score"], row.get("sector"), row["ring"],
                                      row.get("x"), row.get("y")))
            steps.append([
                row.get("seq"),
                ctx,
                [[ev.type, copy.deepcopy(ev.payload)] for ev in gev],
                visit,
                copy.deepcopy(g.state()),
                copy.deepcopy(g.scoreboard()),
            ])
        elif t == "visit_ended":
            g.commit_visit_end()
            visit += 1
        elif t == "visit_pull":
            g.new_visit()
            visit += 1

    final_snap = _snapshot(g)
    assert final_snap == _snapshot(g_ref), "digest loop diverged from replay_match"
    assert g.result == g_ref.result, "digest result diverged from replay_match"

    payload = {
        "steps": steps,
        "final": final_snap,
        "result": list(g.result) if isinstance(g.result, tuple) else g.result,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def synth_journal(seed: int) -> tuple[dict, list[str], list[dict]]:
    """Deterministic hub-form 2-player journal driven by a real match501 game."""
    rng = random.Random(seed)
    legs_to_win = (1, 2, 3)[seed % 3]
    leg_starter = (seed // 3) % 2
    players = ["P0", "P1"]
    cfg = {
        "legs_to_win": legs_to_win,
        "start": 501,
        "double_out": True,
        "leg_starter": leg_starter,
    }
    g: Any = make_game("match501", {
        "players": list(players),
        "legs_to_win": legs_to_win,
        "start": 501,
        "double_out": True,
        "ranked": False,
        "leg_starter": leg_starter,
    })

    seq = 0
    events: list[dict] = [{
        "type": "match_started",
        "seq": seq,
        "set": 1,
        "players": list(players),
        "entrants": [0, 1],
        "legs_to_win": legs_to_win,
        "start": 501,
        "double_out": True,
        "starter": leg_starter,
        "ranked": False,
    }]
    seq += 1

    darts_total = 0
    while not g.is_over and darts_total < 400:
        cur = g.cur
        sub = g.games[cur]
        darts_left = max(1, 3 - sub.dart_in_visit)
        plan = g.plan(darts_left)

        # Pick a throw: cover intentional busts on dart 1/2/3, checkouts, and scoring.
        if sub.score <= 60 and not sub._visit_busted and rng.random() < 0.14:
            dart = _parse_dart("T20")
        elif plan and rng.random() < 0.78:
            dart = _parse_dart(plan[0])
        elif sub.score > 170:
            dart = _parse_dart(rng.choice(_HIGH_POOL))
        else:
            dart = _parse_dart(rng.choice(_LOW_POOL))

        leg_before = sum(g.legs) + 1
        gev = g.apply_throw(dart)
        darts_total += 1

        ev_types = {e.type for e in gev}
        busted = any(e.type == "bust" or bool(e.payload.get("busted")) for e in gev)
        row: dict = {
            "type": "throw_committed",
            "seq": seq,
            "set": 1,
            "leg": leg_before,
            "entrant": cur,
            "score": dart.score,
            "sector": dart.sector,
            "ring": dart.ring,
            "x": dart.x,
            "y": dart.y,
            "after": _snapshot(g),
        }
        if busted:
            row["busted"] = True
        events.append(row)
        seq += 1

        if "game_over" in ev_types or g.is_over:
            break

        if "leg_complete" in ev_types:
            g.new_visit()
            events.append({"type": "visit_pull", "seq": seq, "set": 1})
            seq += 1
            if "decider" in ev_types:
                pick = rng.randrange(2)
                g.leg_starter = pick
                g.cur = pick
                events.append({
                    "type": "starter_resolved",
                    "seq": seq,
                    "set": 1,
                    "starter": pick,
                    "reason": "bulloff",
                })
                seq += 1
            continue

        if "round_complete" in ev_types:
            g.new_visit()
            events.append({"type": "visit_pull", "seq": seq, "set": 1})
            seq += 1
            continue

        # Mid-visit (dart 1 or 2 still standing): exercise commit_visit_end + early pulls.
        if busted:
            r = rng.random()
            if r < 0.45:
                g.commit_visit_end()
                events.append({"type": "visit_ended", "seq": seq, "set": 1})
                seq += 1
                if rng.random() < 0.5:
                    g.new_visit()
                    events.append({"type": "visit_pull", "seq": seq, "set": 1})
                    seq += 1
            elif r < 0.75:
                g.new_visit()
                events.append({"type": "visit_pull", "seq": seq, "set": 1})
                seq += 1
            # else: throw remaining dead dart(s) in the busted visit
        else:
            r = rng.random()
            if r < 0.05:
                g.new_visit()
                events.append({"type": "visit_pull", "seq": seq, "set": 1})
                seq += 1
            elif r < 0.08:
                g.commit_visit_end()
                events.append({"type": "visit_ended", "seq": seq, "set": 1})
                seq += 1

    if not g.is_over:
        raise AssertionError("synth_journal(%d) did not finish within 400 darts" % seed)
    return cfg, players, events
