"""Central's restore record -> local stats.db rows.

Idempotent by run_id: any games row that already existed locally BEFORE this call keeps all its
throws untouched. Everything written here is backfilled=1 — capture-time facts came from central,
not from this rig's live commits. Pre-run_id throws land in one synthetic
'legacy-<session>-<mode>' game per (session, mode); a run_id throw whose Highscore row is missing
(abandoned game) gets the same treatment under its real run_id, status 'legacy'. That includes
every match: central keeps no finished record for one, and one seat's darts cannot tell a lost match
from an abandoned one, so it stays 'legacy'. A game is filed under its own
name, never its leaderboard key (`canonical`); a board restored before that is healed on open
(`relabel_restored`).
"""
from __future__ import annotations

import json
import re
from datetime import datetime

from trainer.stats.detection import PLAYER_ORIGINS

# Central's Highscore rows are filed under the LEADERBOARD key, not the game's name. A restored game
# must be filed under the game's own name, or Stats and the coach never see it (a
# restore filed 41 X01 legs as `x01_170` / `x01_301` / `x01_501_so` and 37 Bob's 27 as
# `bobs_27_reach`). The throws carry the game's name; this table is the fallback for a row without.
# None of these keys is ever a live game's name, which is what makes `relabel_restored` safe.
_KEY_TO_GAME = {"bobs_27_reach": "bobs_27", "checkout_routes_custom": "checkout_routes",
                "shanghai_hit": "shanghai"}
_X01_KEY = re.compile(r"^x01_(\d+)(_so)?$")
_TREBLE_KEY = re.compile(r"^treble20(?:_t(\d+))?(?:_(\d+)d)?$")
_TREBLE_UNTIL_KEY = re.compile(r"^treble20_until_t(\d+)$")
_GROUP_KEY = re.compile(r"^group_builder(?:_(\d+))?(?:_(\d+)r)?$")
# Board rows that are not games: `x01_finish` is an X01 run's CHECKOUT on the Highest Finish board
# (`<run>-fin`, no darts of its own). Restoring it made an empty "finished" game per won leg.
NOT_GAMES = ("x01_finish",)


def canonical(key: str, config: dict | None) -> tuple[str, dict]:
    """(game name, config) for a leaderboard key. X01's start and out rule — and per-target
    Treble 20 / Group Builder settings — are in the key; the config keeps its own values and
    gains them only where it lacks them."""
    cfg = dict(config or {})
    k = key or ""
    m = _X01_KEY.match(k)
    if m and k not in NOT_GAMES:
        cfg.setdefault("start", int(m.group(1)))
        cfg.setdefault("double_out", not m.group(2))
        return "x01", cfg
    m = _TREBLE_UNTIL_KEY.match(k)
    if m:
        cfg.setdefault("target", int(m.group(1)))
        return "treble20_until", cfg
    if k != "treble20":
        m = _TREBLE_KEY.match(k)
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                cfg.setdefault("target", int(m.group(1)))
            if m.group(2):
                cfg.setdefault("darts", int(m.group(2)))
            return "treble20", cfg
    if k != "group_builder":
        m = _GROUP_KEY.match(k)
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                cfg.setdefault("target", int(m.group(1)))
            if m.group(2):
                cfg.setdefault("rounds", int(m.group(2)))
            return "group_builder", cfg
    return _KEY_TO_GAME.get(k, k), cfg


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and not isinstance(v, bool) else None


def game_metric(key: str, metric, metric_kind, details) -> tuple:
    """(metric, metric_kind) as the GAME writes them to stats.db, from a leaderboard row. Two keys
    rank on something else: `bobs_27_reach` sorts on reach x 10000 + points (49997 = busted on D5 at
    -3; games/bobs_27.board_metric), and `shanghai_hit` on the darts an instant win took, lower
    better. The game's own metric is its points; read from the details, else decoded, else None
    (unknown) — never a leaderboard number in a points column."""
    det = details if isinstance(details, dict) else {}
    if key == "bobs_27_reach":
        pts = _num(det.get("score"))
        if pts is None and _num(metric) is not None:
            m = float(metric)                     # games/bobs_27.split_board_metric
            pts = float(round(m - int((m + 5000) // 10000) * 10000))
        return pts, "higher_better"
    if key == "shanghai_hit":
        return _num(det.get("score")), "higher_better"
    return metric, metric_kind


def relabel_restored(conn) -> int:
    """One pass over an already-restored board (StatsStore runs it on every open; idempotent):
    games filed under a leaderboard key get the game's name, and the Highest Finish rows that
    are not games leave every stat as status 'legacy'. Nothing is deleted. Returns rows changed."""
    changed = 0
    rows = conn.execute("SELECT run_id, mode, config, metric, metric_kind, summary FROM games"
                        " WHERE mode LIKE ? ESCAPE '!'"
                        " OR mode LIKE ? ESCAPE '!'"
                        " OR mode LIKE ? ESCAPE '!'"
                        " OR mode IN (%s)" % ",".join("?" * len(_KEY_TO_GAME)),
                        ("x01!_%", "treble20!_%", "group!_builder!_%") + tuple(_KEY_TO_GAME)).fetchall()
    for run_id, mode, config, metric, kind, summary in rows:
        if mode in NOT_GAMES:
            continue
        try:
            cfg = json.loads(config or "{}")
            det = json.loads(summary or "{}")
        except ValueError:
            cfg, det = {}, {}
        game, cfg = canonical(mode, cfg if isinstance(cfg, dict) else {})
        if game != mode:
            # The metric changes with the name, in the same statement: once renamed, nothing tells
            # an encoded leaderboard metric from the game's own.
            metric, kind = game_metric(mode, metric, kind, det)
            conn.execute("UPDATE games SET mode=?, config=?, metric=?, metric_kind=? WHERE run_id=?",
                         (game, json.dumps(cfg), metric, kind, run_id))
            changed += 1
    cur = conn.execute("UPDATE games SET status='legacy' WHERE mode IN (%s) AND status='finished'"
                       % ",".join("?" * len(NOT_GAMES)), NOT_GAMES)
    return changed + (cur.rowcount or 0)


def _epoch(iso_ts: str) -> float:
    return datetime.fromisoformat(iso_ts).timestamp()


def restore_into(store, record: dict) -> dict:
    have = {g["run_id"] for g in store.games()}
    pre_existing = set(have)                    # rows that predate this call are never touched
    games_added = throws_added = 0

    # The game's own name, per run, from its darts (one name per run on central, always).
    game_of = {t["run_id"]: t["game_mode"] for t in record.get("throws", [])
               if t.get("run_id") and t.get("game_mode")}
    for g in record.get("games", []):
        if not g["run_id"] or g["run_id"] in have or g["game_mode"] in NOT_GAMES:
            continue
        mode, cfg = canonical(g["game_mode"], g.get("game_config") or {})
        mode = game_of.get(g["run_id"]) or mode
        # note: new_game marks any ACTIVE local game 'abandoned' — restoring mid-game abandons it
        # (accepted; restore is a fresh-rig flow)
        store.new_game(g["run_id"], mode, cfg, record["player_id"], None, _epoch(g["created_ts"]))
        metric, kind = game_metric(g["game_mode"], g["metric"], g.get("metric_kind"), g.get("details"))
        store.finish_game(g["run_id"], _epoch(g["created_ts"]), metric,
                          kind or "higher_better", g.get("details") or {})
        have.add(g["run_id"])
        games_added += 1

    for t in record.get("throws", []):
        run_id = t.get("run_id") or "legacy-%s-%s" % (t["session_id"], t["game_mode"])
        if run_id in pre_existing:
            continue                            # restored (or played) before -> never duplicate
        if run_id not in have:                  # legacy bucket, or run_id with no Highscore row
            store.new_game(run_id, t["game_mode"], {}, record["player_id"], t.get("rig_id"),
                           _epoch(t["created_ts"]))
            with store._lock, store._conn:      # reconstructed, not played out on this rig
                store._conn.execute("UPDATE games SET status='legacy', ended_ts=? WHERE run_id=?",
                                    (_epoch(t["created_ts"]), run_id))
            have.add(run_id)
            games_added += 1
        c = t.get("confirmed_mm") or {}
        ctx = dict(t.get("context") or {}) if isinstance(t.get("context"), dict) else {}
        origin = t.get("dart_origin") or ctx.get("dart_origin")
        if origin and "dart_origin" not in ctx:
            ctx["dart_origin"] = origin
        # Manual origins map to late_add=True; unstamped rows (origin=None) stay
        # backfilled without an origin and stay excluded from mm readings (target_miss.measured).
        late_add = origin in PLAYER_ORIGINS
        bounce = origin in ("auto_bounce", "bounce_by_player")
        store.add_throw(run_id=run_id, round_idx=t.get("round") or 0,
                        dart_in_visit=t.get("dart_index") or 1,
                        captured_ts=t.get("captured_ts") or _epoch(t["created_ts"]),
                        score=t["score"], sector=t.get("sector"), ring=t["ring"],
                        x_mm=c.get("x"), y_mm=c.get("y"), proposed_mm=t.get("proposed_mm"),
                        source=t.get("source") or "restore", corrected=bool(t.get("corrected")),
                        late_add=late_add, context=ctx, backfilled=True, bounce=bounce)
        throws_added += 1
    return {"games": games_added, "throws": throws_added}
