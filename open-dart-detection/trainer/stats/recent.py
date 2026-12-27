"""A player's recent games for the home screen (GET /home/recent).

Pure: takes `StatsStore.games()` rows, never touches the store. One entry per stats key (the
mode, plus start score and out rule for X01 — the same key the stats pane uses), newest first.
A row that cannot be read (no end time, a summary that is not an object, a metric that is not a
number) is skipped, never an error: the home must render on any board's history.
"""
from __future__ import annotations

from trainer.stats.player import label_for
from trainer.stats.recap import norm_player, player_stats_off
from trainer.stats.window import mode_key, variant_of
from trainer.stats.x01_metrics import is_seat_row, seat_config, stats_mode

MATCH_MODES = {"match501", "cricket", "x01_h2h"}
# The Play tab's own party modes: never a Trainer tile (home_model.ts HIDDEN), so never a Trainer
# quick card either. Rows from before the `origin` marker are recognised by mode.
PLAY_ONLY_MODES = frozenset({"party501", "gotcha", "killer", "tictactoe", "golf", "pin_sniper",
                             "beat_score", "scram"})


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None                      # NaN is not a result


def _players(row: dict) -> list[str]:
    raw = row.get("config")
    cfg = raw if isinstance(raw, dict) else {}
    ps = cfg.get("players")
    return [str(p) for p in ps] if isinstance(ps, list) else []


def _mine(row: dict, me: str) -> bool:
    if player_stats_off(row.get("config") or {}, me):
        return False
    if norm_player(row.get("player")) == me:
        return True
    if is_seat_row(row):
        return False                     # another seat's darts; this player has a row of their own
    return any(norm_player(p) == me for p in _players(row))


def _online(row: dict) -> bool:
    """An online match (ocdarts.com): its rematch belongs to the site, not the home."""
    summary = row.get("summary")
    return isinstance(summary, dict) and bool(summary.get("online"))


def _from_play(row: dict) -> bool:
    """A game started from the Play tab. Play keeps its own last game, so its
    games never fill Trainer's "Play again" or recent cards. A party mode is always Play's. Every
    other game carries its tab in `origin` ("play" / "trainer") and the marker decides; only a row
    from before the marker is guessed from what Play starts: teams, or 3+ players (Trainer's
    1-4-player drills from before then stay off the cards too). Stats are untouched: this decides
    the home's quick cards only."""
    raw = row.get("config")
    cfg = raw if isinstance(raw, dict) else {}
    if row.get("mode") in PLAY_ONLY_MODES:
        return True
    origin = cfg.get("origin")
    if origin is not None:
        return origin == "play"
    return bool(cfg.get("teams")) or len(_players(row)) > 2


def _readable(row: dict) -> bool:
    return (row.get("status") == "finished" and _num(row.get("ended_ts")) is not None
            and isinstance(row.get("config") or {}, dict)
            and (row.get("summary") is None or isinstance(row.get("summary"), dict)))


def _last(row: dict, me: str) -> dict:
    summary = row.get("summary") or {}
    winner = summary.get("winner")
    if len(_players(row)) > 1 and winner:
        return {"kind": "won" if norm_player(winner) == me else "lost", "value": None}
    return {"kind": "value", "value": _num(row.get("metric"))}


def _key(row: dict) -> str | None:
    """The stats key, or None for a row whose config cannot make one (a non-numeric start, rules
    per player and no telling which were this player's)."""
    mode = stats_mode(row.get("mode")) or "unknown"
    cfg = seat_config(row)
    if cfg is None:
        return None
    try:
        return mode_key(mode, variant_of(mode, cfg))
    except (TypeError, ValueError):
        return None


def _owns_metric(row: dict, me: str) -> bool:
    """A row's metric is its own player's result — never a co-player's."""
    return norm_player(row.get("player")) == me


def _entered(name: str) -> str:
    n = (name or "").strip()
    return n or "Player"


def recent_games(games: list[dict], player: str, limit: int = 3) -> list[dict]:
    me = norm_player(player)
    rows = [g for g in games if isinstance(g, dict) and _readable(g) and _mine(g, me)
            and not _online(g) and not _from_play(g)]
    rows.sort(key=lambda g: _num(g.get("ended_ts")) or 0.0, reverse=True)
    out: list[dict] = []
    seen: set[str] = set()
    for row in rows:
        mode = row.get("mode") or "unknown"
        cfg = row.get("config") or {}
        key = _key(row)
        if key is None or key in seen:
            continue
        last = _last(row, me)
        if last["kind"] == "value" and not _owns_metric(row, me):
            continue                     # someone else's result: wait for one of mine
        seen.add(key)
        lower = row.get("metric_kind") == "lower_better"
        same = [_num(g.get("metric")) for g in rows if _key(g) == key and _owns_metric(g, me)]
        vals = [v for v in same if v is not None]
        best = (min(vals) if lower else max(vals)) if vals else None
        out.append({
            "mode": mode,
            "key": key,
            "label": label_for(key),
            "ended_ts": _num(row.get("ended_ts")),
            "with": [_entered(p) for p in _players(row) if norm_player(p) != me],
            "last": last,
            "best": best,
            "lower_better": lower,
            # the board's own identity records stay out of what a page is sent (pass grants, npubs)
            "config": {k: v for k, v in dict(cfg).items() if k not in ("player_npubs", "player_ids")},
        })
        if len(out) >= limit:
            break
    return out


def _game_avg(row: dict, me: str) -> float | None:
    """This player's three-dart average for one X01 game. Solo x01 stores a number. A match stores
    lists by seat, and its `three_dart_avg` list is the FINAL LEG only (recap._summary_avg), so the
    seat's `match_avg` answers; a match that has none is skipped, never read as a scalar."""
    raw = row.get("summary")
    summary = raw if isinstance(raw, dict) else {}
    if row.get("mode") != "match501":
        return _num(summary.get("three_dart_avg"))
    seated = summary.get("players")
    players = seated if isinstance(seated, list) else _players(row)
    seats = [i for i, p in enumerate(players) if norm_player(p) == me]
    avgs = summary.get("match_avg")
    if len(seats) != 1 or not isinstance(avgs, list) or seats[0] >= len(avgs):
        return None
    return _num(avgs[seats[0]])


def x01_average(games: list[dict], player: str, n: int = 10) -> tuple[float | None, int]:
    """Mean three-dart average over this player's last `n` finished X01 games (one value per
    game: the board stores a game's average, not each leg's)."""
    me = norm_player(player)
    rows = [g for g in games if isinstance(g, dict) and _readable(g) and _mine(g, me)
            and stats_mode(g.get("mode")) in ("x01", "match501")]
    rows.sort(key=lambda g: _num(g.get("ended_ts")) or 0.0, reverse=True)
    avgs = [a for a in (_game_avg(g, me) for g in rows) if a is not None][:n]
    if not avgs:
        return None, 0
    return round(sum(avgs) / len(avgs), 1), len(avgs)
