"""Who a name on this board belongs to: one Player ID = one name, bound both ways.

A name that ever stood for an npub on this board (a key file, a guest or household pass, a key that
was removed, a name a player renamed away from) stays bound to that npub here, for good: no other
npub and no plain local player takes it, and that npub arriving again by any route gets it back.
"Remove my ID" deletes only the secret key; the binding stays (a tombstone, never deleted), so a
removed key is a pause, not a break.

Each npub has ONE current name (`primary`) and any number of older names (`alias_of` the current
one). A rename moves the current name and keeps the old one as an alias: `stats.db` keeps its rows
as written, and one resolver (`canonical`, `aliases`) lets the board's readers file them under the
current name ("Renaming is an
alias, not a migration").

What is LIVE (a key file, a live pass) is decided elsewhere (TrainerContext.player_state); this file
only says whose a name is. It holds public data only (names, npubs, times) and is in every backup
(trainer.backup), like players.json.

File: <data dir>/bindings.json, written atomically.

    {"v": 1,
     "names": {"<normalised name>": {"npub": "npub1…", "name": "As shown", "since": <unix s>,
                                     "how": "key" | "board" | "guest" | "household" | "recovered" | "rename",
                                     "alias_of": null | "<normalised current name>"}},
     "retired": [{"name": "<normalised>", "npub": "npub1…", "display": "As shown", "since": <unix s>,
                  "how": …, "retired_ts": <unix s>, "why": "freed" | "same_person" | "words"}],
     "backed_up": {"npub1…": <unix s>},
     "kept_here": {"npub1…": <unix s>},
     "left_board": {"npub1…": {"ts": <unix s>, "why": "words_shown" | "key_backup" | "removed"}},
     "open": {"<normalised name>": <unix s>},
     "done": {"recovered_v1": <unix s>, "minted_v1": <unix s>}}

`since` is when that name took effect for that npub on this board (the `name_ts` an upload carries).
`how: "board"` marks a key the board made itself when the player was added (trainer.board_ids,
every player gets an ID); `backed_up` says its player confirmed the 12 words
are written down. An OPEN name is one whose history carries a Player ID the board could not bind
to it (several npubs: recovery left it ambiguous): the board never makes it an ID by itself
(fail closed). A RETIRED binding ("Free this name"; or a board-made key whose
name went to the same person's own ID) is kept, never deleted: the name is free again, the old npub's
history stays reachable, and that npub coming back is not given the name automatically.

NEVER LEFT THE BOARD: a board-made key whose 12 words were never shown, that no
key backup ever held and that was never removed has no other owner. `kept_here` says the board made
it and has watched every way out since (set only by trainer.board_ids at the moment it makes the
key); `left_board` says one of them happened (`words_shown`, `key_backup`, `removed`). Both are
npub and public, so they travel in every plain backup. ABSENT MEANS LEFT: a board-made binding with
no `kept_here` (made before this record, or rebuilt from a restored key file) is never treated as
never-left. On a restore without its key, a never-left ID is continued: the board makes a new
board-made ID for the same name and the old npub's names move to it (`continue_as`; the old binding
is retired as `continued`, kept), so locally it is the same player; central keys by npub and splits.
"""
from __future__ import annotations

import json
import os
import threading
import time

from trainer.identity import normalize_player

FILE = "bindings.json"
HOWS = ("key", "board", "guest", "household", "recovered", "rename")


class BindingError(ValueError):
    """`code`: name_bound (the name is another npub's) or npub_bound (the npub already has another
    name here — the caller should have used it)."""

    def __init__(self, code: str, name: str | None = None):
        super().__init__(code)
        self.code = code
        self.name = name


class Bindings:
    def __init__(self, out_dir: str):
        self.path = os.path.join(out_dir, FILE)
        self._lock = threading.RLock()
        self._names: dict[str, dict] = {}
        self._done: dict[str, float] = {}
        self._retired: list[dict] = []
        self._backed_up: dict[str, float] = {}
        self._open: dict[str, float] = {}
        self._kept: dict[str, float] = {}
        self._left: dict[str, dict] = {}
        self.load()

    # ── file ──────────────────────────────────────────────────────────────────────────────────
    def load(self) -> None:
        """Read the file (again: a backup import replaced it). A file that cannot be read is kept
        aside, never overwritten: the board's own records (key files, passes, stats.db) rebuild
        what they can at the next start, and nothing is lost."""
        try:
            with open(self.path) as f:
                raw = json.load(f)
        except FileNotFoundError:
            raw = {}
        except (OSError, ValueError):
            try:
                os.replace(self.path, "%s.unreadable-%d" % (self.path, int(time.time())))
            except OSError:
                pass
            raw = {}
        names = raw.get("names") if isinstance(raw, dict) else None
        done = raw.get("done") if isinstance(raw, dict) else None
        retired = raw.get("retired") if isinstance(raw, dict) else None
        backed = raw.get("backed_up") if isinstance(raw, dict) else None
        opened = raw.get("open") if isinstance(raw, dict) else None
        kept = raw.get("kept_here") if isinstance(raw, dict) else None
        left = raw.get("left_board") if isinstance(raw, dict) else None
        clean: dict[str, dict] = {}
        for k, v in (names or {}).items() if isinstance(names, dict) else ():
            if isinstance(k, str) and isinstance(v, dict) and isinstance(v.get("npub"), str) \
                    and v["npub"].startswith("npub1"):
                clean[normalize_player(k)] = {
                    "npub": v["npub"], "name": str(v.get("name") or k),
                    "since": float(v["since"]) if isinstance(v.get("since"), (int, float)) else None,
                    "how": v.get("how") if v.get("how") in HOWS else "key",
                    "alias_of": normalize_player(v["alias_of"]) if isinstance(v.get("alias_of"), str) else None}
        with self._lock:
            self._names = clean
            self._done = {k: float(t) for k, t in (done or {}).items()
                          if isinstance(k, str) and isinstance(t, (int, float))} if isinstance(done, dict) else {}
            self._retired = [c for c in (_clean_retired(r) for r in (retired if isinstance(retired, list) else []))
                             if c is not None]
            self._backed_up = {k: float(t) for k, t in (backed or {}).items()
                               if isinstance(k, str) and k.startswith("npub1") and isinstance(t, (int, float))} \
                if isinstance(backed, dict) else {}
            self._open = {normalize_player(k): float(t) for k, t in (opened or {}).items()
                          if isinstance(k, str) and isinstance(t, (int, float))} if isinstance(opened, dict) else {}
            self._kept = {k: float(t) for k, t in (kept or {}).items()
                          if isinstance(k, str) and k.startswith("npub1") and isinstance(t, (int, float))} \
                if isinstance(kept, dict) else {}
            self._left = _clean_left(left)
            self._repair()

    def reload(self) -> None:
        """A backup import replaced (merged) the file: read it again."""
        self.load()

    def _repair(self) -> None:
        """One current name per npub, and every alias points at it (a hand-edited or merged file)."""
        prim: dict[str, str] = {}
        for k, v in sorted(self._names.items(), key=lambda kv: -(kv[1]["since"] or 0)):
            if v["alias_of"] is None and v["npub"] not in prim:
                prim[v["npub"]] = k
        for k, v in self._names.items():
            p = prim.get(v["npub"])
            if p is None:
                prim[v["npub"]] = p = k
            v["alias_of"] = None if k == p else p

    def _save(self) -> None:
        body = {"v": 1, "names": self._names, "done": self._done, "retired": self._retired,
                "backed_up": self._backed_up, "open": self._open, "kept_here": self._kept,
                "left_board": self._left}
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(body, f, indent=1, sort_keys=True)
        os.replace(tmp, self.path)

    # ── reading ───────────────────────────────────────────────────────────────────────────────
    def npub_of(self, name: str | None) -> str | None:
        """The npub this name is bound to (as its current name or an old one), or None."""
        with self._lock:
            e = self._names.get(normalize_player(name or ""))
            return e["npub"] if e else None

    def name_of(self, npub: str | None) -> str | None:
        """The npub's current name here (normalised), or None."""
        if not npub:
            return None
        with self._lock:
            return next((k for k, v in self._names.items() if v["npub"] == npub and v["alias_of"] is None), None)

    def display_of(self, npub: str | None) -> str | None:
        """The npub's current name as it is shown, or None."""
        with self._lock:
            k = self.name_of(npub)
            return self._names[k]["name"] if k else None

    def first_since(self, npub: str | None) -> float | None:
        """When this npub first took a name here: the minimum `since` over every name of it (an old
        name keeps its own, older stamp), or None when none is stamped. The owner rule ranks by it
        (trainer.admins.pick_owner)."""
        with self._lock:
            vals = [v["since"] for v in self._names.values() if v["npub"] == npub and v["since"] is not None]
            return min(vals) if vals else None

    def names_of(self, npub: str) -> list[str]:
        """Every name of this npub here: the current one first, then the old ones."""
        with self._lock:
            cur = self.name_of(npub)
            old = sorted(k for k, v in self._names.items() if v["npub"] == npub and k != cur)
            return ([cur] if cur else []) + old

    def is_alias(self, name: str | None) -> bool:
        with self._lock:
            e = self._names.get(normalize_player(name or ""))
            return bool(e and e["alias_of"])

    def canonical(self, name: str | None) -> str:
        """The name the board files this name's history under: an old name's current one, else the
        name itself (normalised)."""
        n = normalize_player(name or "")
        with self._lock:
            e = self._names.get(n)
            return e["alias_of"] if e and e["alias_of"] else n

    def aliases(self) -> dict[str, str]:
        """Every old name -> its npub's current name (both normalised). Empty when nobody renamed."""
        with self._lock:
            return {k: v["alias_of"] for k, v in self._names.items() if v["alias_of"]}

    def since(self, name: str | None) -> float | None:
        """When this name took effect for its npub on this board (unix seconds), or None."""
        with self._lock:
            e = self._names.get(normalize_player(name or ""))
            return e["since"] if e else None

    def npubs(self) -> dict[str, str]:
        """Every bound name (normalised, current and old) -> its npub."""
        with self._lock:
            return {k: v["npub"] for k, v in self._names.items()}

    def made_here(self, npub: str | None) -> bool:
        """This npub's key was made by this board when its player was added (how "board")."""
        with self._lock:
            return bool(npub) and any(v["npub"] == npub and v["how"] == "board" for v in self._names.values())

    def backed_up(self, npub: str | None) -> bool:
        with self._lock:
            return bool(npub) and npub in self._backed_up

    def mark_backed_up(self, npub: str, ts: float | None = None) -> None:
        with self._lock:
            self._backed_up[npub] = time.time() if ts is None else float(ts)
            self._save()

    # ── never left the board  ────────────────────────────────────────────
    def keep_here(self, npub: str, ts: float | None = None) -> None:
        """The board just made this key itself: every way it could leave is watched from now on."""
        with self._lock:
            if npub not in self._kept:
                self._kept[npub] = time.time() if ts is None else float(ts)
                self._save()

    def mark_left(self, npub: str | None, why: str, ts: float | None = None) -> bool:
        """This key left the board, or may have (`why`: words_shown, key_backup, removed). Kept for
        good; the first reason stays. Returns True when it was new."""
        if npub is None or not npub.startswith("npub1"):
            return False
        with self._lock:
            if npub in self._left:
                return False
            self._left[npub] = {"ts": time.time() if ts is None else float(ts), "why": str(why)}
            self._save()
            return True

    def unmark_left(self, npub: str | None, why: str) -> bool:
        """Drop a left mark this board just wrote, and only when the reason still matches.
        A key that had already left for another reason stays marked."""
        if not npub:
            return False
        with self._lock:
            row = self._left.get(npub)
            if row is None or row.get("why") != why:
                return False
            del self._left[npub]
            self._save()
            return True

    def left_board(self, npub: str | None) -> str | None:
        """Why this key counts as having left the board, or None when it never did. A key the board
        did not make, or made before this record, has no `kept_here`: "unknown" (fail closed)."""
        with self._lock:
            if not npub:
                return None
            if npub in self._left:
                return self._left[npub]["why"]
            if npub in self._backed_up:
                return "backed_up"
            if npub not in self._kept:
                return "unknown"
            return None

    def never_left(self, npub: str | None) -> bool:
        """A board-made key with no other owner: made here with the record, and nothing ever let it
        out (no words shown, no key backup, not removed, not backed up)."""
        with self._lock:
            return bool(npub) and self.made_here(npub) and self.left_board(npub) is None

    def continue_as(self, old: str, new: str, ts: float | None = None) -> str:
        """A never-left key is gone (a restore without its key): every name of `old` moves to `new`,
        alias structure and all, so locally it is the same player. Each old binding is retired as
        `continued` (kept; never "freed", so no "(previous ID)"). `new` is kept_here. Returns the
        current name (normalised)."""
        if not (new or "").startswith("npub1") or new == old:
            raise BindingError("bad_binding")
        now = time.time() if ts is None else float(ts)
        with self._lock:
            mine = [k for k, v in self._names.items() if v["npub"] == old]
            if not mine:
                raise BindingError("not_bound")
            if any(v["npub"] == new for v in self._names.values()):
                raise BindingError("npub_bound", self.name_of(new))
            for k in mine:
                v = self._names[k]
                self._retired.append({"name": k, "npub": old, "display": v["name"], "since": v["since"],
                                      "how": v["how"], "retired_ts": now, "why": "continued"})
                self._names[k] = {**v, "npub": new, "since": now}
            self._kept[new] = now
            self._save()
            return self.name_of(new) or mine[0]

    def is_open(self, name: str | None) -> bool:
        with self._lock:
            return normalize_player(name or "") in self._open

    def open_names(self) -> list[str]:
        with self._lock:
            return sorted(self._open)

    def mark_open(self, names, ts: float | None = None) -> None:
        """These names' history carries a Player ID the board could not bind: never mint for them."""
        now = time.time() if ts is None else float(ts)
        with self._lock:
            new = {normalize_player(n) for n in names if n} - set(self._open)
            if not new:
                return
            for n in new:
                self._open[n] = now
            self._save()

    def retired(self) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._retired]

    def is_retired(self, name: str | None, npub: str | None) -> bool:
        """This name was taken from this npub here (freed, or given to the same person's own ID): the
        board's records must never bind the two again by themselves."""
        n = normalize_player(name or "")
        with self._lock:
            return any(r["name"] == n and r["npub"] == npub for r in self._retired)

    def retired_name_of(self, npub: str | None) -> str | None:
        """The name (as shown) most recently taken from this npub here, or None."""
        with self._lock:
            rs = [r for r in self._retired if r["npub"] == npub]
            return max(rs, key=lambda r: r["retired_ts"])["display"] if rs else None

    def previous_ids(self) -> dict[str, list[dict]]:
        """Every name freed here ("Free this name"; local stats follow the
        ID) -> its previous IDs, oldest first: [{"npub", "until" (when the name was freed from it),
        "label" ("<name> (previous ID)", or "(previous ID 1)", "(previous ID 2)"… when freed more than
        once)}]. Only `freed`: a name given to the same person's own ID ("same_person", "words") keeps
        its games, it is the same person. Empty when no name was ever freed."""
        with self._lock:
            recs = sorted((dict(r) for r in self._retired if r["why"] == "freed"), key=lambda r: r["retired_ts"])
        by_name: dict[str, list[dict]] = {}
        for r in recs:
            by_name.setdefault(r["name"], []).append(r)
        return {n: [{"npub": r["npub"], "until": r["retired_ts"],
                     "label": "%s (previous ID%s)" % (r["display"] or n, "" if len(rs) == 1 else " %d" % (i + 1))}
                    for i, r in enumerate(rs)]
                for n, rs in by_name.items()}

    def done(self, step: str) -> bool:
        with self._lock:
            return step in self._done

    def mark_done(self, step: str, ts: float | None = None) -> None:
        with self._lock:
            self._done[step] = time.time() if ts is None else float(ts)
            self._save()

    # ── writing ───────────────────────────────────────────────────────────────────────────────
    def bind(self, name: str, npub: str, how: str, ts: float | None = None, *, alias_ok: bool = False,
             display: str | None = None) -> str:
        """Bind `name` to `npub`; returns the npub's current name (normalised).

        The same binding again changes nothing. A name bound to another npub raises name_bound. An
        npub that already has another current name raises npub_bound (carrying that name) — unless
        `alias_ok`, which files `name` as an old name of it (rebuilding bindings from the board's own
        records, where one npub may already sit under two names)."""
        n = normalize_player(name or "")
        if not n or not (npub or "").startswith("npub1"):
            raise BindingError("bad_binding")
        how = how if how in HOWS else "key"
        with self._lock:
            e = self._names.get(n)
            if e is not None:
                if e["npub"] != npub:
                    raise BindingError("name_bound", e["alias_of"] or n)
                return e["alias_of"] or n
            cur = self.name_of(npub)
            if cur is not None and not alias_ok:
                raise BindingError("npub_bound", cur)
            self._names[n] = {"npub": npub, "name": (display or name).strip(), "how": how,
                              "since": time.time() if ts is None else float(ts), "alias_of": cur}
            self._save()
            return cur or n

    def retire(self, name: str, why: str, ts: float | None = None) -> dict:
        """Free `name`: its binding moves to `retired` (kept, never deleted) and the name is nobody's.
        The npub's other names stay its own (one of them becomes its current name). Returns the
        retired record; raises BindingError("not_bound") for a name bound to nobody."""
        n = normalize_player(name or "")
        with self._lock:
            e = self._names.pop(n, None)
            if e is None:
                raise BindingError("not_bound")
            rec = {"name": n, "npub": e["npub"], "display": e["name"], "since": e["since"], "how": e["how"],
                   "retired_ts": time.time() if ts is None else float(ts), "why": str(why)}
            self._retired.append(rec)
            for v in self._names.values():
                if v["alias_of"] == n:
                    v["alias_of"] = None
            self._repair()
            self._save()
            return dict(rec)

    def rename(self, npub: str, new_name: str, ts: float | None = None) -> str:
        """Make `new_name` the npub's current name; every older name becomes its alias. The new name
        must be free on this board (or already one of this npub's names). Returns it, normalised."""
        n = normalize_player(new_name or "")
        if not n:
            raise BindingError("bad_binding")
        with self._lock:
            e = self._names.get(n)
            if e is not None and e["npub"] != npub:
                raise BindingError("name_bound", e["alias_of"] or n)
            now = time.time() if ts is None else float(ts)
            if e is None:
                self._names[n] = {"npub": npub, "name": new_name.strip(), "how": "rename", "since": now,
                                  "alias_of": None}
            else:
                e.update(alias_of=None, since=now, name=new_name.strip())
            for k, v in self._names.items():
                if v["npub"] == npub and k != n:
                    v["alias_of"] = n
            self._save()
            return n


def check_file(raw) -> bool:
    """The shape a backup's bindings.json must have: names -> {npub, …}; public data only."""
    if not isinstance(raw, dict) or not isinstance(raw.get("names", {}), dict):
        return False
    if "nsec1" in json.dumps(raw):
        return False
    return all(isinstance(k, str) and isinstance(v, dict) and isinstance(v.get("npub"), str)
               and v["npub"].startswith("npub1") for k, v in raw.get("names", {}).items())


def _clean_retired(r) -> dict | None:
    if not (isinstance(r, dict) and isinstance(r.get("name"), str) and isinstance(r.get("npub"), str)
            and r["npub"].startswith("npub1") and isinstance(r.get("retired_ts"), (int, float))):
        return None
    return {"name": normalize_player(r["name"]), "npub": r["npub"], "display": str(r.get("display") or r["name"]),
            "since": float(r["since"]) if isinstance(r.get("since"), (int, float)) else None,
            "how": r.get("how") if r.get("how") in HOWS else "key", "retired_ts": float(r["retired_ts"]),
            "why": str(r.get("why") or "freed")}


def _clean_left(left) -> dict:
    if not isinstance(left, dict):
        return {}
    out = {}
    for k, v in left.items():
        if isinstance(k, str) and k.startswith("npub1") and isinstance(v, dict) \
                and isinstance(v.get("ts"), (int, float)):
            out[k] = {"ts": float(v["ts"]), "why": str(v.get("why") or "unknown")}
    return out


def merge_into(incoming: str, current: str) -> None:
    """A restored bindings.json never frees a name this board has bound since the backup was
    written: the board's own bindings win over the archive's, and the archive adds the rest. Nor
    does it un-retire one: a name this board or the archive retired from an npub stays retired.
    A key that left the board by either side's record stays left (never un-set)."""
    def raw(path):
        try:
            with open(path) as f:
                r = json.load(f)
            return r if isinstance(r, dict) else {}
        except (OSError, ValueError):
            return {}
    inc, cur = raw(incoming), raw(current)
    names = {**(inc.get("names") or {}), **(cur.get("names") or {})}
    done = {**(inc.get("done") or {}), **(cur.get("done") or {})}
    retired, seen = [], set()
    for r in list(cur.get("retired") or []) + list(inc.get("retired") or []):
        c = _clean_retired(r)
        if c is not None and (c["name"], c["npub"], c["retired_ts"]) not in seen:
            seen.add((c["name"], c["npub"], c["retired_ts"]))
            retired.append(c)
    gone = {(r["name"], r["npub"]) for r in retired}
    names = {k: v for k, v in names.items()
             if not (isinstance(v, dict) and (normalize_player(k), v.get("npub")) in gone)}
    backed = {**(inc.get("backed_up") or {}), **(cur.get("backed_up") or {})}
    opened = {**(inc.get("open") or {}), **(cur.get("open") or {})}
    kept = {**(inc.get("kept_here") or {}), **(cur.get("kept_here") or {})}
    left = {**_clean_left(inc.get("left_board")), **_clean_left(cur.get("left_board"))}
    with open(incoming, "w") as f:
        json.dump({"v": 1, "names": names, "done": done, "retired": retired, "backed_up": backed,
                   "open": opened, "kept_here": kept, "left_board": left}, f, indent=1, sort_keys=True)


RECOVERED = "recovered_v1"


def recover_from_stats(b: Bindings, stats, elog, force: bool = False) -> int:
    """Once per board (idempotent, marked done in the file): bind every name whose darts and games
    recorded exactly ONE npub at play time and that has no binding yet (boards
    that removed keys before the tombstone shipped lose nothing for good). A name with several npubs
    is reported (`binding_recovery_ambiguous`), never guessed; a name already bound to another npub is
    reported and left; an npub that already has a name here keeps the recovered one as an old name
    (it is that npub's history either way). Returns how many names it bound."""
    if (b.done(RECOVERED) and not force) or stats is None:   # force: a restore brought another stats.db
        return 0
    pairs = stats.play_time_npubs()
    bound = ambiguous = 0
    for name in sorted(pairs):
        npubs = pairs[name]
        if len(npubs) != 1:
            ambiguous += 1
            elog("binding_recovery_ambiguous", name=name, npubs=len(npubs))
            continue
        (npub, since), = npubs.items()
        if b.is_retired(name, npub):
            continue                          # freed here on purpose: never bound back by itself
        have = b.npub_of(name)
        if have is not None:
            if have != npub:
                elog("binding_recovery_conflict", name=name)
            continue
        try:
            before = b.name_of(npub)
            b.bind(name, npub, "recovered", ts=since, alias_ok=True)
        except BindingError as e:
            elog("binding_recovery_conflict", name=name, code=e.code)
            continue
        bound += 1
        elog("binding_recovered", name=name, **({"alias_of": before} if before else {}))
    b.mark_done(RECOVERED)
    if pairs:                     # a board with no ID history (a new one) has nothing to say
        elog("binding_recovery_done", bound=bound, ambiguous=ambiguous)
    return bound


def rebuild_from_board(b: Bindings, *, out_dir: str, identity_mod, guests, roster, stats, elog) -> int:
    """Bind every name the board's own records already tie to an npub (a board updated to this
    release, or a restore): live key files and live passes first, then ended and set-aside passes,
    newest first. A name already bound to another npub is reported (decision log), never moved; an
    npub found under a second name keeps it as an old name. Idempotent. Returns how many were new."""
    found: list[tuple[str, str, str, float]] = []        # (name, npub, how, since)
    now = time.time()
    if identity_mod is not None and getattr(identity_mod, "AVAILABLE", False):
        candidates: set[str] = set(b.npubs())
        try:
            candidates |= {r["name"] for r in roster.recent(10_000)} if roster is not None else set()
        except Exception:
            pass
        try:
            candidates |= set(stats.player_names()) if stats is not None else set()
        except Exception:
            pass
        for path in identity_mod.key_files(out_dir):
            ident = identity_mod.load_file(path)
            if ident is None:
                continue
            # the file name is a hash of the name: find the name that gives exactly this file,
            # or the old stem a board wrote before every name carried that hash
            legacy = getattr(identity_mod, "_legacy_key_path", None)
            name = next((n for n in sorted(candidates)
                         if identity_mod.key_path(out_dir, n) == path
                         or (legacy is not None and legacy(out_dir, n) == path)), None)
            if name is None:
                stem = os.path.basename(path)[:-len(".nsec")]
                # An old ascii file was named after the player. A stem that already carries
                # that name's hash is the new layout, and the name is not the stem.
                ends_hash = getattr(identity_mod, "stem_ends_in_hash", lambda _s: False)
                if (stem and legacy is not None and legacy(out_dir, stem) == path
                        and not ends_hash(stem)):
                    name = stem
                elif stem and identity_mod.key_path(out_dir, stem) == path:
                    name = stem
            if name is None:
                elog("binding_unnamed_key", npub=ident.npub)
                continue
            try:
                since = os.stat(path).st_mtime
            except OSError:
                since = now
            # a key the board made itself keeps its words beside it (trainer.board_ids)
            how = "board" if getattr(identity_mod, "has_words", lambda *_: False)(out_dir, name) else "key"
            found.append((name, ident.npub, how, since))
    if guests is not None:
        entries = [guests.entry(v["grant_id"]) for v in guests.list(now)]
        live = [g for g in entries if g is not None and g.live(now)]
        rest = sorted((g for g in entries if g is not None and not g.live(now)), key=lambda g: -g.confirmed_ts)
        for g in live + rest:
            found.append((g.display, g.parent_npub, "household" if g.permanent else "guest", g.confirmed_ts))
    new = 0
    for name, npub, how, since in found:
        if b.npub_of(name) == npub or b.is_retired(name, npub):
            continue
        try:
            before = b.name_of(npub)
            b.bind(name, npub, how, ts=since, alias_ok=True)
            new += 1
            if before is not None:
                elog("binding_second_name", name=normalize_player(name), current=before)
        except BindingError as e:
            elog("binding_conflict", name=normalize_player(name), code=e.code)
    return new


COLLAPSED = "collapsed_v1"


def collapse_roster(b: Bindings, roster, elog) -> int:
    """One npub = one visible player row (one Player ID is one visible name on a board). The roster hides an npub's old names (Roster.hidden =
    Bindings.is_alias); this step runs at every start and makes sure the npub keeps its ONE row:
    when only an old name has a row (players.json from before), the newest such row — with its
    colour, checkout, Stats and Global settings — moves to the current name. Rows are never deleted:
    an old name's row that is not moved stays in the file, hidden. Logged as
    `binding_names_collapsed` (current, the hidden old names, the row that moved) — the hidden names
    once per board (`done.collapsed_v1`), a moved row every time. Returns how many rows moved."""
    if roster is None:
        return 0
    rows = roster.recent(10_000)
    have = {r["name"] for r in rows}
    first = not b.done(COLLAPSED)
    by_current: dict[str, list[str]] = {}
    for old, cur in sorted(b.aliases().items()):
        if old in have:
            by_current.setdefault(cur, []).append(old)
    moved = 0
    for cur, olds in sorted(by_current.items()):
        move = None
        if cur not in have:
            # recent() is newest first: the newest old row carries the player's latest settings
            move = next(r["name"] for r in rows if r["name"] in olds)
            roster.rename(move, b.display_of(b.npub_of(cur)) or cur)
            have.add(cur)
            moved += 1
        if first or move:
            elog("binding_names_collapsed", current=cur, hidden=[o for o in olds if o != move],
                 **({"moved": move} if move else {}))
    if first:
        b.mark_done(COLLAPSED)
    return moved
