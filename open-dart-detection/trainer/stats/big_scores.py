"""180s and 140+ per player, counted from this board's own darts.

The board's leaderboards rank single runs; a lifetime count is not a run, so it is computed
here from the `throws` table whenever it is asked for — retroactive, nothing posted, nothing
stored (180s leaderboards). The room's Standings on the hub count the
same way from the hub's journal.

The counting rule:
  - a visit is ONE player's darts in one round of one game: (run, thrower, round_idx). An
    offline two-player match keeps both players' darts under one run, so the game row alone
    does not say whose dart it is — `context.thrower` does, and the game's player is only the
    fallback (every solo mode);
  - 180 is a visit of exactly 180; 140+ is 140 OR MORE, so a 180 counts there too ("140+ means 140+, that of course includes 180");
  - a busted visit counts as nothing (its points were reverted), a voided dart is in no visit,
    and a visit of more than three live darts counts as nothing — a pull the board once missed
    left four to six darts under one round, and their sum must not pass for a 180;
  - every x01 game counts, finished or not, online or offline: a real 180 thrown in a game that
    was abandoned is still a 180. The unnamed default player is left out.
"""
from __future__ import annotations

from collections import defaultdict

from trainer.games.base import points
from trainer.guest import RESERVED
from trainer.stats.recap import stats_off_for

DARTS_PER_VISIT = 3
# x01 runs per SQL read: one variable each, and an old SQLite allows 999.
RUNS_PER_READ = 400


def _is_x01(mode: str | None) -> bool:
    """Solo x01 at any start and out rule (`x01`, `x01_301`, `x01_so` ...) and the 501 match."""
    m = str(mode or "")
    return m == "match501" or m == "x01" or m.startswith("x01_")


def _norm(name) -> str:
    return str(name or "").strip().lower()


def visit_marks(throws: list[dict], owner: str) -> list[tuple[str, int, float]]:
    """(player, visit total, time of its last dart) for every countable visit of ONE run's
    non-voided throws. `owner` is the run's player, for darts that name no thrower."""
    by_player: dict = defaultdict(list)
    for t in throws:
        if t.get("voided"):
            continue
        thr = (t.get("context") or {}).get("thrower")
        by_player[_norm(thr) if thr else owner].append(t)
    out = []
    for player, stream in by_player.items():
        for darts in _visits(stream):
            if len(darts) > DARTS_PER_VISIT or any((d.get("context") or {}).get("bust") for d in darts):
                continue
            total = sum(points(d["score"]) for d in darts)
            out.append((player, total, max(float(d.get("captured_ts") or 0.0) for d in darts)))
    return out


def _visits(stream: list[dict]) -> list[list[dict]]:
    """One player's darts of one run, in the order thrown, cut into visits.

    A visit ends where the round number changes — and where the dart number starts again
    within the same round: a game resumed after a trainer restart counts rounds from 0 again
    under the same run id, so the round number alone merged two visits (two real 180s became
    six darts and counted nothing; a one-dart and a two-dart visit became a phantom 180)."""
    out: list[list[dict]] = []
    prev_round, prev_dart = object(), None
    for t in stream:
        rnd, dart = t.get("round_idx"), t.get("dart_in_visit")
        restarted = (prev_dart is not None and dart is not None and int(dart) <= int(prev_dart))
        if rnd != prev_round or restarted or not out:
            out.append([])
        out[-1].append(t)
        prev_round, prev_dart = rnd, dart
    return out


def _stats_off_names(config) -> frozenset:
    """Normalized names whose seat is stats_off on this game (empty → nobody)."""
    off = stats_off_for(config)
    if not off:
        return frozenset()
    players = (config or {}).get("players") if isinstance(config, dict) else None
    if not isinstance(players, list):
        return frozenset()
    return frozenset(_norm(p) for i, p in enumerate(players) if i < len(off) and off[i])


def big_scores(store, since_ts: float = 0.0, limit: int = 50) -> list[dict]:
    """One row per player with a 140+ in the window: {player, n180, n140, last_ts}, best first
    (180s, then 140+, then the most recent). `since_ts` = 0 is all time."""
    games = [g for g in store.games() if _is_x01(g.get("mode"))]
    owner = {g["run_id"]: _norm(g.get("player")) for g in games}
    # Mixed match501 keeps one tracked row; skip stats_off seats so 180/140+ stay clean.
    off_by_run = {g["run_id"]: _stats_off_names(g.get("config")) for g in games}
    by_run: dict = defaultdict(list)
    runs = list(owner)
    for i in range(0, len(runs), RUNS_PER_READ):
        for t in store.throws_for_runs(runs[i:i + RUNS_PER_READ]):
            by_run[t["run_id"]].append(t)
    acc: dict = {}
    for run_id, throws in by_run.items():
        skipped = off_by_run.get(run_id) or frozenset()
        for player, total, ts in visit_marks(throws, owner[run_id]):
            if (total < 140 or ts < float(since_ts or 0.0) or not player
                    or player in RESERVED or player in skipped):
                continue
            row = acc.setdefault(player, {"player": player, "n180": 0, "n140": 0, "last_ts": 0.0})
            row["n140"] += 1
            row["n180"] += 1 if total == 180 else 0
            row["last_ts"] = max(row["last_ts"], ts)
    rows = sorted(acc.values(), key=lambda r: (-r["n180"], -r["n140"], -r["last_ts"]))
    return rows[:max(1, int(limit))]
