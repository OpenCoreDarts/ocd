"""Typing Protocol for optional external-match integration.

Off state is ``ctx.match_port is None`` — no Null object. Core call sites guard
through ``live_match_port(ctx)`` and call into the port through ``notify_match_port(..)``
below (pass ``port=`` when the site already resolved it) — never with a hand-rolled try.
"""
from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class MatchPort(Protocol):
    """The ONE hook an external-match plugin implements.
    Off state is ``ctx.match_port is None`` — no Null object."""
    def live(self) -> bool: ...
    def allows_scoring(self) -> bool: ...
    def is_my_turn(self) -> bool | None: ...
    def public_status(self) -> dict: ...
    def join(self, match_id: str, token: str, name: str | None = None) -> dict: ...
    def leave(self) -> dict: ...
    def void(self) -> dict: ...
    def on_hold_dart(self, label: dict, confirmed: dict | None,
                     idx: int | None = None) -> None: ...   # idx = slot of a recovered dart
    def on_throw(self, label: dict, confirmed: dict | None, events: list) -> None: ...
    def on_visit_pull(self) -> None: ...
    # Take this board's last pull back on the hub and WAIT for the answer:
    # {"ok": True} or {"ok": False, "code", "message", "keep_snapshot"}. /visit/resume calls
    # it before it restores anything; on_visit_resumed follows the local restore.
    def rewind_pull(self) -> dict: ...
    def on_visit_resumed(self) -> None: ...
    def on_correct(self, label: dict, confirmed: dict | None,
                   idx: int | None = None) -> None: ...
    def on_remove(self, idx: int) -> None: ...            # phantom / discarded held dart
    def on_turn_signal(self, kind: str) -> None: ...      # "out_of_turn" | "in_turn"
    def on_state_changed(self) -> None: ...               # after every rev bump
    # OPTIONAL (read with getattr, so older ports stay valid):
    #   holds_darts() -> bool   the hub still has darts of THIS board standing — a pull is
    #                           then this board's to send whatever the local replica says.
    #   chalk(run_id) -> dict | None   the x01 chalkboard of the port's OWN run, shaped like
    #                           trainer.stats.chalk.view ({"leg", "cols"}); {} = mine, nothing
    #                           to show; None = not my run (the local store answers).
    #   player_colors: list | None   each seat's picked colour from the match ("#rrggbb" or
    #                           None per seat) — trainer.colors uses it for the LEDs
    #                           (pipeline.events.remote_colors). None = colour as before.


MISS_LABEL = {"score": "MISS", "sector": None, "ring": "miss"}


def live_match_port(ctx):
    """The bound match port when it is LIVE, else None — the one guard every core site uses.

    `live()` is called exactly once and OUTSIDE any try, as every hand-rolled copy of this
    guard did: a port whose live() raises propagates (only ctx.touch shields it, because a
    rev bump must never break the FSM). getattr because route/pipeline unit tests pass
    stand-in contexts; a real TrainerContext always declares match_port."""
    mp = getattr(ctx, "match_port", None)
    if mp is not None and mp.live():
        return mp
    return None


def notify_match_port(ctx, where: str, method: str, *args, elog=None, port=None) -> None:
    """One call into the live match port; a failure is logged under `where` and swallowed —
    a plugin must never cost the dart. `elog` defaults to ctx.elog. `port`: the port this
    site already got from live_match_port — used as is, so live() is not asked twice."""
    mp = port if port is not None else live_match_port(ctx)
    if mp is None:
        return
    try:
        getattr(mp, method)(*args)
    except Exception as e:
        try:
            (elog or ctx.elog)("error", where=where, err=str(e))
        except Exception:
            pass


def port_label(point, score_parts_fn=None) -> dict:
    """The {score, sector, ring} label a MatchPort takes for one dart; no point = a MISS.
    `score_parts_fn` lets a caller keep its own monkeypatch seam (trainer.pipeline's)."""
    if not point:
        return dict(MISS_LABEL)
    if score_parts_fn is None:
        from calibration.board_geometry import score_parts as score_parts_fn
    sc, sec, rg = score_parts_fn(point["x"], point["y"])
    return {"score": sc, "sector": sec, "ring": rg}
