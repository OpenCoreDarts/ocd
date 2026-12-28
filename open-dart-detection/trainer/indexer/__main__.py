"""Take the signed results out of a board, build lists from them, and make or check a list of boards.

    python3 -m trainer.indexer export --data DIR > results.jsonl
    python3 -m trainer.indexer build --in FILE|DIR … --out DIR [--show FILE | --show-everyone]
                                     [--curator KEY=LIST …] [--period PERIOD …] [--sign-key FILE]
    python3 -m trainer.indexer lists make --name LIST --board KEY:SINCE[:UNTIL[:TAINTED]] … --sign-key FILE
    python3 -m trainer.indexer lists check FILE

docs/INDEX_FORMAT.md describes the lists. A message names the place of a word it could not read and
not the word: somebody may have pasted a private key there.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import stat
import sys
import time
from collections import Counter
from collections.abc import Iterator, Sequence
from pathlib import Path

from trainer import identity
from trainer.indexer.accept import EVERYONE, Accepted, Everyone, accept
from trainer.indexer.snapshots import VERSION, Snapshot, build
from trainer.ocd_verify import RULES_ID, BoardEntry, RulesError, build_board_list, check_board_list, is_hex64

_NOTHING = object()            # an entry that is no event
_SECONDS = re.compile(r"[0-9]{1,15}")


class Stop(Exception):
    """The run cannot go on. The text is for the person at the keyboard."""


# ── reading ─────────────────────────────────────────────────────────────────────────────────
def _json(text: str) -> object:
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return _NOTHING


def _entries(data: bytes) -> Iterator[object]:
    """The entries of one file: a JSON array, one JSON object, or one JSON value per line."""
    text = data.decode("utf-8-sig", "replace")
    whole = _json(text)
    if isinstance(whole, list):
        yield from whole
    elif isinstance(whole, dict):
        yield whole
    else:
        yield from (_json(line) for line in text.split("\n") if line.strip())


def _files(path: Path) -> list[Path]:
    return sorted(p for p in path.iterdir() if p.is_file()) if path.is_dir() else [path]


def _read(paths: Sequence[str]) -> list[object]:
    """Every event in these files and folders. An unlocked archive wraps each event in a line of its own."""
    events: list[object] = []
    for given in paths:
        try:
            for path in _files(Path(given)):
                data = path.read_bytes()
                if data.startswith(b"OCDA"):
                    raise Stop("%s is still locked. Unlock the archive first." % path)
                for entry in _entries(data):
                    if isinstance(entry, dict) and "id" not in entry and isinstance(entry.get("type"), str):
                        if entry["type"] == "event":
                            events.append(entry.get("event"))
                    else:
                        events.append(entry)
        except OSError as why:
            raise Stop("cannot read %s: %s" % (given, why.strerror)) from None
    return events


def _public_key(word: str) -> str | None:
    """A public key as 64 hex characters or as npub1…, or None."""
    if is_hex64(word):
        return word
    try:
        raw = identity.bech32_decode("npub", word)
    except ValueError:
        return None
    return raw.hex() if len(raw) == 32 else None


def _shown(path: str) -> frozenset[str]:
    """The players a file names, one public key per line. Text after a # is a note."""
    try:
        lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError):
        raise Stop("--show: cannot read this file. It holds one public key per line") from None
    keys = set()
    for number, line in enumerate(lines, 1):
        word = line.partition("#")[0].strip()
        if word:
            key = _public_key(word)
            if key is None:
                raise Stop("%s, line %d: this is not a public key" % (path, number))
            keys.add(key)
    return frozenset(keys)


def _curators(words: Sequence[str]) -> list[tuple[str, str]]:
    pairs = []
    for word in words:
        key, _, name = word.partition("=")
        pk = _public_key(key)
        if pk is None:
            raise Stop("--curator: write the public key, an equals sign and the name of the list")
        pairs.append((pk, name))
    return pairs


def _signer(path: str) -> identity.Identity:
    """The key in a file only its owner can read."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            if stat.S_IMODE(os.fstat(f.fileno()).st_mode) & 0o077:
                raise Stop("other people can read %s. Run: chmod 600 %s" % (path, path))
            text = f.read(200)
    except OSError as why:
        raise Stop("--sign-key: cannot read this file: %s. Name the file, not the key" % why.strerror) from None
    except UnicodeDecodeError:
        text = ""
    try:
        return identity.from_nsec(text)
    except ValueError:
        raise Stop("%s holds no valid nsec key" % path) from None


# ── writing ─────────────────────────────────────────────────────────────────────────────────
def _write(out: Path, name: str, value: object) -> None:
    path = out / name
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    except OSError as why:
        raise Stop("cannot write to %s: %s" % (out, why.strerror)) from None


def _event(snap: Snapshot, signer: identity.Identity | None, now: int) -> dict:
    evt: dict = {"kind": snap.kind, "tags": [list(tag) for tag in snap.tags], "content": snap.content}
    return evt if signer is None else identity.sign_event(signer, {**evt, "created_at": now})


def _held_back(done: Accepted) -> int:
    """Results that name at least one player who may not be shown."""
    return sum(1 for result in done.results
               if any(seat.pk is not None and not done.may_show(seat.pk) for seat in result.view.seats))


def _build(args: argparse.Namespace) -> int:
    out = Path(args.out)
    if out.is_dir() and any(out.iterdir()) or out.exists() and not out.is_dir():
        raise Stop("%s is not empty. Choose a new folder." % out)
    show: frozenset[str] | Everyone = EVERYONE if args.show_everyone else _shown(args.show) if args.show else frozenset()
    curators = _curators(args.curator)
    signer = _signer(args.sign_key) if args.sign_key else None
    periods = sorted(set(args.period or ["all"]))
    try:
        done = accept(_read(args.input), curators=curators, show=show)
        snaps = build(done, periods)
    except ValueError as why:
        raise Stop(str(why)) from None
    now = int(time.time())
    listed = []
    for snap in snaps:
        name = snap.d + ".json"
        _write(out, name, _event(snap, signer, now))
        listed.append({"d": snap.d, "kind": snap.kind, "file": name, "input_fp": dict(snap.tags)["input_fp"]})
    held_back = _held_back(done)
    verified = sum(1 for result in done.results if result.verified)
    _write(out, "summary.json", {
        "v": VERSION, "rules": RULES_ID, "periods": periods, "lists": listed,
        "results": {"open": len(done.results), "verified": verified}, "held_back": held_back,
        "refused": dict(Counter(one.code for one in done.refusals)),
        "refusals": [{"event": one.event_id, "code": one.code, **({"by": one.by} if one.by else {})}
                     for one in done.refusals],
        "unreadable": done.unreadable, "board_lists": list(done.lists)})
    print("%d results count, %d of them verified; %d events left out; %d lists in %s" % (
        len(done.results), verified, len(done.refusals), len(snaps), out))
    if held_back:
        print("%d results name a player who is not shown. --show FILE names the players who may be." % held_back)
    return 0


# ── taking results out of a board ────────────────────────────────────────────────────────────
def _export(args: argparse.Namespace) -> int:
    # Here and not at the top: a computer that only builds lists needs none of the board's own code.
    from trainer.stats.export_results import board_results
    path = Path(args.data) / "stats.db"
    if not path.is_file():
        raise Stop("%s holds no stats.db. Name the folder with the board's data." % args.data)
    if sys.stdout.isatty():
        raise Stop("this prints one long line per game. Send it to a file: put > results.jsonl at the end")
    try:
        found = board_results(path)
    except sqlite3.Error as why:
        raise Stop("cannot read %s: %s" % (path, why)) from None
    sys.stdout.write("".join(line + "\n" for line in found.lines))
    print("%s written, with the names of the players." % _count(found.games, "result"), file=sys.stderr)
    if found.left_out:
        print("%s left out: a player had Stats off." % _count(found.left_out, "game"), file=sys.stderr)
    return 0


def _count(number: int, word: str) -> str:
    return "%d %s%s" % (number, word, "" if number == 1 else "s")


# ── board lists ─────────────────────────────────────────────────────────────────────────────
def _board(word: str) -> BoardEntry:
    parts = word.split(":")
    pk = _public_key(parts[0])
    if pk is None or not 2 <= len(parts) <= 4 or not all(_SECONDS.fullmatch(p) or not p for p in parts[1:]) or not parts[1]:
        raise Stop("--board: write KEY:SINCE, KEY:SINCE:UNTIL or KEY:SINCE:UNTIL:TAINTED, times in Unix seconds")
    until, tainted = (int(p) if p else None for p in (parts[2:] + ["", ""])[:2])
    return BoardEntry(pk, int(parts[1]), until, tainted)


def _lists_make(args: argparse.Namespace) -> int:
    try:
        made = build_board_list(args.name, [_board(word) for word in args.board])
    except RulesError as why:
        raise Stop("this is no valid list (%s)" % why.code) from None
    print(json.dumps(identity.sign_event(_signer(args.sign_key), {**made, "created_at": int(time.time())}),
                     ensure_ascii=False))
    return 0


def _lists_check(args: argparse.Namespace) -> int:
    found = _read([args.file])
    if not found:
        raise Stop("%s holds no list" % args.file)
    bad = 0
    for evt in found:
        try:
            one = check_board_list(evt)
        except RulesError as why:
            bad += 1
            print("not valid: %s" % why.code)
        else:
            print("valid: %s=%s, %d entries, signed at %d" % (one.curator, one.name, len(one.entries), one.created_at))
    return 1 if bad else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m trainer.indexer", description=(__doc__ or "").split("\n")[0])
    todo = parser.add_subparsers(required=True, metavar="COMMAND")
    take = todo.add_parser("export", help="print the signed results a board holds, one per line")
    take.add_argument("--data", required=True, metavar="DIR", help="the folder with the board's data")
    take.set_defaults(run=_export)
    make = todo.add_parser("build", help="build lists from signed results")
    make.add_argument("--in", dest="input", action="append", required=True, metavar="FILE|DIR",
                      help="signed events: JSON lines, a JSON array, or an unlocked archive")
    make.add_argument("--out", required=True, metavar="DIR", help="a new folder for the lists")
    who = make.add_mutually_exclusive_group()
    who.add_argument("--show", metavar="FILE", help="the players who may be shown, one public key per line")
    who.add_argument("--show-everyone", action="store_true", help="show every player named in a result")
    make.add_argument("--curator", action="append", default=[], metavar="KEY=LIST",
                      help="a board list you trust, for the verified lists")
    make.add_argument("--period", action="append", metavar="PERIOD", help="all (default), 2026, 2026-12 or 2026-W53")
    make.add_argument("--sign-key", metavar="FILE", help="sign the lists with the nsec key in this file")
    make.set_defaults(run=_build)
    lists = todo.add_parser("lists", help="make or check a list of boards").add_subparsers(required=True, metavar="COMMAND")
    new = lists.add_parser("make", help="write a signed list of boards")
    new.add_argument("--name", required=True, metavar="LIST")
    new.add_argument("--board", action="append", default=[], metavar="KEY:SINCE[:UNTIL[:TAINTED]]")
    new.add_argument("--sign-key", required=True, metavar="FILE")
    new.set_defaults(run=_lists_make)
    check = lists.add_parser("check", help="check a signed list of boards")
    check.add_argument("file", metavar="FILE")
    check.set_defaults(run=_lists_check)
    args = parser.parse_args(argv)
    try:
        if not identity.AVAILABLE:           # without it every signature would count as wrong
            raise Stop("this needs the Python packages coincurve and mnemonic")
        return args.run(args)
    except Stop as why:
        print(why, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
