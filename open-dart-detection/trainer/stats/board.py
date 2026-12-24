"""Board-wide statistics from local stats.db (offline-first).

Distinct from central `/insights` / `/profile` (per-player, cross-rig). This is "what happened
on THIS board": volume by mode, model acceptance rankings, and who has played here.
"""
from __future__ import annotations

from collections import defaultdict
from typing import TypedDict

from trainer.stats.recap import acceptance_summary, norm_player


class ModeRow(TypedDict):
    mode: str
    games: int
    finished: int
    abandoned: int
    throws: int


class PlayerRow(TypedDict):
    player: str
    display: str
    games: int
    finished: int
    throws: int
    last_ts: float | None


def _entered(name: str) -> str:
    n = (name or "").strip()
    return n or "Player"


def build_board_stats(store) -> dict:
    """Aggregate every live throw on this rig for the board-stats pane.

    Voided throws are excluded. Model rankings only count rows that carried a model proposal
    (proposed_x/y) — manual-only darts are volume, not acceptance.
    """
    games = store.games()
    if not games:
        return {
            "totals": {
                "games": 0, "finished": 0, "throws": 0, "players": 0,
                "first_ts": None, "last_ts": None,
            },
            "by_mode": [],
            "by_model": [],
            "players": [],
        }

    mode_games: dict[str, dict] = defaultdict(lambda: {"games": 0, "finished": 0})
    player_games: dict[str, dict] = defaultdict(
        lambda: {"games": 0, "throws": 0, "last_ts": None, "display": "Player"})
    mode_throws: dict[str, int] = defaultdict(int)
    model_rows: dict[tuple, list] = defaultdict(list)
    # Finished games a player has darts in or owns (a shared match run is owned by one seat). Stats
    # opens on the active player only when they have one.
    finished_runs: dict[str, set] = defaultdict(set)
    n_throws = 0
    n_corrected = 0
    n_bounce = 0
    model_all: list[dict] = []        # every dart with a model proposal: the totals judge the model
    first_ts = None
    last_ts = None

    for g in games:
        mode = g.get("mode") or "unknown"
        mode_games[mode]["games"] += 1
        if g.get("status") == "finished":
            mode_games[mode]["finished"] += 1

        pkey = norm_player(g.get("player"))
        pg = player_games[pkey]
        pg["games"] += 1
        done = g.get("status") == "finished"
        if done:
            finished_runs[pkey].add(g["run_id"])
        if not pg.get("display") or pg["display"] == "Player":
            pg["display"] = _entered(g.get("player") or pkey)

        for t in store.throws(g["run_id"]):
            if t.get("voided"):
                continue
            n_throws += 1
            if t.get("corrected"):
                n_corrected += 1
            if t.get("bounce"):
                n_bounce += 1
            mode_throws[mode] += 1
            thr = (t.get("context") or {}).get("thrower")
            # Shared multipass rows stamp thrower; credit that player, not only games.player.
            owner_key = norm_player(thr) if thr else pkey
            if done:
                finished_runs[owner_key].add(g["run_id"])
            owner = player_games[owner_key]
            owner["throws"] += 1
            if thr and (not owner.get("display") or owner["display"] == "Player"):
                owner["display"] = _entered(thr)
            cts = t.get("captured_ts")
            if cts is not None:
                if first_ts is None or cts < first_ts:
                    first_ts = cts
                if last_ts is None or cts > last_ts:
                    last_ts = cts
                if owner["last_ts"] is None or cts > owner["last_ts"]:
                    owner["last_ts"] = cts
            if t.get("proposed_x_mm") is not None or t.get("proposed_y_mm") is not None:
                model_all.append(t)
                # A dart scored while the second look (the wire refiner) was serving is a different
                # pipeline: it gets its own row, so a version's numbers never mix the two.
                _ref = (((t.get("context") or {}).get("arb") or {}).get("refiner") or {})
                model_rows[(t.get("model_version") or None, _ref.get("mode") == "serve")].append(t)

    by_mode: list[ModeRow] = []
    for mode, gstat in mode_games.items():
        started = gstat["games"]
        finished = gstat["finished"]
        by_mode.append({
            "mode": mode,
            "games": started,
            "finished": finished,
            "abandoned": max(0, started - finished),
            "throws": mode_throws.get(mode, 0),
        })
    by_mode.sort(key=lambda r: (-r["throws"], -r["finished"], r["mode"]))

    by_model = []
    for (ver, second_look), rows in model_rows.items():
        by_model.append({"model_version": ver, "second_look": second_look, **acceptance_summary(rows)})
    # Rank: more data first among non-early; then acceptance; then volume.
    by_model.sort(key=lambda r: (
        1 if r["early"] else 0,
        -(r["acceptance"] if r["acceptance"] is not None else -1),
        -r["throws"],
        r["model_version"] or "",
        r["second_look"],
    ))

    # Drop the reserved anonymous "player" from the selector unless it is the only name.
    players_out: list[PlayerRow] = []
    for key, p in player_games.items():
        if key == "player" and len(player_games) > 1:
            continue
        if p["games"] == 0 and p["throws"] == 0:
            continue
        players_out.append({
            "player": key,
            "display": p["display"],
            "games": p["games"],
            "finished": len(finished_runs.get(key, ())),
            "throws": p["throws"],
            "last_ts": p["last_ts"],
        })
    players_out.sort(key=lambda r: (-r["throws"], -r["games"], r["player"]))

    finished = sum(1 for g in games if g.get("status") == "finished")
    abandoned = max(0, len(games) - finished)
    # the totals judge the model with the one definition (a bounce the player made is not its)
    model_sum = acceptance_summary(model_all)
    return {
        "totals": {
            "games": len(games),
            "finished": finished,
            "abandoned": abandoned,
            "throws": n_throws,
            "corrected": n_corrected,
            "bounced": n_bounce,
            "model_throws": model_sum["throws"],
            "acceptance": model_sum["acceptance"],
            "players": len(players_out),
            "first_ts": first_ts,
            "last_ts": last_ts,
        },
        "by_mode": by_mode,
        "by_model": by_model,
        "players": players_out,
    }
