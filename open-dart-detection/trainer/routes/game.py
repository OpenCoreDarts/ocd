"""Game lifecycle routes: /games, /game/new, /visit/new, /visit/resume - mounted by
trainer.server.create_app."""
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from trainer.games.match_rules import BLOCKER_MESSAGES, STARTER_MODES, resolve as resolve_match_rules
from trainer.games.registry import honours_start_seat, pickable_modes
from trainer.game_resume import find_resumable, resumable_public, family_run_ids, base_run_id
from trainer.online_match_port import live_match_port, notify_match_port
from trainer.schemas import GameNew, GameResume, GameAbandon, JoinReq, SitOutReq
from trainer.boards import X01_STARTS
from trainer.central_client import RAMDISK_MIN_FREE
from trainer import send_consent, stage_retention
from trainer.throw_store import StageWriteError
from trainer.pipeline.score import restore_record_ids as _restore_record_ids
from trainer.pipeline.score import withdraw_result
from trainer.pipeline.join import join_game, keep_table
from trainer.pipeline.skip import persist_skip_log as _persist_skip_log
from trainer.pipeline.game_shapes import decided_places
from trainer.pipeline.visit import announce_places, end_without_a_dart
from trainer.tournament.runner import free_play_stats


def mount(app, ctx, pipe):
    st = ctx.st
    capture_fn, monitor = ctx.capture_fn, ctx.monitor
    default_player, stats, identity = ctx.default_player, ctx.stats, ctx.identity
    _elog, _touch, _stats_safe = ctx.elog, ctx.touch, ctx.stats_safe
    _begin_visit = pipe.begin_visit
    _commit_held, _game_view = pipe.commit_held, pipe.game_view

    @app.get("/games")
    def games():
        """List the available game-mode identifiers (for the mode picker)."""
        import time as _time
        st.client_contact_ts = _time.time()   # a game-loop client is present
        # bulloff is starter-phase only — never a pickable mode. The filter lives in
        # registry.pickable_modes() so the relayed board.games RPC answers the same list.
        return {"modes": pickable_modes()}

    PRESSURE_MODES = ("checkout", "around_the_clock", "bobs_27")

    def _not_now(players: list, can_ask: bool) -> JSONResponse | None:
        """Why these players can not play a game that starts now, or None."""
        # An old name of a Player ID is a history label, never a player —
        # said before "the guest pass has ended": an old name's ended passes are not its row's
        old = [(p, ctx.old_name_of(p)) for p in players
               if p and ctx.old_name_of(p) and ctx.player_closed(p)]
        if old:
            return JSONResponse(status_code=409, content={
                "detail": "; ".join("%s: that name belongs to %s's history — pick another name" % po
                                    for po in old), "code": "needs_id"})
        # A guest whose pass has ended does not start a game: the running game
        # was allowed to finish, the next one needs a new pass.
        ended = [p for p in players if p and ctx.player_guest_locked(p)]
        if ended:
            return JSONResponse(status_code=409, content={
                "detail": "%s: the guest pass has ended — open a new one to play" % ", ".join(ended),
                "code": "guest_pass_ended"})
        # The one closed state: a name bound to a Player ID with no live proof
        # here — a removed key, an ended or set-aside household pass, an old name — plays again only
        # with that ID (a guest or household pass, or the 12 words).
        closed = [p for p in players if p and ctx.player_closed(p)]
        if closed:
            return JSONResponse(status_code=409, content={
                "detail": "%s: this name belongs to a Player ID — scan a guest pass with it to play"
                          % ", ".join(closed), "code": "needs_id"})
        # Nobody's games leave the board before they said yes. A screen that can ask gets the names.
        if can_ask:
            try:
                send_consent.ask_first(ctx, players)
            except send_consent.NeedsAnswer as ask:
                return JSONResponse(status_code=409, content=ask.body)
        return None

    @app.post("/game/new")
    def game_new(req: GameNew):
        """Start a new game in the requested mode/player/config (replaces any active game).

        HTTP validation (x01 start, ranked identity, cricket defaults) stays here so the
        tournament runner can call Pipeline.start_game without tripping ranked 400 gates.
        Core work lives in pipe.start_game (flush after validation — deliberate order change).
        """
        tr = getattr(ctx, "tournaments", None)
        if tr is not None and (tr.live() is not None or tr.starting()):
            raise HTTPException(status_code=409,
                                detail="a tournament match is in flight — finish or void it first")
        if live_match_port(ctx) is not None:
            raise HTTPException(status_code=409,
                                detail="an online match is in progress — leave or void it first")
        cfg = req.config or {}
        players = cfg.get("players") or [req.player]
        refused = _not_now(players, req.can_ask)
        if refused is not None:
            return refused
        # Every player gets a Player ID, but only once the start succeeds:
        # pipe.start_game makes a typed name's ID before the game's row records who played,
        # and ranked below counts such a name as signed in. A refused start leaves no key behind.
        from trainer import board_ids
        configured_stats_off = cfg.get("stats_off")
        if configured_stats_off is not None:
            if (not isinstance(configured_stats_off, list)
                    or len(configured_stats_off) != len(players)
                    or not all(type(value) is bool for value in configured_stats_off)):
                raise HTTPException(status_code=400,
                                    detail="stats_off list must match players and contain bools")
            stats_off = list(configured_stats_off)
        else:
            stats_off = [not ctx.roster.records_stats(player) for player in players]
        cfg = dict(cfg)
        cfg.pop("stats_off", None)
        cfg.pop("joined", None)             # everybody is in a new game from its start
        if any(stats_off):
            cfg["stats_off"] = stats_off
        # 2v2 Teams: exactly [[A1,A2],[B1,B2]], in Party 501 up to five pairs; never with ranked.
        # Canonicalize players (+ stats_off) to throw order A1→B1→A2→B2 so seat indices
        # match TeamGame / Cricket (team-grouped wire order would mis-align stats_off).
        if cfg.get("teams") is not None:
            from trainer.games.party501_pairs import MOST_PAIRS
            from trainer.games.teams import align_stats_off, throw_order, validate_teams
            if cfg.get("ranked"):
                raise HTTPException(status_code=400,
                                    detail="Ranked matches cannot use teams")
            try:
                cfg["teams"] = validate_teams(cfg.get("teams"), players,
                                              most=MOST_PAIRS if req.mode == "party501" else 2)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
            order = throw_order(cfg["teams"])
            remapped = align_stats_off(players, order, stats_off)
            cfg["players"] = order
            players = order
            stats_off = remapped if remapped is not None else [False] * len(order)
            cfg.pop("stats_off", None)
            if any(stats_off):
                cfg["stats_off"] = stats_off
        # Pressure: a solo switch on three drills. Bob's 27 plays to the
        # player's best finished run on this board (100 without one), fixed here in the config so
        # a resume plays to the same number.
        if cfg.get("pressure"):
            if req.mode not in PRESSURE_MODES:
                raise HTTPException(status_code=400,
                                    detail="Pressure is for Checkout 121, Around the Clock and Bob's 27")
            if len(players) != 1:
                raise HTTPException(status_code=400, detail="Pressure is a one-player drill")
            cfg = dict(cfg)
            cfg["pressure"] = True
            if req.mode == "bobs_27" and cfg.get("pressure_target") is None:
                from trainer.games.bobs_27 import DEFAULT_PRESSURE_TARGET
                from trainer.stats.practice import bobs_27_best
                try:
                    from trainer.stats.recap import aliased
                    # the one resolver: a freed name's old games are its previous ID's
                    best = bobs_27_best(aliased(stats, ctx.name_aliases(), ctx.previous_ids()),
                                        ctx.canonical_name(players[0] or default_player))
                except Exception:  # noqa: BLE001 — an unreadable stats.db never blocks a game
                    best = None
                cfg["pressure_target"] = best if best is not None else DEFAULT_PRESSURE_TARGET
        if req.mode == "x01":
            start = cfg.get("start", 501)
            valid_start = (
                type(start) is int and start in X01_STARTS
            ) or (
                isinstance(start, list)
                and len(start) == len(players)
                and all(type(value) is int and value in X01_STARTS for value in start)
            )
            if not valid_start:
                raise HTTPException(status_code=400,
                                    detail="start must be one of " + "/".join(map(str, X01_STARTS)))
            do = cfg.get("double_out", True)
            configured_players = cfg.get("players") or []
            if isinstance(do, list) and configured_players and len(do) != len(configured_players):
                raise HTTPException(status_code=400,
                                    detail="double_out list must match players")
            # One player is a plain X01, which takes scalars: a one-player list is that player's
            # answer (Play's solo Handicap sent `start: [n]`, and X01.init raised on
            # it; a solo `double_out: [False]` played double-out because bool([False]) is True).
            if len(players) == 1:
                if isinstance(start, list):
                    cfg["start"] = start[0]
                if isinstance(do, list):
                    if len(do) != 1 or type(do[0]) is not bool:
                        raise HTTPException(status_code=400,
                                            detail="double_out must be true or false for one player")
                    cfg["double_out"] = do[0]
        if req.mode in ("x01", "match501") and isinstance(cfg.get("double_in"), list):
            raise HTTPException(status_code=400, detail="double_in is one choice for all players here")
        if req.mode == "match501":
            if cfg.get("ranked") and any(stats_off):
                raise HTTPException(
                    status_code=400,
                    detail="Ranked matches require Stats ON for both players",
                )
            at_home = [p for p in players if cfg.get("ranked") and not send_consent.may_send(ctx, p)]
            if at_home:
                raise HTTPException(status_code=400, detail="%s: these games stay on this board, so the "
                                    "match can not be ranked" % ", ".join(str(p) for p in at_home))
            hidden = [p for p in players if cfg.get("ranked") and not send_consent.may_rank(ctx, p)]
            if hidden:
                raise HTTPException(status_code=400, detail="%s: ranked results are on a list everyone can "
                                    "see, and these scores stay off Global" % ", ".join(str(p) for p in hidden))
            import random as _random
            rules = resolve_match_rules(
                cfg.get("players") or [], int(cfg.get("legs", 3)),
                bool(cfg.get("ranked")), cfg.get("starter_mode", "off"),
                identity_present=identity is not None,
                # a key file, a live guest pass, or the ID this start makes
                signed_in=board_ids.signed_in_at_start(ctx),
                rng=_random.Random(),
                double_in=bool(cfg.get("double_in")),
                warmup=bool(cfg.get("warmup")))
            # ROUTE policy: refuse. (The tournament runner's policy is to degrade to
            # friendly — same rules, different policy.
            if cfg.get("ranked") and rules.blockers:
                raise HTTPException(status_code=400,
                                    detail=BLOCKER_MESSAGES[rules.blockers[0]])
            cfg = dict(cfg)
            cfg["ranked"] = rules.ranked
            cfg["starter_mode"] = rules.starter_mode
            cfg["leg_starter"] = rules.leg_starter     # None = a bull-off decides
        elif (honours_start_seat(req.mode) and len(players) >= 2 and not cfg.get("teams")
              and cfg.get("starter_mode") in STARTER_MODES and cfg.get("starter_mode") != "off"):
            # Who throws first in one unranked game: the same rules as a
            # match, re-decided on every start so a rematch never keeps the last seat. "off" or
            # no choice stamps nothing — seat 0 starts, the config stays what it always was.
            import random as _random
            rules = resolve_match_rules(players, 1, False, cfg["starter_mode"],
                                        identity_present=True, signed_in=lambda _p: True,
                                        rng=_random.Random())
            cfg = dict(cfg)
            cfg["leg_starter"] = rules.leg_starter     # None = a bull-off decides
        if req.mode in ("cricket", "cricket_noscore") and not cfg.get("players"):
            cfg = dict(cfg)
            cfg["players"] = [(req.player or default_player).strip() or default_player]
        if req.mode == "cricket" and "variant" not in cfg and "scoring" not in cfg:
            cfg = dict(cfg)
            cfg.setdefault("variant", "score")
        try:
            try:
                return pipe.start_game(req.mode, req.player or default_player, cfg)
            except StageWriteError:
                # The empty-board reference did not fit: a long upload backlog filled the ramdisk.
                # Move queued frames to the SD card and try once more before refusing the game.
                # (a board with no central has no queue to move: its stage tree is pruned instead)
                moved = stage_retention.relieve(ctx, min_free=RAMDISK_MIN_FREE)
                _elog("stage_full", where="/game/new", moved=moved)
                return pipe.start_game(req.mode, req.player or default_player, cfg)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except StageWriteError as e:
            raise HTTPException(status_code=507, detail=str(e))

    def _change_turns(verb: str, *args, mid_visit: bool = False) -> tuple[str, str]:
        """Change who throws, without a dart. (who was up, who is up now)
        `mid_visit`: the game itself decides what goes while darts are in the visit."""
        if st.game is None:
            raise HTTPException(status_code=409, detail="start a game first")
        if st.game.is_over:
            raise HTTPException(status_code=409, detail="game over — start a new game")
        if live_match_port(ctx) is not None:
            raise HTTPException(status_code=409, detail="an online match keeps its turn order")
        if not mid_visit and (st.held or (st.throw_in_visit or 0) > 0):
            raise HTTPException(status_code=409,
                                detail="darts are in this visit — pull or confirm them first")
        change = getattr(st.game, verb, None)
        if not callable(change):
            raise HTTPException(status_code=409, detail="this game keeps its turn order")
        before, decided = st.game.current_player, decided_places(st.game)
        try:
            change(*args)
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e))
        now = st.game.current_player
        _stats_safe(lambda: _persist_skip_log(stats, st))
        _elog(verb, args=list(args), before=before, next=now, run_id=st.run_id)
        announce_places(pipe, decided)
        if st.game.is_over:
            end_without_a_dart(pipe)        # it was the last turn the game waited for
        elif now != before:
            pipe.pub_turn()
        _touch()
        return before, now

    @app.post("/game/skip")
    def game_skip():
        """Party 501: pass the current player's turn to the next player, before a dart."""
        before, now = _change_turns("skip_turn")
        return {"skipped": before, "next": now, **_game_view()}

    @app.post("/game/skip/undo")
    def game_skip_undo():
        """Party 501: the skipped player's turn is theirs again, until the next dart."""
        _before, now = _change_turns("undo_skip")
        return {"restored": now, **_game_view()}

    @app.post("/game/sit-out")
    def game_sit_out(req: SitOutReq):
        """Party 501: a player leaves the turn order for a while, or comes back."""
        _before, now = _change_turns("set_sitting_out", req.seat, req.sitting, bool(st.held),
                                     mid_visit=True)
        return {"next": now, **(pipe.preview() if st.held else _game_view())}

    @app.post("/game/join")
    def game_join(req: JoinReq):
        """Party 501: somebody new comes into the running game, until a player has finished."""
        if st.game is None:
            raise HTTPException(status_code=409, detail="start a game first")
        if live_match_port(ctx) is not None:
            raise HTTPException(status_code=409, detail="nobody can join an online match")
        name = req.player.strip()
        if not name:
            raise HTTPException(status_code=400, detail="a player needs a name")
        refused = _not_now([name], req.can_ask)
        if refused is not None:
            return refused
        with st.scoring_lock:
            try:
                start = join_game(ctx, name, req.double_out, req.double_in)
            except ValueError as e:
                raise HTTPException(status_code=409, detail=str(e))
        _touch()
        return {"joined": name, "start": start, **(pipe.preview() if st.held else _game_view())}

    @app.post("/game/settle")
    def game_settle():
        """Party 501: somebody has won and the others stop playing for places. The game is over with
        its result, and the finished board stays."""
        if st.game is None:
            raise HTTPException(status_code=409, detail="start a game first")
        if st.game.is_over:
            raise HTTPException(status_code=409, detail="game over — start a new game")
        if not pipe.settle_game():
            raise HTTPException(status_code=409, detail="nobody has won this game yet")
        return _game_view()

    @app.get("/game/resumable")
    def game_resumable():
        """Is there an unfinished free-play game in stats.db after a service restart?

        The process does not auto-resume — the start screen offers Resume / Discard.
        Returns `{resumable: null}` when nothing is worth offering.
        """
        if st.game is not None:
            return {"ok": True, "resumable": None, "live": True}
        if stats is None:
            return {"ok": True, "resumable": None}
        tr = getattr(ctx, "tournaments", None)
        if tr is not None and tr.live() is not None:
            return {"ok": True, "resumable": None, "tournament": True}
        try:
            # never a tournament's match: it resumes through its tournament, or its result
            # never reaches the bracket
            cand = find_resumable(free_play_stats(ctx))
        except Exception as e:
            _elog("error", where="game_resumable", err=str(e)[:200])
            cand = None
        out = {"ok": True, "resumable": resumable_public(cand)}
        if tr is not None:
            try:
                tour = tr.in_flight()
            except Exception as e:  # noqa: BLE001 — the free-play card must still answer
                _elog("error", where="game_resumable_tournament", err=str(e)[:200])
                tour = None
            if tour is not None:
                out["tournament"] = tour
        return out

    @app.post("/game/resume")
    def game_resume(req: GameResume = GameResume()):
        """Replay the active free-play run onto the board under its original run_id."""
        return pipe.resume_from_stats(req.run_id if req else None)

    @app.post("/game/abandon")
    def game_abandon(req: GameAbandon = GameAbandon()):
        """Abandon the live game and/or an active stats family (Discard on resume card)."""
        reason = (req.reason if req else None) or "abandon"
        run_id = req.run_id if req else None
        ids = None
        if run_id and stats is not None:
            base = base_run_id(run_id)
            act = stats.active_games()
            ids = family_run_ids(act, base) or [run_id]
        elif run_id:
            ids = [run_id]
        return pipe.abandon_game(reason=reason, run_ids=ids)

    @app.post("/visit/new")
    def visit_new():
        """Start the next visit (after pulling 3 darts): re-reference the empty board AND
        re-anchor from the SAME snapshot (two capture_fn() calls would desync baseline vs
        anchor under auto-exposure)."""
        if st.game is None:
            raise HTTPException(status_code=409, detail="start a game first")
        # Under the scoring lock, like the auto pull: the commit inside empties `held`, bumps
        # `rev` and commits dart by dart; /status must not read in between (routes/review.py,
        # visit_commit). Refused while detection is paused: the pull photographs the board as
        # EMPTY, and a hand is at it (trainer/pipeline/pause.py; Resume asks for the pull itself).
        from trainer.pipeline import pause
        if pause.is_paused(st):
            raise HTTPException(status_code=409, detail="detection is paused — tap Resume first")
        with st.scoring_lock:
            frames = capture_fn()
            events = pipe.manual_pull(frames)        # trainer/pipeline/takeout.manual_pull
            return {"events": events, **_game_view()}

    @app.post("/visit/resume")
    def visit_resume():
        """Undo an EXECUTED takeout: restore the pre-takeout world. One-shot —
        the snapshot dies on use and on the next commit. Follows the undo convention for
        anything the takeout already flushed: VOID locally (never delete), carry run_id."""
        snap = st.takeout_snapshot
        if snap is None:
            raise HTTPException(status_code=409, detail="nothing to resume")
        from trainer.pipeline import pause
        if pause.is_paused(st):
            # the revert puts the pre-pull board back as the reference; a hand is at it now
            raise HTTPException(status_code=409, detail="detection is paused — tap Resume first")
        # A dart that landed after the pull of a FULL card (an auto-bounce keeps the window open on
        # purpose, pipeline.decide._hold_auto_bounce) would sit on the restored card as a 4th, and
        # the pull would drop it. Nothing has changed yet: the pull stands, the dart stays on the new
        # card, and ↩ goes (no key that cannot work).
        from trainer.pipeline.takeout import darts_after_pull, resume_overfills_card
        if resume_overfills_card(st, snap):
            st.takeout_snapshot = None
            _touch()
            _elog("visit_resume_refused", code="card_full", n_after=len(darts_after_pull(st)),
                  n_card=len(snap["held"]))
            raise HTTPException(status_code=409,
                                detail="a dart landed after the pull — the pull stands")
        # Tournament guard BEFORE any mutation: the undo voids FLUSHED
        # throws, and the journal must be able to represent that erase. If it can't (a leg
        # ended in the flushed region), refuse with the snapshot intact — void is the recovery.
        tr = getattr(ctx, "tournaments", None)
        if tr is not None and tr.on_board() is not None:
            try:
                tr.check_rewind(snap["n_flushed"])
            except ValueError as e:
                raise HTTPException(status_code=409, detail=str(e))
        mp = live_match_port(ctx)
        if mp is not None:
            # An online match: the pull has gone to the hub and passed the turn, so the hub
            # is asked first and its answer is waited for (online revert
            # pull). Nothing local has changed yet. A refusal means the pull stands — the
            # snapshot goes, and with it the button; no answer keeps it for another try.
            try:
                ans = mp.rewind_pull() or {}
            except Exception as e:  # noqa: BLE001 — a port fault must not restore half a visit
                _elog("error", where="match_port_rewind", err=str(e))
                ans = {"ok": False, "message": "no connection — try again",
                       "keep_snapshot": True}
            if not ans.get("ok"):
                if not ans.get("keep_snapshot"):
                    st.takeout_snapshot = None
                    _touch()
                _elog("visit_resume_refused", code=ans.get("code"),
                      keep_snapshot=bool(ans.get("keep_snapshot")))
                raise HTTPException(status_code=409,
                                    detail=ans.get("message") or "the pull stands")
        # Under the scoring lock from here to the end (the hub's answer above is waited for OUTSIDE
        # it: a lock held across a round-trip would freeze /status and detection). Unlocked, a dart
        # the cameras held between `post_takeout_held` below and the restore was on neither card
        # and vanished (test_review_lock). So the card-full check is taken again
        # in here, against the darts that stand now; nothing local has changed yet.
        with st.scoring_lock:
            if resume_overfills_card(st, snap):
                st.takeout_snapshot = None
                _touch()
                _elog("visit_resume_refused", code="card_full", n_after=len(darts_after_pull(st)),
                      n_card=len(snap["held"]))
                raise HTTPException(status_code=409,
                                    detail="a dart landed after the pull — the pull stands")
            st.takeout_snapshot = None
            st.confirm_snapshot = None
            _touch()
            # the card was ONE player's visit: its rows are in that seat's run (-pN in pass-the-board),
            # not the game's base id
            from types import SimpleNamespace
            from trainer.pipeline.events import throw_run_id
            _card_run = throw_run_id(SimpleNamespace(run_id=snap["run_id"], game=snap["game"])) or snap["run_id"]
            for _ in range(snap["n_flushed"]):
                _stats_safe(lambda: stats.void_last_throw(_card_run))
            if not snap["n_flushed"] and stats is not None and snap["run_id"]:
                _stats_safe(lambda: stats.add_pull(snap["run_id"], -1))    # else it went with the voided darts
            # Darts that landed AFTER the takeout (auto-bounce, late hold) sit in st.held while the
            # snapshot still points at the pre-takeout card. Blind-assign snap["held"] used to drop
            # them (0.7.50 follow-up). Keep post-snapshot arrivals on the restored card.
            post_takeout_held = list(st.held)
            # The flushed darts are throws on central now, under the ids of that flush. Each restored
            # dart keeps its own: a re-commit relabels ITS capture, and a removal names the throw it
            # voids. Paired by folder with the flush; any doubt stamps nothing and
            # leaves every flushed id spent (pipeline.score.restore_record_ids).
            paired = _restore_record_ids(st, snap)
            if snap["n_flushed"] and not paired:
                _elog("visit_resume_ids_unpaired", n_flushed=snap["n_flushed"],
                      n_meta=len(st.last_flushed or {}), n_held=len(snap["held"]),
                      round=snap["round_idx"], run_id=snap["run_id"])
            # The revert CONSUMED that flush: each restored dart now carries its own id and voided
            # capture, and every id stays spent in record_used. The flush record is per round and
            # cumulative (0.11.43), so left in place a removed dart's old throw would sit in the NEXT
            # pull's record and the card of a second revert would never pair.
            # What the revert still owes central: the throws this pull's flush made of the CARD (the darts
            # held at the snapshot). Never a dart the snapshot already holds as committed — in visit_buf,
            # or only in history when a game-ending dart flushed its visit inline before the pull
            # (those are valid darts of the game). Fail closed: unless the flush holds
            # exactly as many such throws as the card had darts, it cannot be proven that each is a card
            # dart's — nothing is owed, nothing will be voided, and it is logged.
            _rd = str(snap["round_dir"])
            _kept = ({str(t["td"]) for t in snap["visit_buf"]}
                     | {str(h.get("td")) for h in snap["history"]})
            _owed = {m["capture_id"]: {"meta": dict(m), "td": td}
                     for td, m in (st.last_flushed or {}).items()
                     if str(Path(td).parent) == _rd and td not in _kept
                     and m.get("dart_index") and m.get("capture_id")}
            if snap["n_flushed"] and len(_owed) == snap["n_flushed"]:
                st.revert_open = _owed
            else:
                st.revert_open = {}
                if _owed:
                    _elog("revert_open_unproven", n_owed=len(_owed), n_flushed=snap["n_flushed"],
                          round=snap["round_idx"], run_id=snap["run_id"])
            # Keep only the flush entries of darts the restored history holds as committed: a game-ending
            # dart flushed its visit inline, and /correct of it finds its central payload only here.
            _hist = {str(h.get("td")) for h in snap["history"]}
            st.last_flushed = {td: m for td, m in (st.last_flushed or {}).items() if str(td) in _hist}
            undone, was_finished = st.game, st.finished
            keep_table(undone, snap["game"])
            st.game = snap["game"]
            # A skip after the pull lives only on the live game until persist; the snapshot
            # is the pre-pull world, so stats must follow it the way /undo does.
            _stats_safe(lambda: _persist_skip_log(stats, st))
            st.history = snap["history"]
            st.ref_frames = snap["ref_frames"]
            st.empty_anchor = snap["empty_anchor"]     # pre-takeout emptiness judge
            st.held = list(snap["held"]) + post_takeout_held
            st.round_dir = snap["round_dir"]
            from trainer.photo_pref import round_reopened
            round_reopened(st, ctx)
            st.round_idx = snap["round_idx"]
            st.round_ref = snap.get("round_ref")
            st.visit_buf = snap["visit_buf"]
            st.visit_frames = snap["visit_frames"]
            st.throw_in_visit = snap["throw_in_visit"]
            st.finished = snap["finished"]
            withdraw_result(ctx, st, undone, was_finished)
            st.throws_in_session = snap["throws_in_session"]
            st.disputed = False
            # The snapshot restores the visit's SCORE world. It also rolls back the board half of the
            # takeout — the baseline re-point and any confirmed-empty anchor refresh `_do_takeout` did
            # — and that half is only correct if the takeout was FALSE (the darts still
            # stand). When the pull was real and the player is merely reverting to fix a misread
            # dart, the restored `visit_frames`/`throw_in_visit` describe a board that no longer
            # exists, and nothing else will ever re-point them: the "board went empty" transition that
            # normally does has already been spent. Flag the debt; the commit that ends this visit
            # MEASURES the board and settles it (routes/review.py _end_resumed_visit).
            st.resumed_takeout = True
            # A resume supersedes any AUTO takeout still waiting on save_first (the takeout-commit
            # gate) — the same reason /visit/new and /game/new clear it. Reachable: the takeout
            # executes, auto-bounce appends a held dart WITHOUT clearing the snapshot
            # (routes/detect.py), a settle then arrives dirty=1 and stashes the takeout, and the next
            # /poll runs the pending_takeout branch BEFORE poll_event() — force-committing the visit
            # this call just restored, against frames captured before the revert. It would also
            # double-run _begin_visit() over the visit _end_resumed_visit has already ended.
            st.pending_takeout = None
            st.save_first_defers = 0
            if monitor is not None:
                monitor.reset_peak()
            _elog("visit_resume", run_id=snap["run_id"], n_voided=snap["n_flushed"])
            # Journal the rewind fact (after the restore, mirroring on_correct/on_undo policy):
            # replay erases the takeout's flush-commits + turn machinery from this fact. An append
            # OSError becomes a 500 + journal_broken — surfaced, never silent.
            if tr is not None and tr.on_board() is not None:
                tr.on_visit_rewound(snap["n_flushed"])
            if mp is not None:
                notify_match_port(ctx, "match_port_resumed", "on_visit_resumed", elog=_elog)
            return _game_view()
