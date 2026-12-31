"""A player comes into a running Party 501 (the rules: `trainer.games.party501`).

The game decides whether it goes and on which score. Everything the board keeps per seat grows by
one with it: the game's config, the row in the stats store, who this player is and what they answered
about sending. The game does not count for their statistics: they did not play it from the start.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from trainer import board_ids, send_consent
from trainer.games.base import PER_SEAT
from trainer.identity import normalize_player

if TYPE_CHECKING:
    from trainer.context import TrainerContext
    from trainer.session import SessionState


def seat_config(ctx: TrainerContext, config: dict, game: Any) -> dict:
    """`config` with the game's newest player as its last seat. A rule that was one value for all
    becomes a list where this player's differs."""
    name, sub, seats = game.players[-1], game.games[-1], len(game.players) - 1
    cfg = {**config, "players": [*game.players], "joined": len(game.joined)}
    for key, default in PER_SEAT.items():
        have, own = cfg.get(key, default), getattr(sub, key)
        if isinstance(have, (list, tuple)):
            cfg[key] = [*have, own]
        elif have != own:
            cfg[key] = [have] * seats + [own]
    off = cfg.get("stats_off")
    cfg["stats_off"] = [*(off if isinstance(off, list) else [False] * seats), True]
    answered = send_consent.stamp(ctx, {}, [name])
    for key in send_consent.KEYS:
        flags = cfg.get(key)
        if isinstance(flags, list) or key in answered:
            cfg[key] = [*(flags if isinstance(flags, list) else [False] * seats),
                        *answered.get(key, [False])]
    return cfg


def join_game(ctx: TrainerContext, name: str, double_out: bool | None = None,
              double_in: bool | None = None) -> int:
    """Seat this player in the running game. The score they start on; ValueError when it is refused."""
    st: SessionState = ctx.st
    game: Any = st.game
    if not callable(getattr(game, "join", None)):
        raise ValueError("nobody can join this game")
    if normalize_player(name) in {normalize_player(p) for p in game.players}:
        raise ValueError("%s is in this game already" % name)
    joiner = game.join(name, double_out, double_in)
    board_ids.ensure(ctx, [name], "game")
    st.config = seat_config(ctx, st.config or {}, game)
    who = ctx.identity_record(name)
    if who:
        st.play_ids = {**(st.play_ids or {}), normalize_player(name): who}
    if ctx.stats is not None and st.run_id:
        run, seat = st.run_id, len(game.players) - 1
        grown = {k: st.config[k] for k in ("players", "joined", "stats_off", *PER_SEAT, *send_consent.KEYS)
                 if k in st.config}
        if st.play_ids:
            grown |= {"player_ids": st.play_ids,
                      "player_npubs": {k: v["npub"] for k, v in st.play_ids.items()}}
        ctx.stats_safe(lambda: ctx.stats.add_seat(
            ["%s-p%d" % (run, i) for i in range(seat)], "%s-p%d" % (run, seat),
            player=normalize_player(name), patch={**grown, "skips": list(game.skip_log)}, tracked=False))
    ctx.roster.remember(name)
    ctx.elog("join", player=name, start=joiner.start, run_id=st.run_id)
    return joiner.start


def keep_table(was: Any, now: Any) -> bool:
    """`now` is the game from before a dart that was taken back. Whoever joined after that dart is
    still in it, and who sits out does not change. True when the turn log changed with it."""
    keep = getattr(now, "keep_table", None)
    return bool(callable(keep) and keep(was))
