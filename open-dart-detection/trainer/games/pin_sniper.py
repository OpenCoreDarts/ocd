"""Closest to the Pin — millimetre accuracy showdown.

2–4 players, batched 1-dart-per-seat rounds (OpeningPhase pull pattern, ≤3 darts
per visit) but a full playable game: ``is_opening_phase = False``. Closest dart to
the pin wins the round (+1); ties within ``< 0.5 mm`` both score; game tiebreak is
lowest mean distance.
"""
from __future__ import annotations

import math
import random
from typing import ClassVar

from trainer.games.base import GameEvent, MetricKind, scoreboard, Throw
from trainer.games.board_coords import bed_center_mm
from trainer.games.opening import OpeningPhase

# Curated fun pin pool.
TARGET_POOL = (
    "BULL", "T20", "T19", "T18", "D20", "D16", "D8", "D12",
    "D10", "T17", "T14", "D4", "D6", "D18", "S11", "S7",
)
TIE_MM = 0.5


def _dist_to_pin(t: Throw, tx: float, ty: float) -> float:
    if t.x is None or t.y is None:
        return float("inf")
    return math.hypot(float(t.x) - tx, float(t.y) - ty)


def _parse_highlight(label: str) -> tuple[object | None, str | None]:
    """(current_target, target_ring) for the board highlight."""
    if label == "BULL":
        return "Bull", None
    if len(label) >= 2 and label[0] in "DTS":
        try:
            n = int(label[1:])
        except ValueError:
            return None, None
        ring = {"D": "double", "T": "triple", "S": None}[label[0]]
        return n, ring
    return None, None


def normalize_targets(targets, rounds: int) -> list[str]:
    if not isinstance(targets, (list, tuple)) or len(targets) != rounds:
        raise ValueError("pin_sniper targets must have length == rounds (%d)" % rounds)
    out = []
    for raw in targets:
        lab = str(raw).strip().upper()
        if lab == "BULL":
            out.append("BULL")
            continue
        if len(lab) < 2 or lab[0] not in "DTS":
            raise ValueError("pin_sniper unknown bed label: %r" % (raw,))
        try:
            n = int(lab[1:])
        except ValueError as e:
            raise ValueError("pin_sniper unknown bed label: %r" % (raw,)) from e
        if n < 1 or n > 20:
            raise ValueError("pin_sniper unknown bed label: %r" % (raw,))
        out.append("%s%d" % (lab[0], n))
        # Validate geometry resolves.
        bed_center_mm(out[-1])
    return out


def generate_targets(rounds: int, seed: int | None = None) -> list[str]:
    rng = random.Random(seed)
    if rounds <= len(TARGET_POOL):
        return list(rng.sample(TARGET_POOL, rounds))
    return list(rng.choices(TARGET_POOL, k=rounds))


class PinSniper(OpeningPhase):
    """Batched closest-to-pin party game (NOT an opening phase)."""

    name = "pin_sniper"
    is_opening_phase: ClassVar[bool] = False
    bounce_rethrows: ClassVar[bool] = True
    metric_kind: ClassVar[MetricKind] = "higher_better"

    def __init__(self, players: list[str], rounds: int = 5,
                 targets: list[str] | None = None, seed: int | None = None):
        if not (2 <= len(players) <= 4):
            raise ValueError("pin_sniper needs 2–4 players")
        n_rounds = int(rounds)
        if n_rounds < 1:
            raise ValueError("pin_sniper rounds must be >= 1, got %r" % rounds)
        super().__init__(players)
        self.n_rounds = n_rounds
        if targets is not None:
            self.targets = normalize_targets(targets, n_rounds)
        else:
            self.targets = generate_targets(n_rounds, seed)
        n = len(self.players)
        self.points = [0] * n
        self._dist_sum = [0.0] * n
        self._dist_n = [0] * n
        self.avg_dist_mm = [0.0] * n
        self.last_round_results: list[dict] = []
        self._winner: int | None = None
        self._last_thrower: int | None = None
        self._highlight: object | None = None
        self._label = self.targets[0]
        self._tx = 0.0
        self._ty = 0.0
        self._sync_pin()
        self._visit_label = self._label
        self._visit_highlight = self._highlight
        self._visit_ring = self._live_ring
        self.target_ring = self._live_ring

    @classmethod
    def init(cls, config: dict) -> "PinSniper":
        players = list(config.get("players") or [])
        if not players and config.get("player"):
            players = [config["player"]]
        if not players:
            players = ["Player 1", "Player 2"]
        raw_rounds = config.get("rounds", 5)
        rounds = int(raw_rounds) if raw_rounds is not None else 5
        seed = config.get("seed")
        if seed is not None:
            try:
                seed = int(seed)
            except (TypeError, ValueError):
                seed = None
        g = cls(players=players, rounds=rounds, targets=config.get("targets"), seed=seed)
        # Persist resolved pins so resume / stats.db replay the same board.
        config["targets"] = list(g.targets)
        config["rounds"] = g.n_rounds
        return g

    # --- pin for the current round ----------------------------------------------------------
    def _sync_pin(self) -> None:
        idx = min(max(self.rounds - 1, 0), len(self.targets) - 1)
        self._label = self.targets[idx]
        self._tx, self._ty = bed_center_mm(self._label)
        tgt, ring = _parse_highlight(self._label)
        self._highlight = tgt
        # Instance attr (OpeningPhase declares a writable class default); a @property
        # would be a read-only override and fail ty. Held with the highlight until the pull.
        self._live_ring = None if self.is_over else ring
        if not hasattr(self, "_visit_ring"):
            self.target_ring = self._live_ring

    @property
    def current_target(self):
        return None if self.is_over else self._highlight

    @property
    def display_target(self):
        return None if self.is_over else self._visit_highlight

    @property
    def is_over(self) -> bool:
        return self._winner is not None

    @property
    def winner(self) -> str | None:
        return None if self._winner is None else self.players[self._winner]

    @property
    def metric(self) -> float:
        i = self._winner if self._winner is not None else self.cur
        return float(self.points[i])

    def player_metric(self, i: int) -> float:
        return float(self.points[i])

    # --- OpeningPhase hooks -----------------------------------------------------------------
    def on_dart(self, seat: int, t: Throw) -> list[GameEvent]:
        self._last_thrower = seat
        dist = _dist_to_pin(t, self._tx, self._ty)
        return [GameEvent("score_update", {
            "player": self.players[seat],
            "dist_mm": None if math.isinf(dist) else round(dist, 1),
            "target": self._label,
            "hit": dist < float("inf"),
        })]

    def resolve_round(self, round_darts: dict[int, Throw]) -> tuple[list[int], str | None]:
        tx, ty = self._tx, self._ty
        results = []
        dists: dict[int, float] = {}
        for i in self.in_play:
            d = _dist_to_pin(round_darts[i], tx, ty)
            dists[i] = d
        best = min(dists.values())
        winners = {i for i, d in dists.items() if (d - best) < TIE_MM}
        for i in self.in_play:
            d = dists[i]
            won = i in winners
            if won:
                self.points[i] += 1
            # Once any round is non-finite, the seat mean stays +inf forever —
            # a later finite dart must not recompute a finite-only mean.
            if math.isinf(self.avg_dist_mm[i]) or not math.isfinite(d):
                self._dist_n[i] += 1
                self.avg_dist_mm[i] = float("inf")
            else:
                self._dist_sum[i] += d
                self._dist_n[i] += 1
                self.avg_dist_mm[i] = self._dist_sum[i] / self._dist_n[i]
            results.append({
                "player": self.players[i],
                "score": self.points[i],
                "dist_mm": float("inf") if math.isinf(d) else round(d, 1),
                "won": won,
            })
        self.last_round_results = results

        if self.rounds >= self.n_rounds:
            self._set_winner()
            return [], None
        return list(range(len(self.players))), None

    def _finish_round(self) -> list[GameEvent]:
        """Score the round, then sync the next pin after OpeningPhase bumps `rounds`."""
        evs = super()._finish_round()
        if not self.is_over:
            self._sync_pin()
            evs = list(evs) + [GameEvent("target_change", {"target": self._label})]
        return evs

    def completion_events(self) -> list[GameEvent]:
        if self._winner is None:
            return []
        return [GameEvent("game_over", {
            "winner": self.players[self._winner],
            "winner_idx": self._winner,
            "points": list(self.points),
            "avg_dist_mm": [
                None if math.isinf(a) else round(a, 1) for a in self.avg_dist_mm
            ],
            "metric": self.metric,
        })]

    def _set_winner(self) -> None:
        # Highest points; tiebreak lowest mean mm.
        order = sorted(
            range(len(self.players)),
            key=lambda i: (-self.points[i], self.avg_dist_mm[i]),
        )
        self._winner = order[0]
        self.target_ring = None

    # --- engine surface ---------------------------------------------------------------------
    def begin_visit(self) -> None:
        """Open the next pull batch. Does NOT clear mid-round `_round_darts`."""
        return None

    def new_visit(self) -> None:
        self.begin_visit()
        self.catch_up_display()

    def catch_up_display(self) -> None:
        super().catch_up_display()
        self._visit_label = self._label
        self._visit_highlight = self._highlight
        self._visit_ring = getattr(self, "_live_ring", self.target_ring)
        self.target_ring = None if self.is_over else self._visit_ring

    def throw_context(self) -> dict:
        if self.is_over:
            return {}
        return {
            "target": self._label,
            "target_mm": {"x": self._tx, "y": self._ty},
            "round": self.rounds,
            "thrower": self.players[self.cur],
        }

    def plan(self, darts_left: int) -> list[str]:
        if self.is_over or darts_left <= 0:
            return []
        lab = self._visit_label if not self.is_over else self._label
        return [lab] * darts_left

    def scoreboard(self) -> dict:
        i = self.display_current if not self.is_over else (self._winner or 0)
        if self.is_over:
            return scoreboard(self.points[self._winner or 0], "final",
                              "%s wins" % self.players[self._winner or 0])
        avg = self.avg_dist_mm[i]
        info = (None if self._dist_n[i] == 0
                else ("—" if math.isinf(avg) else "%.1f mm" % avg))
        return scoreboard(self.points[i], "Rd %d/%d · %s" % (self.round, self.n_rounds, self._visit_label),
                          info=info)

    @property
    def display_current(self) -> int:
        if self._last_thrower is not None and not self.is_over:
            # While a batch is mid-flight, prefer the live thrower (cur); after the
            # last seat of a batch, hold the last thrower until the next dart.
            if self.remaining_in_round > 0:
                return self.cur
            return self._last_thrower
        return self.cur

    @property
    def display_current_player(self) -> str | None:
        return None if self.is_over else self.players[self.display_current]

    def standings(self) -> list[dict]:
        keyed: list[tuple[float, float, dict]] = []
        for i, p in enumerate(self.players):
            avg = self.avg_dist_mm[i]
            metric = float(self.points[i])
            avg_out = None if math.isinf(avg) else round(avg, 1)
            keyed.append((-metric, float("inf") if avg_out is None else float(avg_out), {
                "player": p,
                "metric": metric,
                "label": "%d pts" % self.points[i],
                "avg_dist_mm": avg_out,
            }))
        keyed.sort(key=lambda t: (t[0], t[1]))
        rows = []
        for rank, (_neg_m, _avg, r) in enumerate(keyed, 1):
            r["rank"] = rank
            rows.append(r)
        return rows

    def player_view(self, i: int) -> dict:
        avg = self.avg_dist_mm[i]
        last = None
        for row in self.last_round_results:
            if row["player"] == self.players[i]:
                last = row["dist_mm"]
                break
        mm_bits = []
        if last is not None and last != float("inf"):
            mm_bits.append("%.1f mm" % last)
        elif last == float("inf"):
            mm_bits.append("—")
        if self._dist_n[i] and not math.isinf(avg):
            mm_bits.append("avg %.1f" % avg)
        info = " · ".join(mm_bits) if mm_bits else None
        return {
            "player": self.players[i],
            "score": self.points[i],
            "points": self.points[i],
            "avg_dist_mm": None if math.isinf(avg) else round(avg, 1),
            "last_dist_mm": (None if last is None or last == float("inf") else last),
            "scoreboard": scoreboard(self.points[i], info=info),
        }

    def state(self) -> dict:
        # Do NOT use state_envelope — that stamps opening_phase=True.
        return {
            "game": self.name,
            "multiplayer": True,
            "players": list(self.players),
            "current": self.cur,
            "current_player": self.current_player,
            "display_current": self.display_current,
            "display_current_player": self.display_current_player,
            "round": self.round,
            "rounds": self.n_rounds,
            "target_label": None if self.is_over else self._visit_label,
            "target_mm": None if self.is_over else {"x": self._tx, "y": self._ty},
            "target": self.current_target,
            "batch_seats": list(self.batch_seats),
            "remaining_in_round": self.remaining_in_round,
            "last_round": list(self.last_round_results),
            "per_player": [self.player_view(i) for i in range(len(self.players))],
            "standings": self.standings(),
            "points": list(self.points),
            "avg_dist_mm": [
                None if math.isinf(a) else round(a, 1) for a in self.avg_dist_mm
            ],
            "winner": (self.players[self._winner] if self._winner is not None else None),
            "is_over": self.is_over,
        }
