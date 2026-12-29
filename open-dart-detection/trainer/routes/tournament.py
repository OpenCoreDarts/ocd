"""Tournament HTTP routes — mounted by trainer.server.create_app.

Thin surface over TournamentRunner: KeyError→404, DuplicateEntrant/AlreadyRetired→422, ValueError→409,
JournalCorrupt→409, JournalBroken→409.
"""
from fastapi import HTTPException
from fastapi.responses import JSONResponse

from trainer.identity import normalize_player
from trainer.schemas import (
    TournamentNew, TournamentEntrant, TournamentDraw,
    TournamentMatchStart, TournamentMatchVoid, TournamentPlayoffs, TournamentRetire,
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

    @app.post("/tournament/new")
    def tournament_new(req: TournamentNew):
        tr = _tr()
        entrants = [{"name": _entrant_name(e.name), "start": e.start, "out": e.out}
                    for e in req.entrants or []]
        return _call(lambda: tr.create(
            req.name, req.format, req.legs_to_win,
            final_legs_to_win=req.final_legs_to_win, ranked=req.ranked,
            starter_mode=req.starter_mode or None, start=req.start, out=req.out,
            handicap=req.handicap, target_games=req.target_games, entrants=entrants))

    @app.get("/tournaments")
    def tournaments_list():
        tr = _tr()
        return _call(tr.list_tournaments)

    # before /tournament/{tid}, which would take "pace" for a tournament
    @app.get("/tournament/pace")
    def tournament_pace():
        return board_pace(ctx.stats)

    @app.get("/tournament/{tid}")
    def tournament_get(tid: str):
        tr = _tr()
        return _call(lambda: tr.state(tid))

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
        return _call(lambda: tr.start_playoffs(tid, req.size, req.legs_to_win,
                                               final_legs_to_win=req.final_legs_to_win,
                                               bronze=req.bronze))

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
        _call(lambda: tr.void_match(tid, req.match_id))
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

    @app.post("/tournament/{tid}/match/resume")
    def tournament_match_resume(tid: str):
        """Resume an in-flight match after restart — journal replay through real game code."""
        tr = _tr()
        return _call(lambda: tr.resume_match(tid))
