"""Local roster of known players on this board — quick-select for multiplayer setup.

Keyed by normalize_player (the same rule identity + central use, so roster names line up with key
files). Stores the npub (public) when a player has claimed/imported/scanned an ID — never the words
or nsec, never anything central. Capped so it stays a quick-pick."""
from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from typing import Any

from trainer.identity import normalize_player

_KEEP = 200          # rows kept on disk (40 before the cap was raised)
_GUEST_STALE_S = 90 * 86400   # a guest row not seen this long goes before the oldest player's


def last_no(rec: "dict | None") -> "float | None":
    """When the player of this answer last said no to sending, also when a yes followed; None when they
    never did, as far as the answer tells."""
    rec = rec or {}
    no = rec.get("ts") if rec.get("ok") is False else rec.get("no")
    return float(no) if isinstance(no, (int, float)) else None


def _private(row: dict) -> bool:
    """A row whose Stats or Global switch is off, or whose player once said no to sending their games:
    never evicted, never dropped by Remove — a privacy switch must not turn itself back on."""
    return bool(row.get("no_stats") or row.get("no_global") or (row.get("sharing") or {}).get("ok") is False
                or last_no(row.get("sharing")) is not None
                or (row.get("global") or {}).get("ok") is False)


class Roster:
    def __init__(self, out_dir: str):
        self.path = os.path.join(out_dir, "players.json")
        self._rows = self._read()
        # One npub = one visible row: name -> True for a name that is only a
        # history label now (an old name of a Player ID, trainer.bindings.is_alias). Its row stays in
        # the file (nothing is thrown away) but is never offered as a player. Wired by the server.
        self.hidden: Callable[[str], bool] = lambda name: False

    def _read(self) -> list:
        try:
            rows = json.loads(open(self.path).read())
        except (OSError, ValueError):
            return []
        return rows if isinstance(rows, list) else []

    def reload(self) -> None:
        """Re-read players.json after a backup import replaced it. A failed import must not
        call this — memory would diverge from the file the undo step just put back. Invalid
        JSON becomes an empty roster (fail closed), same as a missing file."""
        self._rows = self._read()

    def remember(self, name: str, npub: str | None = None, ts: float | None = None) -> None:
        key = normalize_player(name)
        # A player is a NAME: 3+ chars, and the legacy default "player" is reserved — anonymous
        # rows can never be identity-claimed and pollute every board.
        if not key or len(key) < 3 or key == "player":
            return
        ts = time.time() if ts is None else ts
        row = next((r for r in self._rows if r["name"] == key), None)
        if row is None:
            row = {"name": key, "npub": npub, "last_seen": ts}
            self._rows.append(row)
        else:
            row["last_seen"] = ts
            row.pop("removed", None)          # a removed name that comes back is offered again
            if npub:
                row["npub"] = npub
        self._keep_entered(row, name)
        self._evict()
        try:
            open(self.path, "w").write(json.dumps(self._rows))
        except OSError:
            pass

    def remember_guest(self, entry) -> None:
        """A confirmed guest pass (trainer.guest.GuestEntry): a row marked `guest`, which an ordinary
        remember() never turns into a local player. Whether it is locked is computed by the routes
        from the pass files, never stored here (a restored backup has rows but no passes)."""
        key = normalize_player(entry.display)
        ts = time.time()
        # a players.json row: name, npub, the guest fields, last_seen
        row: dict[str, Any] | None = next((r for r in self._rows if r["name"] == key), None)
        if row is None:
            row = {"name": key}
            self._rows.append(row)
        row.pop("removed", None)              # back with a new pass
        row.update(npub=entry.parent_npub, guest=True, grant_id=entry.grant_id, exp=entry.exp, last_seen=ts)
        self._keep_entered(row, entry.display)
        self._evict()
        try:
            open(self.path, "w").write(json.dumps(self._rows))
        except OSError:
            pass

    def remember_household(self, entry) -> None:
        """A household pass a resident approved: the member's own row, marked
        `household`. Not a guest row — a member is a player of this board; whether the pass is still
        live is computed by the routes from the pass files, never stored here."""
        key = normalize_player(entry.display)
        row: dict[str, Any] | None = next((r for r in self._rows if r["name"] == key), None)
        if row is None:
            row = {"name": key}
            self._rows.append(row)
        for k in ("guest", "exp", "removed"):
            row.pop(k, None)
        row.update(npub=entry.parent_npub, household=True, grant_id=entry.grant_id, last_seen=time.time())
        self._keep_entered(row, entry.display)
        self._evict()
        try:
            open(self.path, "w").write(json.dumps(self._rows))
        except OSError:
            pass

    def rename(self, old: str, new: str) -> bool:
        """A player with an ID changed their board name (trainer.bindings: the old name stays theirs
        as an alias): their row, with its settings (color, checkout, Stats, Global, the ID answers),
        goes under the new name. False when there was no row for the old name."""
        o, n = normalize_player(old), normalize_player(new)
        row = next((r for r in self._rows if r["name"] == o), None)
        if row is None:
            return False
        # How the name is SHOWN ("ann" → "Ann" sticks; never auto-capitalize): kept beside
        # the key only when it differs from it. A change of
        # capitals is the same name — same row, key, stats and binding. A rename to another name
        # keeps the entered capitals of the new name.
        shown = (new or "").strip()
        if shown and shown != n:
            row["display"] = shown
        else:
            row.pop("display", None)
        if o != n:
            self._rows = [r for r in self._rows if r["name"] != n]     # a stale row under the new name
        row["name"] = n
        row["last_seen"] = time.time()
        self._rows.sort(key=lambda r: r["last_seen"], reverse=True)
        self._save()
        return True

    def clear_pass(self, name: str) -> bool:
        """The name was freed from the pass that came with it: its row is a
        player's again — the guest / household marks and the pass's npub go; the settings stay."""
        key = normalize_player(name or "")
        row = next((r for r in self._rows if r["name"] == key), None)
        if row is None:
            return False
        for k in ("guest", "household", "grant_id", "exp"):
            row.pop(k, None)
        row["npub"] = None
        self._save()
        return True

    def guest_row(self, name: str) -> dict | None:
        key = normalize_player(name or "")
        return next((r for r in self._rows if r["name"] == key and r.get("guest")), None)

    def is_local(self, name: str) -> bool:
        """A local (non-guest) player of this board under that name."""
        key = normalize_player(name or "")
        return any(r["name"] == key and not r.get("guest") and not r.get("removed") for r in self._rows)

    def remove(self, name: str) -> bool:
        """Drop a player from this board's quick-pick roster. Normalized-name match; persisted;
        never central. False if there was nothing to remove. A row with its Stats or Global switch
        off, or with the player's groups, is only hidden (`removed`), kept: the name
        may come back. A yes that came after a no is forgotten, the time of the no is not: games
        played before it stay here."""
        key = normalize_player(name)
        row = next((r for r in self._rows if r["name"] == key and not r.get("removed")), None)
        if row is None:
            return False
        if _private(row) or row.get("groups"):     # a privacy switch, or a player's groups
            row["removed"] = True
            said = row.get("sharing") or {}
            if said.get("ok") and last_no(said) is not None:
                row["sharing"] = {**said, "ok": None, "ts": last_no(said)}
        else:
            self._rows = [r for r in self._rows if r["name"] != key]
        self._save()
        return True

    def _evict(self) -> None:
        """Newest first, then cap at _KEEP: rows without an npub go first, then guests not seen
        for 90 days, then the oldest; a row with a privacy switch off is never evicted."""
        self._rows.sort(key=lambda r: r.get("last_seen") or 0, reverse=True)
        over = len(self._rows) - _KEEP
        if over <= 0:
            return
        stale = time.time() - _GUEST_STALE_S
        others = [r for r in self._rows if not _private(r)]
        order = ([r for r in reversed(others) if not r.get("npub")]
                 + [r for r in reversed(others) if r.get("npub") and r.get("guest")
                    and (r.get("last_seen") or 0) < stale]
                 + list(reversed(others)))
        drop: set[int] = set()
        for r in order:
            if len(drop) >= over:
                break
            drop.add(id(r))
        self._rows = [r for r in self._rows if id(r) not in drop]

    def set_color(self, name: str, color: "str | None") -> bool:
        """Pick (or clear, color=None) this player's LED/scoreboard color.
        Same name rule as remember(); creates the row so a color picked in setup works before
        the player's first game. Stored lowercase; hex validation is the route's job."""
        key = normalize_player(name)
        if not key or len(key) < 3 or key == "player":
            return False
        row = next((r for r in self._rows if r["name"] == key), None)
        if row is None:
            row = {"name": key, "npub": None, "last_seen": time.time()}
            self._rows.append(row)
            self._evict()
        self._keep_entered(row, name)
        if color is None:
            row.pop("color", None)
        else:
            row["color"] = color.lower()
        try:
            open(self.path, "w").write(json.dumps(self._rows))
        except OSError:
            pass
        return True

    def set_global(self, name: str, show: bool, *, npub: "str | None" = None, wording: int = 0,
                   ts: float = 0.0, to: str = "") -> bool:
        """The player's answer "show my scores on Global", for the Player ID the name has now. It
        covers games played from then on: past scores stay where they are. False for a name the
        list never keeps. `no_global` says the no to a version that knows only the switch."""
        row = self._row_for(name)
        if row is None:
            return False
        row["global"] = {"ok": bool(show), "npub": npub, "ts": ts, "v": wording, **({"to": to} if to else {})}
        if show:
            row.pop("no_global", None)
        else:
            row["no_global"] = True
        self._save()
        return True

    def global_answer(self, name: "str | None") -> "dict | None":
        """The answer on this name's row, whoever gave it; None when nobody was asked. A switch
        turned off before there was a question is a no."""
        row = next((r for r in self._rows if r["name"] == normalize_player(name or "")), None) or {}
        rec = row.get("global")
        if isinstance(rec, dict):
            return self._newest("global", rec.get("npub")) or dict(rec)
        return {"ok": False} if row.get("no_global") else None

    def set_stats(self, name: str, enabled: bool) -> bool:
        """This player's switch for recording Stats. On is the default and stores nothing;
        off stores no_stats=True. Same name rule as set_global(); creates the row so the switch
        works before the player's first game."""
        key = normalize_player(name)
        if not key or len(key) < 3 or key == "player":
            return False
        row = next((r for r in self._rows if r["name"] == key), None)
        if row is None:
            row = {"name": key, "npub": None, "last_seen": time.time()}
            self._rows.append(row)
            self._evict()
        if enabled:
            row.pop("no_stats", None)
        else:
            row["no_stats"] = True
        try:
            open(self.path, "w").write(json.dumps(self._rows))
        except OSError:
            pass
        return True

    def records_stats(self, name: "str | None") -> bool:
        """False only for a listed player who switched Stats off."""
        if not name:
            return True
        row = next((r for r in self._rows if r["name"] == normalize_player(name)), None)
        return not (row or {}).get("no_stats")

    # --- may this player's games leave the board (trainer.send_consent) ----------------------------
    def set_sharing(self, name: str, ok: bool, *, npub: "str | None", wording: int, ts: float,
                    to: str = "") -> bool:
        """The player's answer, for the Player ID the name has now and the server `to` the question
        named, with the time of their last no. False for a name the list never keeps."""
        row = self._row_for(name)
        if row is None:
            return False
        old = row.get("sharing") or {}
        no = last_no(self.sharing_of(npub) or (old if old.get("npub") == npub else None))
        row["sharing"] = {"ok": bool(ok), "npub": npub, "ts": ts, "v": wording, **({"no": no} if ok else {}),
                          **({"to": to} if to else {})}
        self._keep_entered(row, name)
        self._save()
        return True

    def sharing(self, name: "str | None") -> "dict | None":
        """The answer on this name's row, whoever gave it; None when nobody was asked."""
        row = next((r for r in self._rows if r["name"] == normalize_player(name or "")), None) or {}
        rec = row.get("sharing")
        return (self.sharing_of(rec.get("npub")) or dict(rec)) if isinstance(rec, dict) else None

    def sharing_of(self, npub: "str | None") -> "dict | None":
        """The newest answer the holder of this Player ID gave here, under any name."""
        return self._newest("sharing", npub)

    def _newest(self, question: str, npub: "str | None") -> "dict | None":
        """A player whose ID stands under two names here is one person: the newest answer counts."""
        found = [r[question] for r in self._rows
                 if npub and isinstance(r.get(question), dict) and r[question].get("npub") == npub]
        return dict(max(found, key=lambda rec: rec.get("ts") or 0)) if found else None

    def name_server(self, host: str) -> None:
        """Answers from before they said which server they were for were given for the one set now."""
        old = [r[q] for r in self._rows for q in ("sharing", "global")
               if isinstance(r.get(q), dict) and "to" not in r[q]]
        if host and old:
            for rec in old:
                rec["to"] = host
            self._save()

    def every_row(self) -> list[dict]:
        """Every row on disk, hidden and removed ones too."""
        return list(self._rows)

    def _row_for(self, name: str) -> "dict | None":
        """The player's row, made when missing (the name rule of set_color); None for a name the
        roster never keeps."""
        key = normalize_player(name)
        if not key or len(key) < 3 or key == "player":
            return None
        row = next((r for r in self._rows if r["name"] == key), None)
        if row is None:
            row = {"name": key, "npub": None, "last_seen": time.time()}
            self._rows.append(row)
            self._evict()
        return row

    def _save(self) -> None:
        try:
            open(self.path, "w").write(json.dumps(self._rows))
        except OSError:
            pass

    def set_id_nudge_until(self, name: str, until: float) -> bool:
        """"Not now" on the result screen's Save-your-ID card: no card for this
        player on this board until `until`, whichever tablet shows the result."""
        row = self._row_for(name)
        if row is None:
            return False
        row["id_nudge_until"] = float(until)
        self._save()
        return True

    def set_words_checked(self, name: str) -> bool:
        """The player answered "Do you still have your 12 words on paper?": it is
        not asked again on this board."""
        row = self._row_for(name)
        if row is None:
            return False
        row["words_checked"] = True
        self._save()
        return True

    def id_nudges(self, name: "str | None") -> dict:
        """{"until": float | None, "words_checked": bool} for this player on this board."""
        row = next((r for r in self._rows if r["name"] == normalize_player(name or "")), None) or {}
        until = row.get("id_nudge_until")
        return {"until": float(until) if isinstance(until, (int, float)) else None,
                "words_checked": bool(row.get("words_checked"))}

    _SETTINGS = ("checkout", "correction", "color", "no_stats", "no_global")

    def settings(self, name: "str | None", npub: "str | None" = None) -> dict:
        """The player's own settings, for the Player ID screen's "My
        settings": only the keys that are set, and the groups of `npub`."""
        row = next((r for r in self._rows if r["name"] == normalize_player(name or "")), None) or {}
        out = {k: row[k] for k in self._SETTINGS if k in row}
        groups = self.groups_of(name, npub)
        if groups:
            out["groups"] = groups
        return out

    # --- groups travel with the player -------------------------------------------------------
    # A membership is {hash, name, npub} on the player's row: it belongs to the npub it was made for, so a
    # name that later belongs to another ID (Free this name, other words) inherits nothing. The hash is
    # the passphrase's fingerprint (trainer.boards.group_hash); the passphrase is never stored.

    def groups_of(self, name: "str | None", npub: "str | None") -> list[dict]:
        """[{hash, name}] of `name`'s row made for `npub`; [] without an npub."""
        if not npub:
            return []
        row = next((r for r in self._rows if r["name"] == normalize_player(name or "")), None) or {}
        return [{"hash": g["hash"], "name": g.get("name") or g["hash"][:6]}
                for g in row.get("groups") or [] if isinstance(g, dict) and g.get("npub") == npub]

    def join_group(self, name: str, npub: str, h: str, label: str = "") -> bool:
        """`npub` (playing as `name`) is a member of group `h`; a second join renames the label."""
        row = self._row_for(name)
        if row is None or not npub or not h:
            return False
        label = (label or "").strip()[:64]
        rows = row.setdefault("groups", [])
        g = next((g for g in rows if g.get("hash") == h and g.get("npub") == npub), None)
        if g is None:
            rows.append({"hash": h, "name": label or h[:6], "npub": npub})
        elif label:
            g["name"] = label
        self._save()
        return True

    def leave_group(self, name: str, npub: str, h: str) -> bool:
        key = normalize_player(name or "")
        row = next((r for r in self._rows if r["name"] == key), None)
        if row is None or not row.get("groups"):
            return False
        before = len(row["groups"])
        row["groups"] = [g for g in row["groups"] if not (g.get("hash") == h and g.get("npub") == npub)]
        if not row["groups"]:
            row.pop("groups")
        self._save()
        return len(row.get("groups") or []) != before

    def color(self, name: str) -> "str | None":
        row = next((r for r in self._rows if r["name"] == normalize_player(name)), None)
        return row.get("color") if row else None

    _CHECKOUT_STYLES = frozenset({"d20", "d16", "aggressive"})

    def set_checkout(self, name: str, style: "str | None") -> bool:
        """Pick (or clear, style=None) this player's checkout style.
        Same name rule as set_color(); creates the row so a pick in setup works before
        the first game. Stored lowercase; unknown values are refused (caller 422s)."""
        key = normalize_player(name)
        if not key or len(key) < 3 or key == "player":
            return False
        if style is not None:
            style = style.strip().lower()
            if style not in self._CHECKOUT_STYLES:
                return False
        row = next((r for r in self._rows if r["name"] == key), None)
        if row is None:
            row = {"name": key, "npub": None, "last_seen": time.time()}
            self._rows.append(row)
            self._evict()
        if style is None:
            row.pop("checkout", None)
        else:
            row["checkout"] = style
        try:
            open(self.path, "w").write(json.dumps(self._rows))
        except OSError:
            pass
        return True

    _CORR_STYLES = frozenset({"tap", "crosshair"})
    _CORR_CONFIRMS = frozenset({"timeout", "button"})

    def set_correction(self, name: str, style: "str | None", confirm: "str | None") -> bool:
        """This player's correction style: tap or crosshair, and
        how a crosshair edit is confirmed. Both None clears it (the tablet's value applies again).
        Unknown values are refused (the route 422s); same name rule as set_color()."""
        row = self._row_for(name)
        if row is None:
            return False
        if style is None and confirm is None:
            row.pop("correction", None)
        else:
            st = str(style or "").strip().lower()
            cf = str(confirm or "").strip().lower()
            if st not in self._CORR_STYLES or cf not in self._CORR_CONFIRMS:
                return False
            row["correction"] = {"style": st, "confirm": cf}
        self._save()
        return True

    def checkout_style(self, name: str | None) -> str:
        """The thrower's style, or d20 when unset / unknown / no name."""
        if not name:
            return "d20"
        row = next((r for r in self._rows if r["name"] == normalize_player(name)), None)
        s = (row or {}).get("checkout") or "d20"
        return s if s in self._CHECKOUT_STYLES else "d20"

    def stamp_game(self, game, thrower: str | None) -> str:
        """Live lookup: write checkout_style onto the game (and the active sub-game)."""
        style = self.checkout_style(thrower)
        if game is None:
            return style
        game.checkout_style = style
        games, cur = getattr(game, "games", None), getattr(game, "cur", None)
        # TeamGame: 4 seats / 2 sides — map seat → side via cur % len(games).
        if isinstance(games, (list, tuple)) and games and isinstance(cur, int):
            games[cur % len(games)].checkout_style = style
        return style

    def on_roster(self, name: "str | None") -> bool:
        """True when this board already lists the name (lookup is case-insensitive)."""
        key = normalize_player(name or "")
        return bool(key) and any(r["name"] == key for r in self._rows)

    def display(self, name: "str | None") -> str:
        """How this name is shown on the board's screens: the entered capitals when they were
        kept, else the stored (normalised) form. Lookup stays case-insensitive."""
        key = normalize_player(name or "")
        row = next((r for r in self._rows if r["name"] == key), None)
        return (row or {}).get("display") or key

    @staticmethod
    def _keep_entered(row: dict, entered: "str | None") -> None:
        """Keep the player's own capitals beside the lowercase key. A later
        remember of the key form must not wipe them: game-start often re-sends the stored name."""
        shown = (entered or "").strip()
        key = row.get("name") or ""
        if shown and shown != key:
            row["display"] = shown

    @staticmethod
    def shown(rows: list[dict]) -> list[dict]:
        """Rows for a screen: `name` is how the name is shown (the server normalises any name it is
        sent, so the screens may send it back as shown)."""
        # a player's groups stay off the list: /roster reaches the hosted page, and a group's
        # fingerprint is what tags a game for it; the Player ID screen reads them from /identity/status.
        # The stored answers about sending games and about Global stay too: the routes put a word there.
        rows = [{k: v for k, v in r.items()
                 if k != "groups" and not (k in ("sharing", "global") and isinstance(v, dict))} for r in rows]
        return [({**{k: v for k, v in r.items() if k != "display"}, "name": r["display"]}
                 if r.get("display") else r) for r in rows]

    def listed(self, limit: int = 20) -> list[dict]:
        """The rows a screen offers as players: recent(), without an npub's old names (one npub,
        one row."""
        return [r for r in self.recent(10_000) if not self.hidden(r["name"])][:limit]

    def recent(self, limit: int = 20) -> list[dict]:
        # legacy short/reserved rows stay in the file (nothing-lost) but stop being offered
        rows = [r for r in self._rows if len(r["name"]) >= 3 and r["name"] != "player" and not r.get("removed")]
        return rows[:limit]


def keep_newer_answers(incoming: str, current: str) -> None:
    """A restored players.json never undoes an answer given on this board since the backup was
    written: for each player and each question the newer answer stays, also when the player has
    another name here now."""
    def rows(path: str) -> list[dict]:
        try:
            with open(path) as f:
                got = json.load(f)
        except (OSError, ValueError):
            return []
        return [r for r in got if isinstance(r, dict)] if isinstance(got, list) else []

    def when(row: dict, question: str) -> float:
        rec = row.get(question)
        ts = rec.get("ts") if isinstance(rec, dict) else None
        return float(ts) if isinstance(ts, (int, float)) else -1.0

    def whose(row: dict, question: str) -> str | None:
        rec = row.get(question)
        return rec.get("npub") if isinstance(rec, dict) else None

    restored, here = rows(incoming), rows(current)
    for row in restored:
        for question in ("sharing", "global"):
            npub = whose(row, question)
            same = [r for r in here if r.get("name") == row.get("name") or (npub and whose(r, question) == npub)]
            now = max(same, key=lambda r: when(r, question), default={})
            if when(now, question) > when(row, question):
                row[question] = now[question]
                if question == "global":
                    row.pop("no_global", None)
                    if now.get("no_global"):
                        row["no_global"] = True
    if restored:
        with open(incoming, "w") as f:
            json.dump(restored, f)
