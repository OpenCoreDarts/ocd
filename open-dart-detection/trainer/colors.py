"""Player color resolution — publish-time, shared by _pub AND the direct game_start /
game_abandon publish sites (game_start does not go through _pub, so
patching only _pub would ship a color-less first steady green). Roster lookup keys on
normalize_player; unset falls back to the player's slot in the game's players list.
Never returns None: every play event carries a concrete color."""
import re

from trainer.identity import normalize_player

# First the shared player presets 1-6, so defaults look the same in both modes: orange, lime, cyan,
# red, purple, white. Then blue, pink, yellow and mint, so a party of ten has ten colours.
PALETTE = ("#ff5200", "#80ff00", "#00ffff", "#ff0000", "#8000ff", "#ffffff",
           "#0064ff", "#ff00c8", "#ffd000", "#00d4aa")


_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _remote(remote_colors, i: int):
    """Seat `i`'s colour from the online match (the hub's player_colors), checked: only
    "#rrggbb" counts — the hub's list is another board's word."""
    if not isinstance(remote_colors, (list, tuple)) or i >= len(remote_colors):
        return None
    c = remote_colors[i]
    return c if isinstance(c, str) and _HEX.fullmatch(c) else None


def resolve(roster, name, players, remote_colors=None) -> str:
    """`name`'s colour in this game: its entry in slot_defaults (so the deduplicated colour, the
    one the scoreboard shows), else — a name outside the game — the picked colour or the first."""
    key = normalize_player(name or "")
    norm = [normalize_player(p or "") for p in (players or [])]
    if norm and key in norm:
        return slot_defaults(roster, players, remote_colors)[norm.index(key)]
    picked = roster.color(name) if roster is not None and name else None
    return picked or PALETTE[0]


def slot_defaults(roster, players, remote_colors=None) -> list:
    """Every player's color in this game, by seat: the online match's colour for that seat
    (`remote_colors`, the hub's player_colors — another board's pick), else this board's roster
    pick, else the slot default. Two seats never share a colour: in seat order the first keeps
    it and a later seat with the same one (compared without case) takes a default instead; a
    default is never a colour another seat has (an online opponent sat on the
    orange a local player had picked). lib/game_colors.ts `gameColorsFrom` is this rule on the
    tablet — keep them in step, the LEDs and the scoreboard must agree
    (trainer/tests/fixtures/game_colors_cases.json runs both)."""
    names = list(players or [])
    chosen = [_remote(remote_colors, i) or (roster.color(p) if roster is not None and p else None)
              for i, p in enumerate(names)]
    taken: set = set()
    kept: list = []
    for c in chosen:
        if c and c.lower() not in taken:
            taken.add(c.lower())
            kept.append(c)
        else:
            kept.append(None)
    out = []
    for i, c in enumerate(kept):
        if c:
            out.append(c)
            continue
        pick = PALETTE[i % len(PALETTE)]
        for k in range(len(PALETTE)):
            cand = PALETTE[(i + k) % len(PALETTE)]
            if cand not in taken:
                pick = cand
                break
        taken.add(pick)
        out.append(pick)
    return out
