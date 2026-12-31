"""File-backed per-rig highscores — the leaderboard that works WITHOUT a central server."""
import json
import os
import time
from pathlib import Path


class LocalLeaderboard:
    """File-backed per-rig highscores so the leaderboard works WITHOUT a central server
    (best entry per player, sorted by the game's metric_kind).

    Tags (0.5.0) ride on every row so variant boards (e.g. cricket `variant:score`) stay
    separate under one game_mode without poisoning each other."""
    def __init__(self, out_dir: str):
        self.path = Path(out_dir) / "highscores.json"
        self._data = self._load()

    def _load(self) -> dict:
        """Never throw highscores away: an unreadable file used to load as {} and the next add()
        overwrote it. It is moved aside (highscores.json.corrupt-<ts>) and said, so it can still
        be recovered by hand."""
        try:
            data = json.loads(self.path.read_text())
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            self._quarantine(e)
            return {}
        if not isinstance(data, dict):
            self._quarantine("top level is %s, not an object" % type(data).__name__)
            return {}
        return data

    def reload(self) -> None:
        """Re-read highscores.json after a backup import replaced it (same rule as
        Roster.reload: only after a successful swap)."""
        self._data = self._load()

    def _quarantine(self, why) -> None:
        aside = self.path.with_name("%s.corrupt-%d" % (self.path.name, int(time.time())))
        try:
            os.replace(self.path, aside)
            print("[leaderboard] %s unreadable (%s) — kept as %s, starting a fresh board"
                  % (self.path, why, aside.name), flush=True)
        except OSError as e:
            print("[leaderboard] %s unreadable (%s) and could not be moved aside (%s)"
                  % (self.path, why, e), flush=True)

    def add(self, payload: dict, ts: str):
        mode = payload.get("game_mode")
        if mode is None or payload.get("metric") is None:
            return
        entry = {
            "player": payload.get("player", "anon"), "metric": payload["metric"],
            "metric_kind": payload.get("metric_kind", "higher_better"), "ts": ts,
            "run_id": payload.get("run_id", ""),
            "tags": list(payload.get("tags") or []),
        }
        from trainer.boards import x01_averages
        avgs = x01_averages(mode, payload.get("details"))
        if avgs:
            entry["details"] = avgs
        rows = self._data.setdefault(mode, [])
        run = entry["run_id"]
        if run:
            # Same RUN again = the last dart was corrected after game-over (which rewinds and
            # re-finishes the game). Replace it — don't stack a duplicate.
            for i, e in enumerate(rows):
                if e.get("run_id") == run:
                    rows[i] = entry
                    break
            else:
                rows.append(entry)
        else:
            rows.append(entry)
        self._save()

    def withdraw(self, runs) -> None:
        """Take the scores of these runs off the lists: the dart that finished them was taken back."""
        gone = set(runs)
        kept = {mode: [e for e in rows if e.get("run_id") not in gone] for mode, rows in self._data.items()}
        if any(len(kept[mode]) != len(rows) for mode, rows in self._data.items()):
            self._data = {mode: rows for mode, rows in kept.items() if rows}
            self._save()

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # atomic: a power cut mid-write must leave the old file, not a truncated one
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(self._data, indent=2))
            os.replace(tmp, self.path)
        except (OSError, TypeError, ValueError) as e:
            # the game must go on — but a read-only/full SD would otherwise drop every local
            # highscore from the next restart on without a word; say it once per process
            if not getattr(self, "_save_warned", False):
                self._save_warned = True
                print("[leaderboard] could not save %s (%s) — highscores live in memory only "
                      "until the next restart; further failures are not repeated"
                      % (self.path, e), flush=True)

    def recent(self, mode: str, since_s: float, tag: str | None = None) -> list:
        """Runs recorded on THIS board in the last `since_s` seconds (full rows: metric_kind included)."""
        import time as _t
        cut = _t.time() - float(since_s)
        out = []
        for e in self._data.get(mode, []):
            try:
                ts = float(e.get("ts"))
            except (TypeError, ValueError):
                continue
            if ts >= cut and (not tag or tag in (e.get("tags") or [])) \
                    and (e.get("player") or "").lower() != "player":
                out.append(dict(e))
        return out

    def top(self, mode: str, limit: int, tag: str | None = None, who=None):
        """The best RUNS, not the best players — one player can hold several places. Collapsing to a
        single row per player hid your own history: beat your 2nd-best and nothing on the board moved,
        so there was no way to see you were improving. Each row carries when it was set.

        `tag` (optional): only rows that carry this tag (e.g. variant:cutthroat). Untagged legacy
        rows match only when tag is None."""
        lst = self._data.get(mode, [])
        lst = [e for e in lst if (e.get("player") or "").lower() != "player"]   # reserved name never ranks
        if tag:
            lst = [e for e in lst if tag in (e.get("tags") or [])]
        if not lst:
            return []
        higher = lst[0].get("metric_kind", "higher_better") == "higher_better"
        ranked = sorted(lst, key=lambda e: e["metric"], reverse=higher)
        from trainer.boards import x01_averages
        out = []
        for e in ranked[:limit]:
            # `who` (the board's one name resolver): the name this run is filed under now — a
            # freed name's old run under its previous ID; the file keeps the name as written
            row = {"player": who(e) if who is not None else e["player"], "metric": e["metric"], "ts": e.get("ts"),
                   "tags": e.get("tags") or []}
            avgs = x01_averages(mode, e.get("details"))
            if avgs:
                row["details"] = avgs
            out.append(row)
        return out
