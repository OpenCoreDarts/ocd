"""Leaderboard, insights, profile and Elo routes - mounted by trainer.server.create_app."""
from typing import Optional

from fastapi import HTTPException, Query

from trainer import send_consent



# The "180s" board: a count per player, computed from stats.db — never a posted row.
BIG_SCORES_MODE = "x01_180"


def mount(app, ctx, pipe):
    st = ctx.st
    submitter, local_lb, groups, rig_id = ctx.submitter, ctx.local_lb, ctx.groups, ctx.rig_id
    stats = ctx.stats

    def _lb(mode, limit, tag, scope, **extra):
        """Central's board for `scope` (only "global" gets the anti-cheat gates). A submitter that predates the
        scope argument (a plugin, a test double) is asked without it — never a TypeError on the leaderboard.
        `extra` is the 180s count's `since`, sent only when set."""
        try:
            return submitter.get_leaderboard(mode, limit, tag=tag, scope=scope, **extra)
        except TypeError:
            return submitter.get_leaderboard(mode, limit, tag=tag)

    PENDING_WINDOW_S = 900.0       # a run this fresh may not have reached central yet

    def _both(scope_tag, vtag):
        """The tags for central: the scope's, then the variant. Central ANDs a repeated `tag`; an old central keeps
        only the LAST value, the variant — which is what it was always asked. One tag alone stays a plain string."""
        return [scope_tag, vtag] if vtag else scope_tag

    def _merge_pending(entries, mode, vtag, limit, is_global=False, group_tag=None):
        """The game-over board loaded ~2 min before the run reached central, so the player's fresh
        score was missing exactly when they looked. Add this board's own runs from the last PENDING_WINDOW_S that
        central does not list yet (same player and metric within 10 min = already there), ranked, marked pending."""
        from datetime import datetime, timezone
        from trainer.boards import x01_averages
        try:
            local = local_lb.recent(mode, PENDING_WINDOW_S, tag=vtag)
        except Exception:
            return entries
        if is_global:        # an opted-out player's run is not on Global, so it is not "pending" there
            from trainer.boards import NO_GLOBAL_TAG
            local = [r for r in local if NO_GLOBAL_TAG not in (r.get("tags") or [])]
        if group_tag:        # a run played before this board joined the group never reached that group's board
            local = [r for r in local if group_tag in (r.get("tags") or [])]
        if not local:
            return entries

        def _epoch(ts):
            try:
                return float(ts)
            except (TypeError, ValueError):
                pass
            try:
                return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
            except Exception:
                return None

        out = list(entries)

        def _same_player(e, r):
            # by key when both sides have one: central lists an ID holder under their CURRENT name
            ek, rk = e.get("player_key"), ctx.central_key(r.get("player"))
            if ek and rk:
                return ek == rk
            return (e.get("player") or "").lower() == (r.get("player") or "").lower()
        for r in local:
            t = _epoch(r.get("ts"))
            have = any(_same_player(e, r)
                       and float(e.get("metric") or 0) == float(r.get("metric") or 0)
                       and (t is None or _epoch(e.get("ts")) is None or abs(_epoch(e.get("ts")) - t) <= 600)
                       for e in entries)
            if have:
                continue
            row = {"player": r.get("player"), "metric": r.get("metric"),
                   "ts": (datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
                          if t is not None else r.get("ts")),
                   "rig_id": rig_id, "tags": r.get("tags") or [], "pending": True}
            avgs = x01_averages(mode, r.get("details"))
            if avgs:
                row["details"] = avgs
            out.append(row)
        if len(out) == len(entries):
            return entries
        higher = (local[0].get("metric_kind") or "higher_better") == "higher_better"
        out.sort(key=lambda e: float(e.get("metric") or 0), reverse=higher)      # stable: ties keep central order
        return out[:max(int(limit), len(entries))]

    @app.get("/leaderboard/groups")
    def leaderboard_groups(player: str = "", players: str = ""):
        """The Group tab's picker: the selected player's groups, the board's own,
        and the game's other players' (not on a club board). One group = the tab looks as before."""
        from trainer.boards import group_choices
        names = [p.strip() for p in players.split(",") if p.strip()][:8]
        return group_choices(ctx, player.strip(), names)

    @app.get("/leaderboard")
    def leaderboard(mode: str, limit: int = 20, scope: str = "board",
                    group: str = "", tag: str = "", since: float = 0.0):
        """scope=board is offline-complete (local file board); group/global need central.

        Optional `tag` (e.g. variant:score for cricket) filters further. Local board ANDs it
        with stored row tags; central gets both the scope's tag and the variant (_both), so a
        Group or Local Cricket board is never every board's runs."""
        vtag = tag or None
        if mode == BIG_SCORES_MODE:
            return _big_scores(scope, since, limit, group)
        if scope == "board":
            entries = local_lb.top(mode, limit, tag=vtag, who=_entry_name())
            if not entries:
                # nothing local yet (a fresh card, a restore): this board's runs from central, of this variant
                entries = _lb(mode, limit, _both("board:%s" % rig_id, vtag), "board") or []
            return {"mode": mode, "entries": entries, "scope": scope, "tag": vtag, "keys": _keys()}
        if scope == "group":
            rows = groups.list()
            h = group or (rows[0]["hash"] if rows else "")
            if not h:
                raise HTTPException(status_code=400, detail="no group joined on this board")
            entries = _lb(mode, limit, _both("group:%s" % h, vtag), "group")
            if entries is not None:
                # A detached board has no server to be uploading to: skip the pending
                # merge, and an empty list falls through so the answer says offline.
                if submitter.configured:
                    entries = _merge_pending(entries, mode, vtag, limit, group_tag="group:%s" % h)
                if entries or submitter.configured:
                    # the UI shows the joined group id inline on the Group tab
                    return {"mode": mode, "entries": entries, "scope": scope, "tag": vtag, "group": h,
                            "keys": _keys()}
        else:  # global
            entries = _lb(mode, limit, vtag, "global")
            if entries is not None and submitter.configured:
                entries = _merge_pending(entries, mode, vtag, limit, is_global=True)
        if entries is None or entries == []:
            has_central = submitter.configured
            return {"mode": mode, "entries": entries or [], "scope": scope,
                    "tag": vtag, "offline": not has_central, "keys": _keys()}
        return {"mode": mode, "entries": entries, "scope": scope, "tag": vtag, "keys": _keys()}

    def _big_scores(scope, since, limit, group=None):
        """180s and 140+ per player. On this board: counted from its own darts
        (trainer.stats.big_scores). Group and Global: central counts them from the darts every
        board sent it, by the same rule (180s Group and Global)."""
        if scope == "board":
            entries = []
            if stats is not None:
                from trainer.stats.big_scores import big_scores
                rows = _stats_read(lambda: big_scores(_view(stats), since_ts=since, limit=limit)) or []
                entries = [{"player": r["player"], "metric": r["n180"],
                            "metric_kind": "higher_better", "ts": r["last_ts"],
                            "details": {"n140": r["n140"]}} for r in rows]
            return {"mode": BIG_SCORES_MODE, "entries": entries, "scope": scope, "keys": _keys()}
        from trainer.routes.big_photos import scope_tag
        tag = scope_tag(scope, group, groups, rig_id) if scope == "group" else None
        extra = {"since": float(since)} if since else {}
        entries = _lb(BIG_SCORES_MODE, limit, tag, scope, **extra) or []
        out = {"mode": BIG_SCORES_MODE, "entries": entries, "scope": scope, "keys": _keys()}
        if not entries:
            out["offline"] = not submitter.configured
        return out

    def _stats_read(fn):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001 — a leaderboard read never breaks the board
            ctx.elog("error", where="big_scores", err=str(e)[:200])
            return None

    def _view(store):
        """stats.db as the board's readers see it: the one resolver (a renamed player's old name under
        the current one; after Free this name, the old ID's games under "<name> (previous ID)")."""
        from trainer.stats.recap import aliased
        return aliased(store, ctx.name_aliases(), ctx.previous_ids())

    def _entry_name():
        """The local leaderboard's resolver: an entry's run (its games row's play-time npubs and start)
        decides who it is filed under; None when no name was ever renamed or freed."""
        aliases, previous = ctx.name_aliases(), ctx.previous_ids()
        if not (aliases or previous):
            return None
        from trainer.stats.recap import file_under
        runs: dict = {}
        if previous and stats is not None:
            try:
                runs = {g["run_id"]: g for g in stats.games(include_untracked=True)}
            except Exception:  # noqa: BLE001 — the list still shows, by time alone
                runs = {}

        def who(e):
            name = e.get("player")
            g = runs.get(e.get("run_id") or "")
            cfg = (g or {}).get("config") or {}
            npubs = cfg.get("player_npubs") if isinstance(cfg, dict) else None
            npub = npubs.get(str(name or "").strip().lower()) if isinstance(npubs, dict) else None
            ts = (g or {}).get("started_ts")
            if ts is None:
                try:
                    ts = float(e.get("ts"))
                except (TypeError, ValueError):
                    ts = None
            return file_under(name, npub, ts, aliases, previous)
        return who

    def _current(name: str, aliases: dict) -> str:
        """An old name (a rename) reads as its player's current name; any other name as it is."""
        return aliases.get(name.strip().lower(), name) if aliases else name

    def _shown_player(name: str | None, display: str | None = None,
                      stored: str | None = None) -> str:
        """Exact entered / roster display form. Lookup keys stay lowercase.
        A hub opponent who is not on this roster keeps the name the hub sent."""
        raw = (name or display or stored or "").strip()
        if not raw:
            return "Player"
        roster = getattr(ctx, "roster", None)
        if roster is not None and roster.on_roster(raw):
            return roster.display(raw)
        kept = (stored or "").strip()
        if kept:
            return kept
        shown = (display if display is not None else raw).strip() or raw
        return shown

    def _entered_in_run(run_id: str) -> dict[str, str]:
        """Entered player strings stored on this run (and its sibling seats). Recap's
        `name` is the lowercase key; the stored form is what Match Recap should show
        when this board has no roster row for that player."""
        import re
        from trainer.identity import normalize_player
        found: dict[str, str] = {}

        def keep(value) -> None:
            shown = str(value or "").strip()
            if not shown:
                return
            key = normalize_player(shown)
            prev = found.get(key)
            if prev is None or (prev == key and shown != key):
                found[key] = shown

        if stats is None or not run_id:
            return found
        try:
            rows = stats.games(include_untracked=True)
        except Exception:
            return found
        base = re.sub(r"-p[0-9]+\Z", "", run_id)
        want = {run_id, base}
        known = {g.get("run_id") for g in rows}
        i = 0
        while ("%s-p%d" % (base, i)) in known:
            want.add("%s-p%d" % (base, i))
            i += 1
        for g in rows:
            if g.get("run_id") not in want:
                continue
            keep(g.get("player"))
            cfg = g.get("config") if isinstance(g.get("config"), dict) else {}
            for n in cfg.get("players") or []:
                keep(n)
            summary = g.get("summary") if isinstance(g.get("summary"), dict) else {}
            for n in summary.get("players") or []:
                keep(n)
            streams = summary.get("journal_streams")
            if isinstance(streams, dict):
                for n in streams:
                    keep(n)
            try:
                throws = stats.throws(g["run_id"])
            except Exception:
                throws = []
            for t in throws:
                keep((t.get("context") or {}).get("thrower"))
        return found

    def _paint_roster_names(body: dict) -> dict:
        """Rewrite recap display fields so Match Recap keeps the entered casing."""
        if not isinstance(body, dict):
            return body
        entered = _entered_in_run(str(body.get("run_id") or ""))
        for p in body.get("players") or []:
            if isinstance(p, dict):
                key = p.get("name")
                p["display"] = _shown_player(key, p.get("display"), entered.get(key or ""))
        for key, blk in (body.get("by_player") or {}).items():
            if isinstance(blk, dict):
                blk["display"] = _shown_player(blk.get("player") or key, blk.get("display"),
                                               entered.get(key))
        match = body.get("match")
        if isinstance(match, dict):
            for p in match.get("players") or []:
                if isinstance(p, dict):
                    key = p.get("name")
                    p["display"] = _shown_player(key, p.get("display"), entered.get(key or ""))
        return body

    def _keys():
        """{name: player_key} for this board's players who hold an ID here: the UI recognises
        "you" in a list by key (two players may share a name), never by name alone."""
        names = {(st.player or "").strip().lower()}
        try:
            names |= {(r.get("name") or "").strip().lower() for r in ctx.roster.recent(50)}
        except Exception:
            pass
        # every name bound to an ID here, an old name (a rename) included: the one resolver
        b = getattr(ctx, "bindings", None)
        if b is not None:
            names |= set(b.npubs())
        out = {}
        for n in sorted(x for x in names if x):
            k = ctx.central_key(n)
            if k:
                out[n] = k
        return out

    @app.get("/insights")
    def insights(mode: Optional[str] = None, player: Optional[str] = None):
        """A player's CV-exclusive stats (heatmap, grouping mm, zone %) for a mode, from central."""
        # CV-exclusive stats (heatmap + grouping mm + zone%); player from the UI name field,
        # falling back to the active player. From central.
        name = (player or st.player or "").strip()
        if not send_consent.may_send(ctx, name):
            return {}
        return submitter.get_insights(name, mode) or {}

    @app.get("/profile")
    def profile(player: Optional[str] = None):
        """A player's gamification profile (XP/level, daily streak, badges), from central."""
        # gamification: XP/level, daily streak, badges (from central).
        # A detached board has no server to ask; an attached one keeps today's body.
        if not submitter.configured:
            return {"offline": True}
        name = (player or st.player or "").strip()
        if not send_consent.may_send(ctx, name):
            return {"offline": True}      # the server knows nothing of a player whose games stay here
        return submitter.get_profile(name) or {}

    @app.get("/elo")
    def elo(limit: int = 20):
        """Head-to-head Elo rankings (from match501 results), from central."""
        out = {"entries": submitter.get_elo(limit) or [], "keys": _keys()}
        if not submitter.configured:
            out["offline"] = True
        return out

    @app.get("/stats/board")
    def stats_board():
        """Board-wide aggregates from local stats.db (modes, models, players). Offline-first.

        Distinct from `/insights` + `/profile` (per-player, often central). The stats pane
        opens on this view; the player selector switches into personal stats.
        """
        if stats is None:
            raise HTTPException(status_code=503, detail="stats unavailable")
        from trainer.stats.board import build_board_stats
        body = build_board_stats(_view(stats))          # the one resolver: renamed and freed names
        for row in body.get("players") or []:
            if isinstance(row, dict):
                row["display"] = _shown_player(row.get("player"), row.get("display"))
        return body

    @app.get("/stats/rigs")
    def stats_rigs(from_: Optional[str] = Query(None, alias="from"), to: Optional[str] = None):
        """This board's field record and detection meter, from local stats.db — the board's own
        twin of central's `/v1/stats/rigs`: same `from` / `to` (epoch seconds or ISO-8601, both
        inclusive), same per-rig keys, `"source": "local"`. Offline-complete: the answer is the
        same with or without a central (trainer.stats.detection_local; the detection rule is the
        file central carries a copy of). `since` is not a parameter here or there.
        """
        if stats is None:
            raise HTTPException(status_code=503, detail="stats unavailable")
        from trainer.stats.detection_local import build_rig_stats, parse_ts
        try:
            from_ts, to_ts = parse_ts(from_), parse_ts(to)
        except ValueError:
            raise HTTPException(status_code=400, detail="from / to: epoch seconds or ISO-8601")
        return build_rig_stats(stats, from_ts, to_ts, own_rig=ctx.rig_id)

    @app.get("/stats/player")
    def stats_player(player: Optional[str] = None, mode: str = "", window: int = 10,
                     since: Optional[float] = None, prev_since: Optional[float] = None):
        """One player's windowed stats for one mode, from local stats.db.

        Offline-complete — unlike /insights and /profile, which need central.
        Unknown player returns an empty-but-valid payload (200), so the pane can
        say "no games yet" rather than render an error.
        """
        if stats is None:
            raise HTTPException(status_code=503, detail="stats unavailable")
        from trainer.stats.player import build_player_stats
        # one resolver: a renamed player's old name's games count as theirs, a freed name's old games
        # are its previous ID's (trainer.bindings)
        aliases = ctx.name_aliases()
        who = _current((player or st.player or "").strip(), aliases)
        body = build_player_stats(_view(stats), who,
                                  mode or None, window, since=since, prev_since=prev_since)
        body["display"] = _shown_player(who, body.get("display"))
        return body

    @app.get("/home/recent")
    def home_recent(player: Optional[str] = None):
        """The home screen's recent games and 501 average for one player, from local
        stats.db (offline). An unknown player is an empty list, not an error."""
        if stats is None:
            raise HTTPException(status_code=503, detail="stats unavailable")
        from trainer.stats.recent import recent_games, x01_average
        aliases = ctx.name_aliases()            # one resolver: an old name's games are the player's
        who = _current((player or st.player or "").strip(), aliases)
        store = _view(stats)
        games = store.games()
        avg, n = x01_average(games, who)
        # The practice tile rides the same request: Home stays one call.
        from trainer.stats.practice import practice_block
        recent = recent_games(games, who)
        for entry in recent:
            with_names = entry.get("with")
            if isinstance(with_names, list):
                entry["with"] = [_shown_player(n) for n in with_names]
        return {"player": who, "x01_avg": avg, "x01_n": n, "recent": recent,
                "practice": practice_block(store, who)}

    @app.get("/stats/run/{run_id:path}")
    def stats_run(run_id: str, part: str | None = None, player: str | None = None,
                  diagnosis: str | None = None):
        """Post-game recap for one run (local stats.db). One payload with by_player for tabs.

        Offline-first — never requires central. 404 when the run is unknown / empty.
        Serves Stats OFF runs too (`tracked: false`, optional `stats_off: bool[]` from config).
        `part=stats` / `part=coords&player=` split it for ocdarts.com's board page, whose
        line to this board carries 15 KiB per reply (recap.recap_part).
        `diagnosis=later`: the result without its diagnosis line, which reads
        200 games — each block says `diagnosis_pending`, and GET /stats/diagnosis/<run> brings
        it. A page that does not ask (an older one) gets the line inline, as before.
        """
        if stats is None:
            raise HTTPException(status_code=503, detail="stats unavailable")
        from trainer.stats.recap import build_recap, recap_part
        # One player's dots (`part=coords`, the hosted page, any version) carry no line: they
        # never pay for it either.
        inline = diagnosis != "later" and part != "coords"
        body = build_recap(stats, run_id, diagnosis=inline, aliases=ctx.name_aliases(),
                           previous=ctx.previous_ids())
        if not body.get("by_player"):
            raise HTTPException(status_code=404, detail="run not found")
        _paint_roster_names(body)
        _name_the_unanswered(body)
        if inline:                       # the quick result has no line yet: nothing to remember
            _remember_diagnoses(run_id, {who: blk.get("diagnosis")
                                         for who, blk in body["by_player"].items()},
                                {who: blk.get("run_id") for who, blk in body["by_player"].items()})
        try:
            return recap_part(body, part, player)
        except KeyError:
            raise HTTPException(status_code=404, detail="no such player in this run")
        except ValueError:
            raise HTTPException(status_code=400, detail="part is stats or coords")

    def _name_the_unanswered(body: dict) -> None:
        """Which players who threw on this board never said whether their games may leave it, or
        whether their scores may be on Global: an online match starts without the questions, so its
        result asks. With them, where a yes sends the games (trainer.send_consent)."""
        here = [blk.get("display") or who for who, blk in body["by_player"].items() if not blk.get("remote")]
        open_ = {"unanswered": send_consent.unanswered(ctx, here),
                 "unanswered_global": send_consent.global_unanswered(ctx, here)}
        if any(open_.values()):
            body.update({k: v for k, v in open_.items() if v}, **send_consent.terms(ctx))

    def _remember_diagnoses(run_id: str, lines: dict, runs: dict) -> None:
        """Home's practice tile reuses the coach line built here: no second 200-game read."""
        from trainer.stats.practice import remember_diagnosis
        for who, line in lines.items():
            remember_diagnosis(stats, runs.get(who) or run_id, who, line)

    @app.get("/stats/diagnosis/{run_id:path}")
    def stats_diagnosis(run_id: str):
        """The diagnosis line of each player of a run, asked for after the
        result (`/stats/run/<run>?diagnosis=later`): the same line the result carried
        inline. Read-only, local stats.db; 404 when the run is unknown."""
        if stats is None:
            raise HTTPException(status_code=503, detail="stats unavailable")
        from trainer.stats.recap import build_diagnosis
        body = build_diagnosis(stats, run_id, aliases=ctx.name_aliases(), previous=ctx.previous_ids())
        if not body.get("by_player"):
            raise HTTPException(status_code=404, detail="run not found")
        _remember_diagnoses(run_id, body["by_player"], body.get("runs") or {})
        return {"run_id": body["run_id"], "by_player": body["by_player"]}
