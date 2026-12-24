"""Every player gets a Player ID.

Adding a player on this board — Players' Add, a name typed into game setup, a tournament entrant,
the roster's switches for a new name — makes a key for them at once, quietly: the same key file and
permissions as Create a new ID (trainer.identity.save, 0600), bound to the name (trainer.bindings,
how "board"), claimed toward central the same way. The board also keeps that key's 12 words beside it
(0600, never logged, never in a plain backup): "Back up your ID" shows them until the player says they
are written down. Until then the ID lives only on this board — its key is only in the opt-in key backup.

What gets no key: a placeholder ("Player 1", "player", a name under 3 letters, anything the roster
refuses), and every name that is not plain (a key, a pass, a closed name). A board-made key is not a
resident (TrainerContext.residents): it approves nothing, so no board rule about residents changes.

On update, once (`minted_v1` in bindings.json, after the step-1 recovery): every plain player in the
Players list gets a key and a binding; their past games stay as written and are theirs through the
binding. A name whose history carries any npub that is not bound to it (a name the recovery left
ambiguous, or one bound elsewhere) is left plain and logged — never guessed — and stays OPEN in
bindings.json, so no later game or Add makes it an ID either.
"""
from __future__ import annotations

import re
import threading
import time

from trainer import send_consent
from trainer.guest import valid_board_name
from trainer.identity import normalize_player

MINTED = "minted_v1"

# A seat's placeholder, not a person: the games' and setup's own defaults ("Player 1", "Player 2"…).
_PLACEHOLDER_RE = re.compile(r"(player|p)\s*\d+")

_lock = threading.Lock()


def mintable(name: str | None) -> bool:
    """A name that is a person's: what the roster keeps (3+ letters, not reserved, a board name) and
    not a numbered seat placeholder."""
    n = normalize_player(name or "")
    return valid_board_name(name or "") and not _PLACEHOLDER_RE.fullmatch(n)


def _ready(ctx) -> bool:
    ident = getattr(ctx, "identity", None)
    return ident is not None and getattr(ident, "AVAILABLE", False) and getattr(ctx, "bindings", None) is not None


def will_mint(ctx, name: str | None) -> bool:
    """`name` would get a board-made ID if a game started with it now: what mint() checks, with no
    side effect. Ranked asks it before the start: keys only after a game
    start succeeds, but a name that gets its ID at that start counts as signed in, as before."""
    if not _ready(ctx) or not mintable(name):
        return False
    try:
        return ctx.player_state(name) == "plain" and not ctx.bindings.is_open(name)
    except Exception:  # noqa: BLE001 — a question, never a reason for a start to fail
        return False


def signed_in_at_start(ctx):
    """The `signed_in` a game start resolves ranked with: a key, a live pass, or an ID the start will
    make (will_mint)."""
    return lambda name: ctx.player_signed_in(name) or will_mint(ctx, name)


def mint(ctx, name: str, why: str) -> str | None:
    """Make `name` a Player ID on this board if it is a plain player's name; returns the new npub, or
    None when nothing was made (a placeholder, a name that is not plain, no crypto libraries)."""
    if not _ready(ctx) or not mintable(name):
        return None
    ident_mod, out_dir, b = ctx.identity, ctx.out_dir, ctx.bindings
    with _lock:
        if ctx.player_state(name) != "plain":
            return None
        if b.is_open(name):
            # its history carries IDs the board could not tell apart: never made an ID by itself
            ctx.elog("identity_mint_skipped", name=normalize_player(name), reason="left_open", why=why)
            return None
        words, ident = ident_mod.generate()
        ident_mod.save(out_dir, name, ident)
        ident_mod.save_words(out_dir, name, words)
        del words
        from trainer.bindings import BindingError
        try:
            b.bind(name, ident.npub, "board", display=name.strip())
        except BindingError as e:                 # a plain name is bound to nobody: a race, logged
            ident_mod.set_aside(out_dir, name, time.time())
            ctx.elog("binding_conflict", name=normalize_player(name), code=e.code)
            return None
        b.keep_here(ident.npub)                   # never left the board, until something lets it out
        norm = normalize_player(name)
        send_consent.claim(ctx, name)
        if ctx.roster is not None:
            ctx.roster.remember(name, npub=ident.npub)
        ctx.elog("identity_minted", player=norm, npub=ident.npub, why=why)   # npub is PUBLIC
        return ident.npub


def ensure(ctx, names, why: str) -> list[str]:
    """mint() for every name; never raises (adding a player or starting a game must not fail over
    an ID). Returns the npubs made."""
    made = []
    for n in names or []:
        if not isinstance(n, str):
            continue
        try:
            npub = mint(ctx, n, why)
        except Exception as e:  # noqa: BLE001 — the player is added either way; the ID waits
            ctx.elog("error", where="identity_mint", err=type(e).__name__)
            npub = None
        if npub:
            made.append(npub)
    return made


def made_here(ctx, name: str | None) -> bool:
    """`name`'s key is on this board and the board made it (it keeps the words)."""
    if not _ready(ctx):
        return False
    npub = ctx.player_npub(name) if ctx.player_state(name) == "key" else None
    return bool(npub) and ctx.bindings.made_here(npub)


def provisional(ctx, name: str | None) -> bool:
    """A board-made key whose player has not backed it up: nobody else has its words, so the name may
    still go to the same person's own ID ("Same person", or their words typed here)."""
    if not made_here(ctx, name):
        return False
    return not ctx.bindings.backed_up(ctx.player_npub(name))


def give_to_own_id(ctx, name: str, why: str) -> bool:
    """The same person brings their own ID for a provisional name: the board-made key is set aside
    (identities/retired/, never deleted) and its binding retired (kept). Returns True when done."""
    if not provisional(ctx, name):
        return False
    with _lock:
        old = ctx.player_npub(name)
        ctx.identity.set_aside(ctx.out_dir, name, time.time())
        ctx.bindings.retire(name, why)
        from trainer import pass_end
        pass_end.end_if_key_gone(ctx, old, time.time())
        unprove = getattr(ctx.submitter, "post_identity_unprove", None)
        if unprove is not None and old:
            unprove(old)
    ctx.elog("identity_board_key_set_aside", player=normalize_player(name), npub=old, why=why)
    # the key is gone: treat the old npub like any other admin whose ID left
    from trainer import admins
    admins.admin_left(ctx, old)
    return True


def drop_backed_up_words(ctx) -> int:
    """At start (idempotent): a backed-up board-made ID keeps no words on
    this board. An older key backup may have brought the words file back: it goes again (the key
    file stays). Returns how many were removed."""
    if not _ready(ctx):
        return 0
    import os
    removed = 0
    b = ctx.bindings
    for path in ctx.identity.key_files(ctx.out_dir):
        words = path[:-len(".nsec")] + ".words"
        if not os.path.isfile(words):
            continue
        ident = ctx.identity.load_file(path)
        if ident is None or not (b.made_here(ident.npub) and b.backed_up(ident.npub)):
            continue
        try:
            os.unlink(words)
        except OSError:
            continue
        removed += 1
        ctx.elog("identity_words_removed", player=b.name_of(ident.npub), why="start")
    return removed


def mint_plain_players(ctx, force: bool = False) -> int:
    """Once per board (idempotent; `force` after a restore brought another roster): every plain player
    in the Players list gets a board-made ID. Runs after the recovery. Returns how many were made."""
    if not _ready(ctx) or ctx.roster is None:
        return 0                                  # not marked: it runs when the libraries are there
    b = ctx.bindings
    if b.done(MINTED) and not force:
        return 0
    try:
        history = ctx.stats.play_time_npubs() if ctx.stats is not None else {}
    except Exception:  # noqa: BLE001 — an unreadable stats.db: fail closed, mint nobody this time
        ctx.elog("identity_mint_done", minted=0, skipped=0, err="stats")
        return 0
    minted = skipped = 0
    # every name whose games carry an npub that is not bound to it stays open, Players list or not
    b.mark_open([n for n in history if b.npub_of(n) is None])
    for row in ctx.roster.recent(10_000):
        name = row["name"]
        if row.get("guest") or ctx.player_state(name) != "plain":
            continue
        if not mintable(name):
            skipped += 1
            ctx.elog("identity_mint_skipped", name=name, reason="placeholder")
            continue
        npubs = history.get(normalize_player(name)) or {}
        if npubs:
            # games of this name carry an npub that is not bound to it (several npubs, or one bound
            # elsewhere): whose name it is was left open by the recovery, so it stays open
            skipped += 1
            ctx.elog("identity_mint_skipped", name=name,
                     reason="several_ids" if len(npubs) > 1 else "history_with_an_id", npubs=len(npubs))
            continue
        if mint(ctx, name, "update"):
            minted += 1
    b.mark_done(MINTED)
    if minted or skipped:                         # a new board (no players yet) has nothing to say
        ctx.elog("identity_mint_done", minted=minted, skipped=skipped)
    return minted


# ── never left the board  ──────────────────────────────────────────────────

def mark_keys_leaving(ctx, why: str) -> int:
    """Every key file on this board is about to leave it (a key backup is being written): its npub
    is marked left BEFORE the archive is written, so the archive's own bindings.json says so. Returns
    how many were new."""
    b = getattr(ctx, "bindings", None)
    ident_mod = getattr(ctx, "identity", None)
    if b is None or ident_mod is None or not getattr(ident_mod, "AVAILABLE", False):
        return 0
    n = 0
    fresh = []
    for path in ident_mod.key_files(ctx.out_dir):
        ident = ident_mod.load_file(path)
        if ident is not None and b.mark_left(ident.npub, why):
            n += 1
            fresh.append(ident.npub)
    ctx._keys_leaving = fresh
    return n


def unmark_keys_leaving(ctx, why: str) -> None:
    """A key export failed after the keys were marked: put back only the marks that export wrote."""
    b = getattr(ctx, "bindings", None)
    if b is None:
        return
    for npub in list(getattr(ctx, "_keys_leaving", []) or []):
        b.unmark_left(npub, why)
    ctx._keys_leaving = []


def never_left_keys(ctx) -> list[str]:
    """The npubs of board-made keys ON this board now that never left it (what a key backup would
    save for the first time)."""
    b = getattr(ctx, "bindings", None)
    ident_mod = getattr(ctx, "identity", None)
    if b is None or ident_mod is None or not getattr(ident_mod, "AVAILABLE", False):
        return []
    out = []
    for path in ident_mod.key_files(ctx.out_dir):
        ident = ident_mod.load_file(path)
        if ident is not None and b.never_left(ident.npub):
            out.append(ident.npub)
    return out


def continue_never_left(ctx, why: str = "restore") -> list[str]:
    """After a restore (a plain or daily backup holds no player keys): every board-made ID that never
    left the board and whose key did not come back gets a new board-made ID under the same name, and
    the board treats it as the same player locally (bindings.continue_as: all its names move, the old
    binding is retired as `continued`, kept). Logged `binding_continued` with central's short keys of
    the old and new npub, never the npubs. An ID that left (words shown, a key backup, removed, or a
    board-made binding from before the record) stays closed. All or nothing per player: no crypto
    libraries, nothing changes. Returns the names (as shown) continued."""
    if not _ready(ctx):
        return []
    b, ident_mod = ctx.bindings, ctx.identity
    from trainer.bindings import BindingError
    done = []
    olds = sorted({v for v in b.npubs().values()})
    # the key files themselves, not only the name's state: a key on this board is never replaced
    here = {i.npub for p in ident_mod.key_files(ctx.out_dir) if (i := ident_mod.load_file(p)) is not None}
    for old in olds:
        if not b.never_left(old) or old in here:
            continue
        cur = b.name_of(old)
        shown = b.display_of(old)
        if cur is None or not shown or ctx.player_state(shown) != "closed":
            continue                     # its key came back, or a live pass holds the name
        with _lock:
            words, ident = ident_mod.generate()
            ident_mod.save(ctx.out_dir, shown, ident)
            ident_mod.save_words(ctx.out_dir, shown, words)
            del words
            try:
                b.continue_as(old, ident.npub)
            except BindingError as e:
                ident_mod.set_aside(ctx.out_dir, shown, time.time())
                ctx.elog("binding_continue_failed", player=cur, code=e.code)
                continue
        send_consent.claim(ctx, shown)
        if ctx.roster is not None:
            ctx.roster.remember(shown, npub=ident.npub)
        ctx.elog("binding_continued", player=cur, why=why,
                 old=ident_mod.central_key(old), new=ident_mod.central_key(ident.npub))
        done.append(shown)
    return done
