"""Board identity for highscores: ONE key helper + ONE tag helper shared by the central
submitter and the local board so the two can never drift (the 0.4.18 corrected-flag one-predicate pattern).

Key grammar: x01[_<start>][_so]; 501-double-out omits every suffix — that IS the legacy
`x01` board, so all pre-0.5.0 scores keep their home. Reserved suffixes: _mo, _di.
"""
from __future__ import annotations

import builtins
import hashlib
import json
import os

_OUT_SUFFIX = {"double": "", "straight": "_so"}   # "master": "_mo" reserved
X01_STARTS = (170, 301, 501, 701)                  # the starts a board offers; each has its own lists


def board_key(start: int, out: str, double_in: bool = False) -> str:
    # Legacy home: only 501 double-out is bare "x01". Any other out (or start)
    # keeps the start in the key so 501-straight is "x01_501_so", not "x01_so".
    # Double-In never shares that board: 501 DIDO is x01_di (reserved _di).
    if int(start) == 501 and out == "double":
        key = "x01"
    else:
        key = "x01_%d" % int(start) + _OUT_SUFFIX[out]
    if double_in:
        return "x01_di" if key == "x01" else key + "_di"
    return key


def group_hash(passphrase: str) -> str:
    """Membership without a registry: the hash IS the group; the passphrase never leaves
    the rig."""
    return hashlib.sha256(passphrase.strip().lower().encode()).hexdigest()[:16]


MEMBERS_MIGRATED = "groups-members.v1"   # marker: the board groups became their residents'


def generate_passphrase(n: int = 6) -> str | None:
    """A new group's passphrase: `n` words of the BIP-39 list the 12 words use (2048 words, 11 bits each).
    None where that list is not installed (a rig without the identity libraries): the player types one."""
    try:
        from mnemonic import Mnemonic
    except ImportError:
        return None
    import secrets
    words = Mnemonic("english").wordlist
    return " ".join(secrets.choice(words) for _ in range(n))


def _members_on_board(ctx) -> list[dict]:
    """Everyone with a Player ID on this board: the residents (imported keys, household passes) AND the
    board-made IDs (Add makes one) that `residents()` leaves out because they approve nothing.
    Guests stay out: their group comes from their own phone, not from the host's board."""
    out, seen = [], set()
    for r in ctx.residents():
        if r.get("npub") and r["npub"] not in seen:
            seen.add(r["npub"])
            out.append({"name": r["name"], "npub": r["npub"]})
    for r in ctx.roster.recent(10_000) if ctx.roster is not None else []:
        n = r.get("npub")
        if n and not r.get("guest") and n not in seen:
            seen.add(n)
            out.append({"name": r["name"], "npub": n})
    return out


def migrate_memberships(ctx) -> None:
    """Once, at the first start with groups that travel with the player: every
    group this board joined becomes a membership of everyone with a Player ID here (residents and board-made IDs),
    and stays the board's group, so nothing visible changes. Logged; never runs again."""
    marker = os.path.join(ctx.out_dir, MEMBERS_MIGRATED)
    if os.path.exists(marker):
        return
    groups = ctx.groups.list()
    members = 0
    for r in _members_on_board(ctx) if groups else []:
        for g in groups:
            ctx.roster.join_group(r["name"], r["npub"], g["hash"], g.get("name") or "")
        members += 1
    with open(marker, "w") as f:
        f.write("board groups became their residents' memberships\n")
    if groups:                         # a board without groups had nothing to move: no log line
        ctx.elog("group_members_migrated", groups=len(groups), members=members)


def club_board(ctx) -> bool:
    """A club or public board, for the leaderboard's group picker: it lists only the selected
    player's groups (and the board's), never the other players'. v1 has no club flag, so the board that
    protects its settings with an admin PIN is the one."""
    a = getattr(ctx, "admins", None)
    return bool(a is not None and a.protected())


def group_choices(ctx, player: str, players: list[str]) -> dict:
    """The leaderboard's Group picker: the selected player's groups, the board's own, then
    (not on a club board) the other players' of the game; each once. `default` = the selected player's
    first, else the first listed."""
    roster = ctx.roster
    out: builtins.list[dict] = []

    def add(rows, board):
        for g in rows:
            if all(o["hash"] != g["hash"] for o in out):
                out.append({"hash": g["hash"], "name": g.get("name") or g["hash"][:6], "board": board})

    def mine(name):
        rec = ctx.identity_record(name) if name and ctx.identity is not None else None
        return roster.groups_of(name, rec["npub"]) if rec else []

    own = mine(player)
    add(own, False)
    add(ctx.groups.list(), True)
    if not club_board(ctx):
        for p in players:
            if p and p != player:
                add(mine(p), False)
    return {"groups": out, "default": (own[0]["hash"] if own else (out[0]["hash"] if out else None))}


NO_GLOBAL_TAG = "noglobal"     # a run played while its player had Global switched off; central leaves it off that board


def board_tags(rig_id: str | None, groups: list[dict],
               extra: list[str] | None = None) -> list[str]:
    """Scope tags (board/group) plus optional extras (e.g. variant:score — cricket). `groups`
    are the board's own and the seat's player's; a group named twice is tagged once."""
    tags = ["board:%s" % rig_id] if rig_id else []
    for g in groups:
        t = "group:%s" % g["hash"]
        if t not in tags:
            tags.append(t)
    for t in extra or []:
        if t and t not in tags:
            tags.append(t)
    return tags


class Groups:
    """This board's group memberships — stores ONLY the hash + a local nickname."""

    def __init__(self, out_dir: str):
        self.path = os.path.join(out_dir, "groups.json")
        self._rows = self._read()

    def _read(self) -> builtins.list:
        try:
            rows = json.loads(open(self.path).read())
        except (OSError, ValueError):
            return []
        return rows if isinstance(rows, list) else []

    def reload(self) -> None:
        """Re-read groups.json after a backup import replaced it."""
        self._rows = self._read()

    def _save(self):
        try:
            open(self.path, "w").write(json.dumps(self._rows))
        except OSError:
            pass

    def add(self, passphrase: str, name: str = "") -> dict:
        """Join (or re-label) a group. `name` is a local display label for THIS board only —
        not a player nickname and not sent to central. Re-joining with a new name renames
        the local label so a mistyped first join is recoverable without leave+rejoin drama."""
        h = group_hash(passphrase)
        row = next((r for r in self._rows if r["hash"] == h), None)
        label = (name or "").strip()
        if row is None:
            row = {"hash": h, "name": label or h[:6]}
            self._rows.append(row)
            self._save()
        elif label and label != row.get("name"):
            row["name"] = label
            self._save()
        return row

    def add_hash(self, h: str, name: str = "") -> dict | None:
        """Join a group by its hash, as another board stored it (Copy admins and settings
        to another board): the passphrase is never stored anywhere, so a copy carries the hash and
        the nickname. None for something that is not a group hash."""
        h = str(h or "").strip().lower()
        if len(h) != 16 or any(ch not in "0123456789abcdef" for ch in h):
            return None
        row = next((r for r in self._rows if r["hash"] == h), None)
        label = (name or "").strip()[:64]
        if row is None:
            row = {"hash": h, "name": label or h[:6]}
            self._rows.append(row)
            self._save()
        elif label and label != row.get("name"):
            row["name"] = label
            self._save()
        return row

    def remove(self, h: str) -> bool:
        before = len(self._rows)
        self._rows = [r for r in self._rows if r["hash"] != h]
        if len(self._rows) != before:
            self._save()
            return True
        return False

    def list(self) -> builtins.list[dict]:      # this class's own `list` would shadow the builtin here
        return builtins.list(self._rows)


X01_AVG_KEYS = ("avg", "first9", "avg_to_170")


def is_x01_darts_board(mode) -> bool:
    """The darts-to-finish boards of the X01 family (`x01`, `x01_301`, `x01_170_so`, …) —
    not Highest Finish, which ranks a checkout and has no leg to average."""
    m = str(mode or "")
    return m == "x01" or (m.startswith("x01_") and m != "x01_finish")


def x01_averages(mode, details) -> dict:
    """The averages an X01 board row shows beside its darts, out of a stored
    row's details. Only real positive numbers pass; a row from before the rig sent them
    gives {} and the board shows a dash, never a 0."""
    if not is_x01_darts_board(mode) or not isinstance(details, dict):
        return {}
    out = {}
    for k in X01_AVG_KEYS:
        v = details.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            out[k] = float(v)
    return out
