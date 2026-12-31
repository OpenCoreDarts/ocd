"""Tournament HTTP routes — mounted by trainer.server.create_app.

Thin surface over TournamentRunner: KeyError→404, DuplicateEntrant/AlreadyRetired→422, ValueError→409,
JournalCorrupt→409, JournalBroken→409.
"""
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from trainer.identity import normalize_player
from trainer.routes.guest import board_url, qr_png
from trainer.schemas import (
    TournamentNew, TournamentEntrant, TournamentDraw,
    TournamentMatchStart, TournamentMatchVoid, TournamentPlayoffs, TournamentFinals,
    TournamentRetire, TournamentAway,
)
from trainer.send_consent import NeedsAnswer
from trainer.stats.pace import board_pace
from trainer.tournament.journal import JournalBroken, JournalCorrupt
from trainer.tournament.replay import ReplayDivergence
from trainer.tournament.runner import AlreadyRetired, DuplicateEntrant


def _call(fn):
    """Map runner exceptions to HTTP status codes."""
    try:
        return fn()
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ReplayDivergence as e:
        raise HTTPException(
            status_code=409,
            detail="replay diverged at seq %s: journal says %s, game code says %s"
                   % (e.seq, e.expected, e.got)) from e
    except (DuplicateEntrant, AlreadyRetired) as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except (JournalCorrupt, JournalBroken) as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


def _entrant_name(raw) -> str:
    """Same rule as roster / UI validPlayer: 3+ chars after strip/lower, not "player"."""
    name = (raw or "").strip()
    key = normalize_player(name)
    if not key or len(key) < 3 or key == "player":
        raise HTTPException(status_code=400,
                            detail='names need 3+ letters ("player" is reserved)')
    return name


def mount(app, ctx, pipe):
    def _tr():
        tr = getattr(ctx, "tournaments", None)
        if tr is None:
            raise HTTPException(status_code=503, detail="tournaments unavailable")
        return tr

    def _rules(req: TournamentNew) -> dict:
        return dict(
            format_name=req.format, legs_to_win=req.legs_to_win,
            final_legs_to_win=req.final_legs_to_win, ranked=req.ranked,
            starter_mode=req.starter_mode or None, start=req.start, out=req.out,
            handicap=req.handicap, target_games=req.target_games, semis=req.semis,
            entrants=[{"name": _entrant_name(e.name), "start": e.start, "out": e.out}
                      for e in req.entrants or []])

    @app.post("/tournament/new")
    def tournament_new(req: TournamentNew):
        tr, rules = _tr(), _rules(req)
        return _call(lambda: tr.create(req.name, draw=req.draw, **rules))

    @app.post("/tournament/preview")
    def tournament_preview(req: TournamentNew):
        """The same request as /tournament/new, answered with who would play whom. Writes nothing."""
        tr, rules = _tr(), _rules(req)
        return _call(lambda: tr.preview(**rules))

    @app.get("/tournaments")
    def tournaments_list():
        tr = _tr()
        return _call(tr.list_tournaments)

    # before /tournament/{tid}, which would take "pace" for a tournament
    @app.get("/tournament/pace")
    def tournament_pace():
        return board_pace(ctx.stats)

    @app.get("/follow")
    def tournament_follow(request: Request, tournament: str):
        """The page on which a phone follows this tournament, as an address and a code to scan."""
        tr = _tr()
        _call(lambda: tr.tournament(tournament))
        url = "%s/?viewer=1&follow=%s" % (board_url(request), tournament)
        return {"url": url, "qr_png": qr_png(url)}

    @app.get("/tournament/{tid}")
    def tournament_get(tid: str):
        tr = _tr()
        out = _call(lambda: tr.state(tid))
        if out["completed"]:
            out["awards"] = _call(lambda: tr.awards(tid))
        return out

    @app.get("/tournament/{tid}/matches")
    def tournament_matches(tid: str, who: str = ""):
        """Open doubles: the best matches with these entrants (ids, by comma) in them."""
        tr = _tr()
        return _call(lambda: tr.matches(tid, [w for w in who.split(",") if w]))

    @app.post("/tournament/{tid}/entrant")
    def tournament_entrant(tid: str, req: TournamentEntrant):
        name = _entrant_name(req.name)
        tr = _tr()
        return _call(lambda: tr.add_entrant(tid, name, start=req.start, out=req.out))

    @app.post("/tournament/{tid}/draw")
    def tournament_draw(tid: str, req: TournamentDraw):
        tr = _tr()
        return _call(lambda: tr.draw(tid, order=req.order))

    @app.post("/tournament/{tid}/playoffs")
    def tournament_playoffs(tid: str, req: TournamentPlayoffs):
        tr = _tr()
        return _call(lambda: tr.start_playoffs(tid, req.size, req.legs_to_win, req.final_legs_to_win,
                                               req.bronze, req.seeds))

    @app.post("/tournament/{tid}/playoffs/preview")
    def tournament_playoffs_preview(tid: str, req: TournamentPlayoffs):
        """The same request as /playoffs, answered with who would play whom. Writes nothing."""
        tr = _tr()
        return _call(lambda: tr.preview_playoffs(tid, req.size, req.legs_to_win, req.final_legs_to_win,
                                                 req.bronze, req.seeds))

    @app.post("/tournament/{tid}/finals")
    def tournament_finals(tid: str, req: TournamentFinals):
        tr = _tr()
        return _call(lambda: tr.start_finals(tid, req.semis, req.legs_to_win, req.final_legs_to_win))

    @app.post("/tournament/{tid}/finals/preview")
    def tournament_finals_preview(tid: str, req: TournamentFinals):
        """The same request as /finals, answered with who would play whom. Writes nothing."""
        tr = _tr()
        return _call(lambda: tr.preview_finals(tid, req.semis, req.legs_to_win, req.final_legs_to_win))

    @app.post("/tournament/{tid}/match/start")
    def tournament_match_start(tid: str, req: TournamentMatchStart):
        tr = _tr()
        try:
            return _call(lambda: tr.start_next_match(tid, slot_id=req.slot_id, can_ask=req.can_ask))
        except NeedsAnswer as ask:
            return JSONResponse(status_code=409, content=ask.body)

    @app.post("/tournament/{tid}/match/void")
    def tournament_match_void(tid: str, req: TournamentMatchVoid):
        tr = _tr()
        _call(lambda: tr.void_match(tid, req.match_id, live_only=req.running))
        return {"ok": True}

    @app.post("/tournament/{tid}/cancel")
    def tournament_cancel(tid: str):
        """Delete/abort an open tournament (voids live match if any). Stays listed as cancelled."""
        tr = _tr()
        return _call(lambda: tr.cancel(tid))

    @app.post("/tournament/{tid}/retire")
    def tournament_retire(tid: str, req: TournamentRetire):
        tr = _tr()
        return _call(lambda: tr.retire(tid, req.entrant_id))

    @app.post("/tournament/{tid}/away")
    def tournament_away(tid: str, req: TournamentAway):
        """Somebody of an open pool is away for a while, or back."""
        tr = _tr()
        return _call(lambda: tr.set_away(tid, req.entrant_id, req.away))

    @app.post("/tournament/{tid}/match/resume")
    def tournament_match_resume(tid: str):
        """Resume an in-flight match after restart — journal replay through real game code."""
        tr = _tr()
        return _call(lambda: tr.resume_match(tid))
