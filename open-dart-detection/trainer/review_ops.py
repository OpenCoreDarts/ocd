"""Batch-review verbs as callables — same effects as /review/*.

The HTTP routes stay for the tablet. The relay RPC handlers call these with JSON payloads.
Raises fastapi.HTTPException so both surfaces share the refusal strings.
"""
import contextlib
import functools

from fastapi import HTTPException

from trainer.online_match_port import live_match_port, notify_match_port, port_label
from trainer.pipeline.score import correction_facts

_MISS = {"score": "MISS", "sector": None, "ring": "miss"}
# A bounce-out scores like a miss and is journaled as one; the flag is what lets the
# opponent's scoreboard say BO instead of MISS.
_BOUNCE = {**_MISS, "bounce": True}


def _darts_down(st) -> int:
    """Darts of this visit already standing: the ones ✓ Confirm committed plus the card's. The card
    alone let a 4th dart in after a Confirm, which the pull then silently dropped (property test)
    — and a revert of that visit voided a valid older row of the board's stats."""
    held = list(getattr(st, "held", None) or [])
    if getattr(getattr(st, "game", None), "bounce_rethrows", False):
        held = [h for h in held if not h.get("bounce")]     # visit.held_slots: a bull-off re-throw
    return int(getattr(st, "throw_in_visit", 0) or 0) + len(held)


def _begin_next_visit(st) -> None:
    """A dart typed in (➕ / 💥 / missed the board) is a dart of the visit being played, exactly as a
    held one is (pipeline.hold): the pull before it stands, so ↩ Revert pull is no longer offered.
    Left open, a revert put the typed-in dart on top of the restored card as a 4th dart, the pull
    dropped it, and the next revert voided a valid row of the previous visit."""
    st.takeout_snapshot = None
    st.pull_owed = False


# The plain words for a dart offered to a finished game (two ➕ Dart taps on a
# finished Shanghai answered 409 and the screen said nothing a player could act on).
GAME_OVER_DETAIL = "the game is over — start a new game"


def refuse_if_game_over(st) -> None:
    """No dart is typed into a finished game: the game would not count it while the board's stats
    and central kept it (the revert property test's game-count invariant, seed 4348). ↩ Revert pull
    reopens a game legitimately — it restores the game itself, so this sees it open again."""
    if getattr(getattr(st, "game", None), "is_over", False):
        raise HTTPException(status_code=409, detail=GAME_OVER_DETAIL)


def _darts_past(pv, n_held: int) -> int | None:
    """The closing dart's index when darts lie past it on the card (a checkout, a leg won, the game
    over, or in the checkout family a finish or a bust ends the visit), else None."""
    ci = pv.get("preview_closed_idx")
    if pv.get("preview_visit_closed") and ci is not None and ci < n_held - 1:
        return int(ci)
    return None


def _closing_before(st, pipe, idx: int):
    """Darts past a closing dart BEFORE an edit of dart `idx` — the preview is only built when the
    edit could put a dart past one (an earlier dart of at least two), so the usual verb still
    builds it once."""
    if len(st.held) < 2 or idx >= len(st.held) - 1:
        return None, False
    return _darts_past(pipe.preview(), len(st.held)), True


def _past_detail(ci: int, n_held: int, then: str, shown: int | None = None) -> str:
    """`ci` / `n_held` describe the card after the edit; `shown` is the closing dart's number on
    the card the player is looking at (a removal shifts the darts after it)."""
    n = n_held - 1 - ci
    return ("that makes dart %d end the visit, but %d more dart%s on the card — remove those first "
            "(👻), then %s" % ((ci if shown is None else shown) + 1, n,
                               "s are" if n != 1 else " is", then))


def _edit_creates_darts_past(pv, n_held: int, before, checked: bool) -> int | None:
    """The closing dart index when THIS edit put darts past one — a card that already had them
    (only a hand-built one: decide keeps an auto-bounce out of a closed visit) is left alone, so a
    correction that changes nothing is never refused."""
    ci = _darts_past(pv, n_held)
    if ci is None or (checked and before is not None):
        return None
    return ci


def _hub_takes_insert_before_win(ctx) -> bool:
    """Online, a dart in front of the closing dart is a dart in front of a leg / match win. A hub
    before 0.11.44 refuses that (its turn already moved on the win) and the board would show the
    player's correct action as a dispute: only a hub that says `insert_before_win` gets it."""
    if ctx is None:
        return True
    from trainer.online_match_port import live_match_port
    mp = live_match_port(ctx)
    if mp is None:
        return True
    try:
        return bool((mp.public_status() or {}).get("insert_before_win"))
    except Exception:   # noqa: BLE001 — no word from the port is no capability
        return False


def _sits_before_closing(pv, pos: int) -> bool:
    ci = pv.get("preview_closed_idx")
    return bool(pv.get("preview_visit_closed")) and ci is not None and pos < ci


def place_or_refuse(st, pipe, row, at=None, no_score: bool = False,
                    ctx=None) -> tuple[dict, int | None]:
    """Put a typed-in dart on the card at `at` (None appends) and begin the visit it belongs to
    (_begin_next_visit). Returns (the preview — the verb's reply, computed once in the usual case —,
    the slot to tell the hub, or None when the dart is simply last).

    No dart may lie PAST the dart that ends the visit: committed there, it is counted by no game but
    kept by the board's stats and central (revert property test, seeds 20028 / 20597).
    - A NO-SCORE dart (bounce-out, missed the board) that would land past it goes in just BEFORE
      it: it was thrown before it, and a MISS there can never change a bust or a checkout (the
      UI appends; on 40, dart 1 off the board then the detected D20 is the everyday case).
    - Anything else past it is refused, and the card and revert window are left exactly as they
      were — the placed row is taken back by POSITION, never by equality (two equal-looking rows)."""
    before = (getattr(st, "takeout_snapshot", None), getattr(st, "pull_owed", False))
    _begin_next_visit(st)
    pos = len(st.held) if at is None else at
    st.held.insert(pos, row)
    pv = pipe.preview()
    ci = _darts_past(pv, len(st.held))
    if ci is not None and no_score and pos > ci:
        del st.held[pos]
        pos = ci
        st.held.insert(pos, row)
        pv = pipe.preview()
        ci = _darts_past(pv, len(st.held))
    # The FINAL position decides, not how the dart got there: a request that NAMES the slot in
    # front of the closing dart (/review/missed idx 0) is the same insert as an appended miss moved
    # there, and an old hub must hear neither.
    if (ci is None and no_score and _sits_before_closing(pv, pos)
            and not _hub_takes_insert_before_win(ctx)):
        assert st.held[pos] is row
        del st.held[pos]
        st.takeout_snapshot, st.pull_owed = before
        raise HTTPException(status_code=409, detail=(
            "ocdarts.com cannot take a dart in front of the winning dart yet — pull the darts"))
    if ci is not None:
        assert st.held[pos] is row
        del st.held[pos]
        st.takeout_snapshot, st.pull_owed = before
        # The card's closing dart ended the GAME (a checkout of the last leg, the last round by
        # count): say so — the way on is the pull, which finishes it.
        over = bool(pv.get("preview_over"))
        if ci != pos:
            detail = (("dart %d ended the game — correct it first, or pull the darts to finish"
                       if over else "dart %d ended the visit — correct it first, or pull the darts")
                      % (ci + 1))
        elif no_score:          # a miss can only end it by count: the game has no dart left
            detail = ("the game is over — no dart is left in it, pull the darts to finish"
                      if over else "no dart is left in this game for it — pull the darts")
        else:
            detail = "that dart would end the visit before the darts after it"
        raise HTTPException(status_code=409, detail=detail)
    return pv, (pos if pos < len(st.held) - 1 else None)


def _full_detail(st, then: str) -> str:
    """Why a dart cannot be added: a full card can lose a wrong dart first; a visit ✓ Confirm already
    committed in full has nothing to phantom — the next thing is the pull."""
    if not (getattr(st, "held", None) or []):
        return "visit is full — pull the darts off the board, then throw"
    return "visit is full — phantom " + then


def refuse_if_not_on_turn(ctx) -> None:
    """A review verb that CREATES a dart may not run on the board that is not on turn.

    Bounce on the waiting player's board added a MISS
    (the motion path and /detect already refused or parked), the hub refused it, and the
    board then sat mid-visit on a dart the match does not have — it stopped following the
    hub, and the advised pull committed that MISS as the player's whole visit. Gated on
    the live match port, so offline play is untouched. Corrections and
    removals of darts this board already holds stay allowed: they create nothing."""
    mp = live_match_port(ctx)
    if mp is None or mp.allows_scoring():
        return
    ctx.elog("online_not_my_turn", where="review")
    raise HTTPException(
        status_code=409,
        detail="online match: not your turn — add or bounce a dart once your turn starts")


def _port_call(ctx, where, method, *args) -> None:
    """One call into the live match port, every failure logged. There is NO
    `except TypeError: retry without idx` ladder: every shipped port takes
    `idx`, so the only TypeError such a ladder could catch was a real one
    raised inside the port — which it then retried against the WRONG dart."""
    notify_match_port(ctx, where, method, *args)


def _after_edit(ctx, pipe, pv, action: str, idx) -> None:
    """Every review verb ends here once its edit has stood: the caller hears the card, and
    /events gets one visit_edited with the whole card (a listener replaces its visit). A
    refused edit (409) never reaches this line, so it publishes nothing."""
    _notify_caller(ctx, pv)
    if not isinstance(pv, dict):
        return
    try:
        from trainer.pipeline.events import visit_edit_payload
        held = ctx.st.held
        at = idx if idx is not None else (len(held) - 1 if held else None)
        pipe.pub("visit_edited", **visit_edit_payload(
            pv, getattr(pipe, "_bus_throw_facts", None), action, at,
            mode=getattr(ctx.st, "mode", None)))
    except Exception as e:  # noqa: BLE001 — a listener's event never costs the edit
        ctx.elog("error", where="visit_edited", err=str(e)[:200])


def _notify_caller(ctx, pv) -> None:
    """One preview, one on_visit. correct, remove, bounce and add all go through here."""
    caller = getattr(ctx, "caller", None)
    if caller is None or not isinstance(pv, dict):
        return
    try:
        caller.on_visit(pv, [h.get("score") for h in (pv.get("held") or [])])
    except Exception:
        pass


def _under_scoring_lock(verb):
    """Run a verb under st.scoring_lock, like the detection path (decide_once) that holds a dart
    and pulls a visit. Unlocked, a verb's check-then-write raced it (trainer/tests/test_review_lock.py): ➕ checked for room, the cameras held a dart, ➕ inserted a
    4th that the pull dropped; 👻 / a tap on a dart while the pull emptied the card raised a 500
    and the visit was scored as detected; and `rev` moved before the card did, so a second screen
    that read /status in between kept the old card. What a verb does inside the lock is what
    hold() already does there: a preview, an enqueue to the match port, the caller, the decision
    log. Nothing waits on the network or on the model."""
    @functools.wraps(verb)
    def run(ctx, *a, **k):
        lock = getattr(ctx.st, "scoring_lock", None)
        with (lock if lock is not None else contextlib.nullcontext()):
            return verb(ctx, *a, **k)
    return run


def board_geometry(ctx) -> dict:
    """What GET /board-geometry returns, for the plugin contract (the bridge's board.geometry RPC):
    the board constants plus the label-only radius of the running model."""
    from trainer.pipeline.score import board_geometry_view
    return board_geometry_view(ctx.st)


@_under_scoring_lock
def correct(ctx, pipe, idx: int, contact_mm: dict) -> dict:
    st = ctx.st
    if not (0 <= idx < len(st.held)):
        raise HTTPException(status_code=409, detail="no such held dart")
    from trainer.pipeline.score import is_label_only, label_only_extent
    old = dict(st.held[idx]["confirmed"]) if st.held[idx].get("confirmed") else None
    past_before, checked = _closing_before(st, pipe, idx)
    saved = dict(st.held[idx])
    st.held[idx]["confirmed"] = {"x": contact_mm["x"], "y": contact_mm["y"]}
    st.held[idx].pop("bounce", None)
    st.held[idx]["no_position"] = False          # a tap IS a position; the model's "no idea" no longer applies
    # Beyond the model's input extent the tap is kept for stats but is not a position label
    st.held[idx]["label_only"] = is_label_only(st.held[idx]["confirmed"], label_only_extent(st))
    pv = pipe.preview()
    ci = _edit_creates_darts_past(pv, len(st.held), past_before, checked)
    if ci is not None:
        # The correction makes an earlier dart end the visit while darts stand after it. Those are
        # real darts the player threw: dropping them would lose their record, committing them would
        # count darts no game counts. So the card stays as it was and the player decides
        # darts never thrown go with 👻; real ones mean the correction is wrong.
        st.held[idx].clear()
        st.held[idx].update(saved)
        raise HTTPException(status_code=409, detail=_past_detail(ci, len(st.held), "correct it"))
    ctx.touch()
    ctx.elog("review_correct", idx=idx,
             moved_mm=(((old["x"] - contact_mm["x"]) ** 2 +
                        (old["y"] - contact_mm["y"]) ** 2) ** 0.5 if old else None),
             **correction_facts(old, st.held[idx]["confirmed"]))
    _port_call(ctx, "match_port_correct", "on_correct",
               port_label(contact_mm), st.held[idx]["confirmed"], idx)
    _after_edit(ctx, pipe, pv, "correct", idx)
    return pv


@_under_scoring_lock
def remove(ctx, pipe, idx: int, reason: str = "remove") -> dict:
    st = ctx.st
    if not (0 <= idx < len(st.held)):
        raise HTTPException(status_code=409, detail="no such held dart")
    past_before, checked = _closing_before(st, pipe, idx)
    d = st.held.pop(idx)
    if checked:
        try:
            pv0 = pipe.preview()
        except Exception:
            st.held.insert(idx, d)              # a preview that raises never loses the dart
            raise
        ci = _edit_creates_darts_past(pv0, len(st.held), past_before, checked)
        if ci is not None:
            # Removing an earlier dart makes a later one end the visit with darts still after it
            # the same rule as a correction — the card stays as it was.
            st.held.insert(idx, d)
            raise HTTPException(status_code=409, detail=_past_detail(
                ci, len(st.held) - 1, "this one", shown=ci + (1 if ci >= idx else 0)))
    # Visit-shrinking edit: any dispute was about the pre-edit board. Leaving
    # st.disputed live re-asserts the amber prompt every 400ms while the card
    # no longer matches what was disputed.
    st.disputed = False
    ctx.touch()
    ctx.elog("review_remove", idx=idx, reason=reason,
             confidence=round(float(d.get("confidence") or 0.0), 4),
             proposed=d.get("proposed"), trigger=d.get("source"))
    # The removed dart is KEPT as its own record (frames + stamps), flagged, never a throw.
    from trainer.pipeline.removed import record_removed
    record_removed(ctx, d, idx, reason)
    if reason == "phantom":
        print("[trainer] PHANTOM removed by the player: conf=%.4f trigger=%s proposed=%s"
              % (d.get("confidence") or 0.0, d.get("source"), d.get("proposed")), flush=True)
    _port_call(ctx, "match_port_remove", "on_remove", idx)
    pv = pipe.preview()
    _after_edit(ctx, pipe, pv, "remove", idx)
    return pv


@_under_scoring_lock
def bounce(ctx, pipe, idx=None) -> dict:
    st = ctx.st
    if st.game is None:
        raise HTTPException(status_code=409, detail="start a game first")
    if not ctx.batch_review:
        raise HTTPException(status_code=409, detail="batch review is off")
    if not (idx is not None and 0 <= idx < len(st.held)):
        refuse_if_game_over(st)
        refuse_if_not_on_turn(ctx)                  # creates a dart (a MISS)
    if idx is not None and 0 <= idx < len(st.held):
        h = st.held[idx]
        past_before, checked = _closing_before(st, pipe, idx)
        saved = dict(h)
        h["bounce"] = True
        h["confirmed"] = None
        if checked:
            try:
                pv0 = pipe.preview()
            except Exception:
                h.clear()                       # a preview that raises never changes the dart
                h.update(saved)
                raise
            ci = _edit_creates_darts_past(pv0, len(st.held), past_before, checked)
            if ci is not None:
                # A dart turned into a miss can make a later one the closing dart.
                h.clear()
                h.update(saved)
                raise HTTPException(status_code=409,
                                    detail=_past_detail(ci, len(st.held), "this one"))
    ctx.touch()
    if idx is not None and 0 <= idx < len(st.held):
        h = st.held[idx]
        ctx.elog("review_bounce", idx=idx,
                 confidence=round(float(h.get("confidence") or 0.0), 4),
                 proposed=h.get("proposed"), trigger=h.get("source"))
        _port_call(ctx, "match_port_correct", "on_correct", _BOUNCE, None, idx)
    else:
        cap = int(st.visit_cap or 3)
        if _darts_down(st) >= cap:
            raise HTTPException(status_code=409, detail=_full_detail(st, "a dart first"))
        pv, at = place_or_refuse(st, pipe, {
            "frames": None, "proposed": None, "confirmed": None, "source": "manual-add",
            "late_add": True, "bounce": True, "confidence": 1.0, "flight": None,
            "capture_source": "manual"}, no_score=True, ctx=ctx)
        ctx.elog("review_bounce", idx=at, late_add=True)
        _port_call(ctx, "match_port_hold", "on_hold_dart", _BOUNCE, None, at)
        _after_edit(ctx, pipe, pv, "bounce", at)
        return pv
    pv = pipe.preview()
    _after_edit(ctx, pipe, pv, "bounce", idx)
    return pv


@_under_scoring_lock
def add(ctx, pipe, contact_mm: dict, idx=None) -> dict:
    st = ctx.st
    if st.game is None:
        raise HTTPException(status_code=409, detail="start a game first")
    if not ctx.batch_review:
        raise HTTPException(status_code=409, detail="batch review is off")
    refuse_if_game_over(st)
    refuse_if_not_on_turn(ctx)
    cap = int(st.visit_cap or 3)
    if _darts_down(st) >= cap:
        raise HTTPException(status_code=409, detail=_full_detail(st, "the wrong dart first, then ➕"))
    ctx.touch()
    row = {"frames": None, "proposed": None,
           "confirmed": {"x": contact_mm["x"], "y": contact_mm["y"]},
           "source": "manual-add", "late_add": True, "confidence": 1.0, "flight": None,
           "capture_source": "manual"}
    # `idx` is the visit's order of throw. Appending unconditionally meant a
    # dart 2 recovered after dart 3 had been detected landed last — reported
    # from the board. Insert-and-shift keeps throw order.
    pv, _at = place_or_refuse(st, pipe, row,
                              idx if (idx is not None and 0 <= idx < len(st.held)) else None)
    ctx.elog("review_add", capture_source="manual", **ctx.signals(emitted=False))
    st.recheck_dart = None      # the player accounted for the dart the after-pull check saw
    from trainer.pipeline import pull_window_shadow
    pull_window_shadow.pair_close(pipe, reason="review_add")
    # The port gets the slot too: the hub appends, so a recovered dart 2 must
    # be mapped to the hub index it actually got, or every later tap/phantom
    # by index addresses the wrong dart on ocdarts.com.
    _port_call(ctx, "match_port_hold", "on_hold_dart",
               port_label(contact_mm), row["confirmed"],
               idx if (idx is not None and 0 <= idx < len(st.held)) else None)
    _after_edit(ctx, pipe, pv, "add", _at)
    return pv


@_under_scoring_lock
def missed(ctx, pipe, idx=None) -> dict:
    """A dart that never touched the board: it counts as a dart of the visit and
    scores 0, but no board could have detected it — no impact, no motion. Not a bounce-out (that
    hit the board, reads BO, and counts against detection): this one reads M, is its own origin
    (`missed_board_by_player`, outside detection's denominator) and has no frames or position.
    `late_add`: the frames taken at commit are not its own, so the round stays out of position
    training like any dart typed in. `idx` = the slot it was thrown in (insert-and-shift, as ➕)."""
    st = ctx.st
    if st.game is None:
        raise HTTPException(status_code=409, detail="start a game first")
    if not ctx.batch_review:
        raise HTTPException(status_code=409, detail="batch review is off")
    if getattr(st.game, "bounce_rethrows", False):
        # the bull-off (local and online): a dart that does not stay in the board is thrown again
        raise HTTPException(status_code=409, detail="bull-off: a dart that misses is thrown again")
    refuse_if_game_over(st)
    refuse_if_not_on_turn(ctx)                      # creates a dart (a MISS)
    cap = int(st.visit_cap or 3)
    if _darts_down(st) >= cap:
        raise HTTPException(status_code=409, detail=_full_detail(st, "a dart first"))
    ctx.touch()
    from trainer.pipeline.origin import MISSED_BOARD_SOURCE
    row = {"frames": None, "proposed": None, "confirmed": None, "source": MISSED_BOARD_SOURCE,
           "late_add": True, "no_position": True, "confidence": 1.0, "flight": None,
           "capture_source": "manual"}
    at = idx if (idx is not None and 0 <= idx < len(st.held)) else None
    pv, at = place_or_refuse(st, pipe, row, at, no_score=True, ctx=ctx)
    ctx.elog("review_missed_board", idx=at, n_held=len(st.held))
    _port_call(ctx, "match_port_hold", "on_hold_dart", dict(_MISS), None, at)
    _after_edit(ctx, pipe, pv, "missed", at)
    return pv
