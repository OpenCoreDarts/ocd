"""Bermuda Triangle / Halve-It: hit the round's target, or your whole total is HALVED.

Thirteen rounds climbing 12→20, then two bull finishes. Miss with all three darts and everything
you have built up is cut in half (rounded down) — a big score is a liability until the next round
is banked.

  1:12  2:13  3:14  4:any DOUBLE  5:15  6:16  7:17  8:any TRIPLE
  9:18  10:19  11:20  12:Bull (inner OR outer, both 25)  13:Inner bull only (50)

Number rounds: single/double/triple of that number all score at full value (T20 = 60).
Any-double / any-triple: only that ring counts, full multiplier (D16 = 32, T17 = 51).

`round_sequence` may override the list for tests; the shipped default is the classic 13 only.
"""
from __future__ import annotations

from typing import ClassVar

from trainer.games.base import DARTS_PER_VISIT, GameEvent, MetricKind, points, scoreboard, Throw

# Classic 13-round Bermuda Triangle / Halve-It.
# "D" = any double · "T" = any triple · "Bull25" = either bull ring at 25 · "IB" = inner bull 50 only.
DEFAULT_ROUNDS: list = [12, 13, 14, "D", 15, 16, 17, "T", 18, 19, 20, "Bull25", "IB"]


def _target_text(t) -> str:
    """Player-facing target text. The two bull rounds are the ones people get wrong, so both name
    the ring AND the score: round 12 takes either bull ring and pays 25 either way (the red centre
    does NOT pay its usual 50 there), round 13 takes the red centre only, for 50. Standard naming:
    the green ring is the OUTER BULL (25), the red centre is the BULLSEYE / inner bull (50)."""
    return {"D": "any DOUBLE", "T": "any TRIPLE",
            "Bull25": "ANY BULL (25)", "IB": "BULLSEYE (50)", "Bull": "BULL"}.get(t, str(t))


def _slot_text(t) -> str:
    """Short enough for the UI's dart slots — the bull rounds carry their score, since that is the
    whole difference between them."""
    return {"D": "any D", "T": "any T",
            "Bull25": "bull 25", "IB": "bull 50", "Bull": "BULL"}.get(t, str(t))


def _display_of(t):
    """Board-highlight target for a round entry. Both bull rounds highlight "Bull" so the existing
    board path fires; IB narrows to the centre via _ring_of."""
    return {"D": "Double", "T": "Triple",
            "Bull25": "Bull", "IB": "Bull", "Bull": "Bull"}.get(t, t)


def _ring_of(t):
    """Which ring to light. A number round scores on S/D/T, so light the whole segment; the
    double/triple rounds light that ring right round the board. IB uses "double" as the existing
    UI's cue for "inner bull only"."""
    return {"D": "double", "T": "triple",
            "Bull25": "bull", "IB": "double", "Bull": "bull"}.get(t, "segment")


class Bermuda:
    """Bermuda Triangle (Halve-It). Highest total after the round sequence wins."""

    name = "bermuda"
    metric_kind: ClassVar[MetricKind] = "higher_better"

    def __init__(self, rounds: list | None = None, round_up: bool = False,
                 double_face_value: bool = False):
        self.rounds = list(rounds) if rounds else list(DEFAULT_ROUNDS)
        self.round_up = round_up                  # variant: halving rounds UP instead of down
        self.double_face_value = double_face_value
        self.round_idx = 0
        self.dart_in_round = 0
        self.score = 0
        self.round_score = 0                      # points banked THIS round (0 -> halve at round end)
        self.darts_thrown = 0
        self.halved = 0                           # how many rounds you've been halved (for the label)
        self._last_halved = False
        self._over = False
        # The visit's ROUND INDEX, not its rendered target: every displayed value (target text,
        # ring, slot text) derives from this one held field. Holding a rendered string instead cost
        # us two bugs — the ring went live while the target held, and "Bull25"/"IB" both render as
        # "Bull", so a string comparison could not tell the hold from the release.
        self._visit_idx = self.round_idx

    @classmethod
    def init(cls, config: dict) -> "Bermuda":
        seq = config.get("round_sequence") or config.get("rounds")
        if isinstance(seq, int):                  # {"rounds": 13} = how MANY, not which
            seq = DEFAULT_ROUNDS[:max(1, min(seq, len(DEFAULT_ROUNDS)))]
        return cls(rounds=seq,
                   round_up=bool(config.get("round_up", False)),
                   double_face_value=bool(config.get("double_face_value", False)))

    # --- scoring one dart against the round's target -------------------------------------------
    def _dart_value(self, t: Throw) -> int:
        """Points for this dart on THIS round's target — 0 if it isn't on target.

        A dart that misses the board entirely, or bounces out, is still a thrown dart worth 0: that
        is what puts you at risk of the halving."""
        tgt = self.rounds[self.round_idx]
        sector = t.sector or 0                    # None only for a bounce, which is ring "miss"
        if tgt == "D":
            if t.ring != "double":                # a triple on the right number does NOT count
                return 0
            return sector if self.double_face_value else 2 * sector
        if tgt == "T":
            if t.ring != "triple":                # a double does NOT count
                return 0
            return 3 * sector
        if tgt == "Bull25":
            # Round 12: outer OR inner bull — both score 25 (not the usual 50 for the red centre).
            if t.ring in ("bull", "25"):
                return 25
            return 0
        if tgt == "IB":
            # Round 13: inner bullseye only, full 50.
            return 50 if t.ring == "bull" else 0
        if tgt == "Bull":
            # Optional custom-sequence alias: standard bull scoring (50 / 25).
            if t.ring == "bull":
                return 50
            if t.ring == "25":
                return 25
            return 0
        # a number round: single/double/triple of that number all score (1x/2x/3x face value)
        if t.sector == tgt and t.ring in ("single", "double", "triple"):
            return points(t.score)
        return 0

    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if self._over:
            return []
        if self.dart_in_round == 0 and self._visit_idx != self.round_idx:
            self.catch_up_display()
        self.darts_thrown += 1
        self.dart_in_round += 1
        gained = self._dart_value(t)
        self.round_score += gained
        evs = [GameEvent("score_update", {"dart": t.score, "gained": gained,
                                          "score": self.score, "round_score": self.round_score,
                                          "hit": gained > 0, "target": self.current_target})]
        if self.dart_in_round >= DARTS_PER_VISIT:
            evs.extend(self._end_round())
        return evs

    def _end_round(self) -> list[GameEvent]:
        """Bank the round — or halve everything. This is the game."""
        evs: list[GameEvent] = []
        if self.round_score > 0:
            self.score += self.round_score
            self._last_halved = False
        else:
            before = self.score
            # ROUNDED DOWN (137 -> 68). 0 stays 0.
            self.score = -(-self.score // 2) if self.round_up else self.score // 2
            self.halved += 1
            self._last_halved = True
            evs.append(GameEvent("halved", {"from": before, "to": self.score,
                                            "target": self.current_target}))
        self.round_idx += 1
        self.dart_in_round = 0
        self.round_score = 0
        if self.round_idx >= len(self.rounds):
            self._over = True
            evs.append(GameEvent("game_over", {"score": self.score, "metric": self.metric,
                                               "halved": self.halved}))
        else:
            evs.append(GameEvent("target_change", {"target": self.current_target}))
        return evs

    def new_visit(self) -> None:
        """A pull ends the round even if fewer than 3 darts were thrown (they got what they got —
        and if none of them hit, the halving still applies). Idempotent: a normal pull after 3 darts
        has already ended the round, so this is a no-op."""
        if not self._over and self.dart_in_round > 0:
            self._end_round()
        self.catch_up_display()

    def catch_up_display(self) -> None:
        self._visit_idx = self.round_idx           # the pull is the ONE moment the highlight moves

    @property
    def display_target(self):
        """What the board highlights: the round's target, held until the darts are pulled. round_idx
        advances on the 3rd dart (so scoring/round-end are right at once), but the highlight must not
        jump while the darts are still in the board — and in 2-player it would show the next thrower
        the wrong target. See AroundTheWorld.display_target."""
        return None if self._over else _display_of(self._held_round())

    def _held_round(self):
        """The round entry the display is pinned to — the visit's round until the darts are pulled."""
        return self.rounds[min(self._visit_idx, len(self.rounds) - 1)]

    def throw_context(self) -> dict:
        """PRE-apply stats context. round_target is the RAW sequence entry (12 | 'D' | 'T' |
        'Bull25' | 'IB'), not the display string — halve-rate-per-round-type groups on it."""
        if self._over:
            return {}
        # Both fields LIVE, and deliberately not `self.target_ring` — that one is the held DISPLAY
        # ring. Stats describe the round the next dart scores in; mixing in a held value would file
        # a dart under one round with the previous round's ring.
        return {"round_target": self.rounds[self.round_idx],
                "target_ring": _ring_of(self.rounds[self.round_idx]),
                "hit_so_far": self.round_score > 0, "round_score_so_far": self.round_score,
                "dart_in_round": self.dart_in_round}

    # --- what the UI needs ----------------------------------------------------------------------
    @property
    def current_target(self):
        if self._over:
            return None
        # LIVE — this is the scoring truth (which round a dart thrown now belongs to), not what the
        # board shows. The display equivalent is display_target, which holds until the pull.
        return _display_of(self.rounds[self.round_idx])

    @property
    def target_ring(self):
        """Which ring to light — HELD with display_target until the pull, because the two are one
        highlight: render.ts pairs them (highlightTarget(display_target, target_ring)) and so does
        the LED path. A live ring under a held target lights D14 while the board still says 14."""
        if self._over:
            return None
        return _ring_of(self._held_round())

    def plan(self, darts_left: int) -> list[str]:
        """All three darts go at the same target — that's the round."""
        if self._over:
            return []
        # Held with the highlight: after the 3rd dart the live round is already the next one.
        return [_slot_text(self._held_round())] * darts_left

    def scoreboard(self) -> dict:
        """The total IS the game — and it's the thing about to be halved."""
        if self._over:
            return scoreboard(self.score, "final score",
                              "halved %dx" % self.halved if self.halved else "never halved")
        # "at …" follows the highlight, through the SAME renderer as the live text — derived from
        # the held round, never from comparing rendered strings.
        at = _target_text(self._held_round())
        return scoreboard(self.score, "score",
                          "at %s" % at,
                          "round %d/%d" % (self.round, len(self.rounds)),
                          "HALVED!" if self._last_halved else None)

    @property
    def live_round(self) -> int:
        return min(self.round_idx + 1, len(self.rounds))

    @property
    def round(self) -> int:
        return min(self._visit_idx + 1, len(self.rounds))

    @property
    def is_over(self) -> bool:
        return self._over

    @property
    def metric(self) -> float:
        return float(self.score)

    def state(self) -> dict:
        return {
            "game": self.name,
            "score": self.score,
            "round": self.round,
            "rounds": len(self.rounds),
            "target": self.current_target,
            "round_score": self.round_score,
            "dart_in_round": self.dart_in_round,
            "darts_thrown": self.darts_thrown,
            "halved": self.halved,
            "last_halved": self._last_halved,
            "sequence": [_slot_text(r) for r in self.rounds],
            "is_over": self._over,
        }
