"""THE match rules site.

A ranked 501 from the setup pane and a tournament match are the same match; only the
orchestration differs. Before this module the ranked conditions were implemented twice —
routes/game.py (raising 400) and tournament/runner.py (degrading to friendly) — and
`starter_mode` would have become the third copy, in the path most likely to be forgotten.

Pure: identity availability and sign-in arrive as arguments, so this unit-tests without a
filesystem. Callers keep their own POLICY on blockers; only the RULES live here."""
from __future__ import annotations

from dataclasses import dataclass

STARTER_MODES = ("off", "random", "bulloff_nearest", "bulloff_official")
_BULLOFF = ("bulloff_nearest", "bulloff_official")


class _Messages(dict):
    """Blocker code -> the EXACT string routes/game.py has always returned. `signin:<p>`
    is parameterised; the 400 contract must stay byte-identical."""

    def __missing__(self, key):
        if key.startswith("signin:"):
            return "ranked needs both players signed in: %s is not" % key[7:]
        raise KeyError(key)


BLOCKER_MESSAGES = _Messages({
    "players": "ranked is exactly 2 players",
    "legs": "ranked needs first-to-2 or longer",
    "crypto": "ranked needs player identities; crypto unavailable on this rig",
    "double_in": "ranked is straight-in for both players",
    "warmup": "ranked matches are never a warm-up game",
})


@dataclass(frozen=True)
class MatchRules:
    ranked: bool
    starter_mode: str
    leg_starter: "int | None"     # None = a bull-off must decide it
    blockers: tuple


def resolve(players, legs_to_win, want_ranked, starter_mode, *,
            identity_present: bool, signed_in, rng,
            double_in: bool = False, warmup: bool = False) -> MatchRules:
    player_list = list(players or [])
    blockers = []
    if want_ranked:
        if len(player_list) != 2:
            blockers.append("players")
        if int(legs_to_win or 0) < 2:
            blockers.append("legs")
        if not identity_present:
            blockers.append("crypto")
        else:
            for p in player_list:
                if not signed_in(p):
                    blockers.append("signin:%s" % p)
        # Fail closed: ranked Elo / 501 boards assume straight-in, counted matches.
        if double_in:
            blockers.append("double_in")
        if warmup:
            blockers.append("warmup")
    ranked = bool(want_ranked) and not blockers

    mode = starter_mode if starter_mode in STARTER_MODES else "off"
    # A rated match must not hand a measurable edge to whoever was typed in first.
    if ranked and mode == "off":
        mode = "random"

    if mode in _BULLOFF:
        leg_starter = None
    elif mode == "random":
        leg_starter = rng.randrange(max(2, len(player_list)))
    else:
        leg_starter = 0
    return MatchRules(ranked=ranked, starter_mode=mode, leg_starter=leg_starter,
                      blockers=tuple(blockers))
