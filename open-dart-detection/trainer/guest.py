"""Guest passes on this board.

The board makes a fresh guest key and a nonce, shows them as a challenge, and a visitor's phone
signs a pass for that key with the visitor's own key. A valid answer only "arrives": nothing is
filled until the host confirms at the board. A confirmed pass is kept in guests/<grant_id>.json
(0600 from the first byte); when it ends, the guest key is deleted from the file and the record
stays (never throw away data).

The guest key never leaves the board: it is in no route, no QR, no log and no backup. It serves
the handshake only and is never read again once a pass is confirmed; a household pass RECORD (the
entry and the signed pass, without that key) is in every backup (trainer.backup);
restored under this board's own rig id the members are back, under another one they are set aside
(below).

Someone who LIVES at the board gets a household pass: the
same handshake with length `permanent`, approved not by the host's Add but by a resident's tap at
the board (`confirm_household`), kept in household/<grant_id>.json, valid until it is ended. A
member is not a guest: they are in their own collection, and `by_display` / `active` (the guest
lookups) never return them. The pass itself is never hosted or relayed by a platform; a
result played under it carries it as the delegation.

A household pass counts only on its venue: the phone signed it
for one board's rig id. A record whose venue is not this board's (a plain backup restored onto a new
SD card, an archive from another board) is kept where it is, SET ASIDE (`aside`, with the reason),
and is no member: not live, no resident, approves nothing; the name is a plain local player. The
person scans once more on this board ("Same person, keep the games"), or any
resident removes them at the board (`supersede` ends every set-aside pass of theirs).
"""
from __future__ import annotations

import builtins
import dataclasses
import json
import os
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from trainer import guest_pass as gp
from trainer import rig_key
from trainer.identity import normalize_player

CHALLENGE_S = 120          # a challenge lives two minutes...
MAX_TRIES = 3              # ...or until three answers were refused
RESERVED = {"player", "anon", "unattributed"}
END_REPLAY_S = 600         # an end event's id is kept this long: one use per event


# The longest name a guest can bring: the guest page's own field holds 24 (guest_page/guest.html,
# maxlength="24"), so a longer one was not typed there.
NAME_MAX = 24


def name_problem(name: str) -> str | None:
    """Why a visitor-signed name cannot go on this board, or None. Too long, or a
    character that is not printable — a control character, a line break, a bidi override or a
    zero-width mark would put text on the scoreboard that is not what the host saw."""
    n = (name or "").strip()
    if len(n) > NAME_MAX:
        return "name_too_long"
    if not n.isprintable():
        return "name_chars"
    return None


def valid_board_name(name: str) -> bool:
    """A name the roster keeps: 3+ characters and not a reserved word (roster.remember drops
    anything else silently, which would leave a confirmed guest missing from every list), and
    within the guest-name limits (name_problem)."""
    n = normalize_player(name or "")
    return len(n) >= 3 and n not in RESERVED and name_problem(name) is None


@dataclass
class Challenge:
    nonce: str
    grant_id: str
    guest_pk: str
    rig_id: str
    opened: float
    guest_sk: bytes = field(repr=False)
    tries: int = 0
    # Only the screen that opened the slot gets this: the phone knows the
    # nonce from the QR, so the nonce alone must never be enough to say yes.
    host_key: str = field(default_factory=lambda: secrets.token_hex(16), repr=False)
    event: dict | None = None
    passed: gp.Pass | None = None
    household: bool = False      # a household slot: a permanent pass, approved by a resident's tap
    # A RENEW slot (renew only with that same Player ID):
    # opened from one player's row, it takes that row's npub only — any other Player ID is refused
    # (`wrong_person`) — and its pass renews that row under its own name. Set by the board, never
    # by the phone. None for a plain guest code, which stays open to any npub.
    for_npub: str | None = None
    for_name: str | None = None
    refused: str | None = None   # the last refusal the board should say in words (`wrong_person`)
    # This board's public key, when the slot was opened on a board that has one. Absent from
    # `public()` until then: a board without K advertises nothing new.
    rig_pk: str | None = None

    def public(self) -> dict:
        """What a phone may see: everything but the guest key."""
        out = {"nonce": self.nonce, "grant_id": self.grant_id, "guest_pk": self.guest_pk, "rig_id": self.rig_id,
               "household": self.household}
        if self.rig_pk:
            out["rig_pk"] = self.rig_pk
        return out

    def alive(self, now: float) -> bool:
        return now - self.opened <= CHALLENGE_S and self.tries < MAX_TRIES


@dataclass(frozen=True)
class GuestEntry:
    grant_id: str
    display: str            # the name on this board tonight
    name: str               # the name as signed
    parent_npub: str
    guest_pk: str
    exp: int | None         # None: a household pass — valid until it is ended
    confirmed_ts: float
    ended_ts: float | None
    approved_by: str | None = None   # a household pass: the npub of the resident who tapped
    # Why this pass is set aside on this board, or None: "other_board" (its venue is another rig
    # id), "restart" (its venue is the id a keys restore gives this board at its next start) or
    # "no_venue" (the signed pass cannot be read). Computed when the record loads; an aside
    # pass is never live here, and its record is kept.
    aside: str | None = None

    @property
    def permanent(self) -> bool:
        return self.exp is None

    def live(self, now: float) -> bool:
        return self.ended_ts is None and self.aside is None and (self.exp is None or now < self.exp)

    def view(self, now: float) -> dict:
        """For routes: never the guest key."""
        return {"grant_id": self.grant_id, "display": self.display, "name": self.name,
                "npub": self.parent_npub, "exp": self.exp, "ended_ts": self.ended_ts,
                "locked": not self.live(now), "permanent": self.permanent, "aside": self.aside}


def _venue(event) -> str | None:
    """The rig id a signed pass names as its venue, or None when it cannot be read."""
    tags = event.get("tags") if isinstance(event, dict) else None
    if not isinstance(tags, list):
        return None
    for t in tags:
        if isinstance(t, list) and len(t) >= 2 and t[0] == "venue" and isinstance(t[1], str):
            return t[1]
    return None


def _short(npub: str) -> str:
    return npub[:10] + "…" + npub[-4:] if len(npub) > 16 else npub


def _same_secret(offered, expected: str) -> bool:
    """True when offered is the expected secret. compare_digest on str rejects non-ASCII,
    so both sides are compared as UTF-8 bytes. A non-str or None offered value is no match."""
    import hmac
    if not isinstance(offered, str) or not isinstance(expected, str):
        return False
    return hmac.compare_digest(offered.encode("utf-8"), expected.encode("utf-8"))


class GuestStore:
    def __init__(self, out_dir: str, rig_id: str, is_local=None,
                 has_key: Callable[[str], bool] | None = None,
                 bound: Callable[[str], "str | None"] | None = None,
                 bound_name: Callable[[str], "str | None"] | None = None,
                 provisional: Callable[[str], bool] | None = None,
                 given_away: Callable[[str], "str | None"] | None = None,
                 retired: Callable[[str, str], bool] | None = None):
        self.root = out_dir
        self.dir = os.path.join(out_dir, "guests")
        self.household_dir = os.path.join(out_dir, "household")
        self.rig_id = rig_id
        # name -> True when a local player or a key file on this board already has it (the board
        # wires it to the roster and identities/); a guest's board name must not collide.
        self._is_local = is_local or (lambda name: False)
        # name -> True when a key file on this board has it: a member's name must not be a key's
        self._has_key = has_key or (lambda name: False)
        # One ID = one name (trainer.bindings): name -> the npub it is bound
        # to, and npub -> its bound name as shown (None when unbound). A bound name is that npub's
        # alone; the npub arriving again gets its bound name, whatever was signed or typed.
        self._bound = bound or (lambda name: None)
        self._bound_name = bound_name or (lambda npub: None)
        # A board-made ID nobody has backed up (trainer.board_ids): a household arrival under that
        # name is asked "the same person?" as under a plain player's (unchanged).
        self._provisional = provisional or (lambda name: False)
        # npub -> the name this board took from it ("Free this name"), to say so plainly.
        self._given_away = given_away or (lambda npub: None)
        # (name, npub) -> the name was freed from that npub here: its old pass records stay (never
        # deleted) but no longer hold the name ("Free this name")
        self._retired = retired or (lambda name, npub: False)
        self._lock = threading.Lock()
        self._challenge: Challenge | None = None
        self._guests: dict[str, GuestEntry] = {}
        self._household: dict[str, GuestEntry] = {}
        # grant_id -> (nonce, host_key) for a live household pass. Kept beside the record,
        # never in the household file a backup copies.
        self._slot_keys: dict[str, tuple[str, str]] = {}
        self._ended_events: dict[str, float] = {}     # end-event id -> when it was used
        # the board id a keys restore brings back at the next start (in memory: a restart clears it)
        self.pending_rig_id: str | None = None
        # Set by the server once the outbox exists. end() tells it about a pass that counts here;
        # confirm() tells it which npub just replaced an older pass. None in a store built alone.
        self.on_pass_ended: Callable[..., None] | None = None
        self.on_pass_replaced: Callable[..., None] | None = None
        self.load_all()

    def await_restart(self, rig_id: str) -> None:
        """A keys restore recorded `rig_id` for the next start: passes for it wait (not live, not
        counted as needing a scan) until the board runs under it."""
        self.pending_rig_id = rig_id if rig_id and rig_id != self.rig_id else None
        self.load_all()

    # ── the challenge ─────────────────────────────────────────────────────────────────────────
    def open_challenge(self, now: float, household: bool = False, for_npub: str | None = None,
                       for_name: str | None = None) -> Challenge:
        """A fresh guest key and nonce. One challenge at a time: opening a new one cancels the old.
        `for_npub` / `for_name`: a Renew slot, bound to that row's Player ID (Challenge.for_npub)."""
        from coincurve import PrivateKey
        sk = PrivateKey()
        # Advertising K is what creates it. A board with no crypto advertises nothing.
        root = self.root if isinstance(getattr(self, "root", None), str) else ""
        pk = rig_key.advertise(root) if root else None
        ch = Challenge(nonce=secrets.token_hex(16), grant_id=secrets.token_hex(16),
                       guest_pk=sk.public_key.format(compressed=True)[1:].hex(), rig_id=self.rig_id,
                       opened=now, guest_sk=sk.secret, household=household,
                       for_npub=for_npub or None, for_name=for_name if for_npub else None,
                       rig_pk=pk)
        with self._lock:
            self._challenge = ch
        return ch

    def waiting_nonce(self, now: float) -> str | None:
        """The nonce of the challenge a phone could answer right now (alive, nothing arrived yet)."""
        with self._lock:
            ch = self._challenge
            return ch.nonce if ch is not None and ch.alive(now) and ch.passed is None else None

    def challenge(self, nonce: str, now: float) -> Challenge | None:
        with self._lock:
            ch = self._challenge
            return ch if ch is not None and ch.nonce == nonce and ch.alive(now) else None

    def offer(self, nonce: str, evt: dict, now: float) -> gp.Pass:
        """Check a signed pass against the live challenge. The first valid one arrives; a second
        answer never replaces it; a refused one counts toward the three tries."""
        with self._lock:
            ch = self._challenge
            if ch is None or ch.nonce != nonce or not ch.alive(now):
                raise gp.PassError("unknown_challenge")
            if ch.passed is not None:
                raise gp.PassError("already_answered")
            try:
                # The key this slot advertised, else the key already on disk. Neither call creates
                # one: opening the slot is what advertises. No key keeps the released-board check.
                known = ch.rig_pk or self._known_rig_pk()
                p = gp.check(evt, rig_id=self.rig_id, guest_pk_hex=ch.guest_pk, nonce_hex=ch.nonce, now=now,
                             allow_permanent=ch.household, rig_pk=known)
            except gp.PassError:
                ch.tries += 1
                raise
            if p.grant_id != ch.grant_id:
                ch.tries += 1
                raise gp.PassError("wrong_grant")
            if p.permanent != ch.household:              # a household slot takes no pass that ends
                ch.tries += 1
                raise gp.PassError("wrong_length")
            # Only an arriving pass is held to the name limits: passes already on this board were
            # confirmed before them and keep working (they are read back without this check).
            problem = name_problem(p.name)
            if problem is not None:
                ch.tries += 1
                raise gp.PassError(problem)
            if ch.for_npub is not None and p.parent_npub != ch.for_npub:
                # a Renew code is that player's alone: another Player ID is told so, on both sides
                ch.tries += 1
                ch.refused = "wrong_person"
                raise gp.PassError("wrong_person")
            ch.event, ch.passed = evt, p
            return p

    def note_bad_answer(self, nonce: str, now: float) -> None:
        """A reply that does not rebuild counts toward the three tries."""
        with self._lock:
            ch = self._challenge
            if ch is None or ch.nonce != nonce or not ch.alive(now):
                return
            ch.tries += 1

    def offer_answer(self, nonce: str, answer: dict, now: float) -> gp.Pass:
        """The phone's reply code (pubkey, created_at, exp, name, sig): rebuild the event, then offer."""
        ch = self.challenge(nonce, now)
        if ch is None:
            raise gp.PassError("unknown_challenge")
        try:
            evt = gp.rebuild(ch.public(), answer)
        except (KeyError, TypeError, ValueError):
            self.note_bad_answer(nonce, now)
            raise gp.PassError("bad_answer") from None
        return self.offer(nonce, evt, now)

    def pending(self, now: float) -> dict:
        with self._lock:
            ch = self._challenge
            if ch is None or not ch.alive(now):
                return {"state": "none", "name": None, "npub_short": None, "collides": False, "seconds_left": 0,
                        "household": False, "for_name": None, "refused": None}
            left = max(0, int(CHALLENGE_S - (now - ch.opened)))
            if ch.passed is None:
                return {"state": "waiting", "name": None, "npub_short": None, "collides": False, "seconds_left": left,
                        "household": ch.household, "for_name": ch.for_name, "refused": ch.refused}
            npub = ch.passed.parent_npub
            # an npub this board knows comes back under its bound name,
            # before anything else is asked
            bound = self._bound_name(npub)
            name = bound or ch.passed.name
            collides = self.member_collides(name, npub) if ch.household else self.collides(name, npub)
            # a household arrival under a plain local player's name: the board asks — same person
            # (their games stay with the name and so with this ID) or a new name
            local = bool(ch.household and not bound and not collides and self.local_name(name))
            # a guest under a board-made name nobody backed up: the same question, not a collision
            if not ch.household and not bound and self.board_made_name(name, npub):
                collides, local = False, True
            out = {"state": "arrived", "name": name, "signed_name": ch.passed.name,
                   "bound": bound is not None, "npub_short": _short(npub),
                   "collides": collides, "seconds_left": left, "household": ch.household,
                   "local_name": local, "for_name": ch.for_name}
            # its old name here was freed and given to someone else: say so
            was = self._given_away(npub) if bound is None else None
            if was is not None and normalize_player(was) == normalize_player(name) and collides:
                out["given_away"] = was
            return out

    def for_name(self, nonce: str) -> str | None:
        """The row a Renew slot was opened for (its name as shown), or None (a plain guest code)."""
        with self._lock:
            ch = self._challenge
            return ch.for_name if ch is not None and ch.nonce == nonce else None

    def arrived_parent(self, nonce: str) -> str | None:
        """The npub that signed the pass waiting at this challenge (for the board's own checks)."""
        with self._lock:
            ch = self._challenge
            return ch.passed.parent_npub if ch is not None and ch.nonce == nonce and ch.passed else None

    def host_key_ok(self, nonce: str, key: str) -> bool:
        if not isinstance(key, str):
            return False
        with self._lock:
            ch = self._challenge
            if ch is not None and ch.nonce == nonce and _same_secret(key, ch.host_key):
                return True
            for slot_nonce, slot_key in self._slot_keys.values():
                if slot_nonce == nonce and _same_secret(key, slot_key):
                    return True
            return False

    def grant_host_key_ok(self, grant_id: str, key: str, nonce: str | None = None) -> bool:
        """The host key of the slot that confirmed this household pass.

        Compares only that grant's stored slot. A live challenge and any other grant's slot
        are ignored. When a nonce is sent it must match the stored slot nonce.
        """
        if not isinstance(key, str):
            return False
        offered = key
        with self._lock:
            slot = self._slot_keys.get(grant_id)
        if slot is None:
            return False
        slot_nonce, slot_key = slot
        if nonce is not None:
            if not isinstance(nonce, str):
                return False
            offered_nonce = nonce
            if len(offered_nonce) != len(slot_nonce) or not _same_secret(offered_nonce, slot_nonce):
                return False
        if len(offered) != len(slot_key):
            return False
        return _same_secret(offered, slot_key)

    def slot_key_held(self, grant_id: str) -> bool:
        """True when this household pass still has the host key of the slot that opened it."""
        with self._lock:
            return grant_id in self._slot_keys

    def cancel(self, nonce: str) -> None:
        with self._lock:
            if self._challenge is not None and self._challenge.nonce == nonce:
                self._challenge = None

    # ── confirmed passes ──────────────────────────────────────────────────────────────────────
    def _live_pass_named(self, n: str, now: float) -> bool:
        return any(normalize_player(g.display) == n and g.live(now)
                   for g in (*self._guests.values(), *self._household.values()))

    def collides(self, name: str, npub: str | None = None) -> bool:
        """True when the name is a local player's, a key file's, another live pass's, or bound to
        another Player ID (trainer.bindings). A name bound to `npub` itself is that npub's own."""
        n = normalize_player(name or "")
        bound = self._bound(n)
        if bound is not None:
            return bound != npub
        if self._is_local(n):
            return True
        return self._live_pass_named(n, time.time())

    def board_made_name(self, name: str, npub: str | None = None) -> bool:
        """The name is bound to a board-made ID nobody backed up, and was not given away from
        this npub: the same person may take it ("Same person"), never silently."""
        n = normalize_player(name or "")
        bound = self._bound(n)
        if bound is None or bound == npub:
            return False
        given = normalize_player(self._given_away(npub) or "") if npub else ""
        return self._provisional(n) and given != n

    def member_collides(self, name: str, npub: str | None = None) -> bool:
        """A household member's board name: never a key file's, another live pass's, or a name bound
        to another Player ID. A plain local player's name is allowed only when the board ASKED and
        the resident chose "same person" ("ask, option merge, create new
        name"): see local_name(). A name bound to `npub` itself is that npub's own."""
        n = normalize_player(name or "")
        bound = self._bound(n)
        if bound is not None:
            # a board-made ID nobody backed up may go to the same person — never back to the npub
            # this name was freed from ("Free this name": the old name was given to someone else)
            given = normalize_player(self._given_away(npub) or "") if npub else ""
            return bound != npub and not (self._provisional(n) and given != n)
        return self._has_key(n) or self._live_pass_named(n, time.time())

    def local_name(self, name: str) -> bool:
        """The name is a plain local player's (no ID, no pass, bound to none): taking it merges
        that history."""
        n = normalize_player(name or "")
        if self._provisional(n):
            return True                    # a board-made ID nobody backed up: asked like a plain name
        return self._bound(n) is None and self._is_local(n) and not self.member_collides(n)

    def npub_live(self, npub: str, now: float) -> bool:
        """A live pass (guest or household) of this npub is on the board now."""
        return any(g.parent_npub == npub and g.live(now)
                   for g in (*self._guests.values(), *self._household.values()))

    def pass_state(self, grant_id: str, now: float) -> str:
        """What became of a pass, for the phone that signed it: "waiting" (arrived at the open slot,
        not yet confirmed by the host or a resident), "live", "ended" (ended, or past its end), or
        "unknown" (never arrived, turned away, or not a grant id of this board)."""
        gid = grant_id if isinstance(grant_id, str) and len(grant_id) == 32 else ""
        if not gid or any(c not in "0123456789abcdef" for c in gid):
            return "unknown"
        with self._lock:
            ch = self._challenge
            if ch is not None and ch.alive(now) and ch.passed is not None and ch.grant_id == gid:
                return "waiting"
            g = self._guests.get(gid) or self._household.get(gid)
        if g is None:
            return "unknown"
        return "live" if g.live(now) else "ended"

    def is_live(self, grant_id: str, now: float) -> bool:
        g = self._guests.get(grant_id or "") or self._household.get(grant_id or "")
        return g is not None and g.live(now)

    def confirm(self, nonce: str, display_name: str | None, now: float, merge: bool = False) -> GuestEntry:
        """The host said yes. Writes the pass (0600) and drops the challenge. A household pass is
        never confirmed here: it needs a resident's tap (confirm_household). `merge` is "Same
        person" for a board-made name nobody backed up; without it that name stays refused."""
        with self._lock:
            ch = self._challenge
            if ch is None or ch.nonce != nonce or ch.passed is None:
                raise gp.PassError("nothing_arrived")
            if ch.household:
                raise gp.PassError("needs_resident")
            p, evt, sk = ch.passed, ch.event, ch.guest_sk
            renew = ch.for_npub is not None
            renew_name = ch.for_name
        if self.npub_live(p.parent_npub, now):
            raise gp.PassError("already_here")           # one npub, one name: never a second slot
        bound = self._bound_name(p.parent_npub)          # a known npub plays under its bound name
        if renew:
            # a Renew renews the row under its own name (bound, else the row's pass record's):
            # nothing the host types is read
            bound = bound or renew_name
        display = bound or (display_name or p.name).strip()
        if bound is None and not valid_board_name(display):
            raise gp.PassError("bad_name")
        if self.collides(display, p.parent_npub) and not (merge and self.board_made_name(display, p.parent_npub)):
            raise gp.PassError("name_in_use")
        entry = GuestEntry(grant_id=p.grant_id, display=display, name=p.name, parent_npub=p.parent_npub,
                           guest_pk=p.guest_pk, exp=p.exp, confirmed_ts=now, ended_ts=None)
        self._write(entry, evt, sk, stamp_consent=True, consent=p.consent, rig_pk=p.rig_pk)
        with self._lock:
            self._guests[entry.grant_id] = entry
            self._challenge = None
        self._replaced(entry.parent_npub, evt, now)
        return entry

    def confirm_household(self, nonce: str, approver: str, display_name: str | None, now: float,
                          merge: bool = False) -> GuestEntry:
        """A resident tapped their name at the board (the board-screen route checked that `approver`
        is one). Writes household/<grant_id>.json (0600) and drops the challenge."""
        with self._lock:
            ch = self._challenge
            # like the host's Add: once a pass arrived in time, a late tap still counts
            if ch is None or ch.nonce != nonce or ch.passed is None:
                raise gp.PassError("nothing_arrived")
            if not ch.household:
                raise gp.PassError("not_household")
            p, evt, sk = ch.passed, ch.event, ch.guest_sk
        if self.npub_live(p.parent_npub, now):
            raise gp.PassError("already_here")
        bound = self._bound_name(p.parent_npub)          # a known npub moves in under its bound name
        display = bound or (display_name or p.name).strip()
        if bound is None and not valid_board_name(display):
            raise gp.PassError("bad_name")
        if self.member_collides(display, p.parent_npub):
            raise gp.PassError("name_in_use")
        if bound is None and self.local_name(display) and not merge:
            # never merged by default: the board asked, and nobody chose "same person"
            raise gp.PassError("local_name")
        entry = GuestEntry(grant_id=p.grant_id, display=display, name=p.name, parent_npub=p.parent_npub,
                           guest_pk=p.guest_pk, exp=None, confirmed_ts=now, ended_ts=None, approved_by=approver)
        self._write(entry, evt, sk, stamp_consent=True, consent=p.consent, rig_pk=p.rig_pk)
        with self._lock:
            self._household[entry.grant_id] = entry
            self._slot_keys[entry.grant_id] = (nonce, ch.host_key)
            self._challenge = None
        self._write_slot_key(entry.grant_id, nonce, ch.host_key)
        self.supersede(p.parent_npub, now)
        self._replaced(entry.parent_npub, evt, now)
        return entry

    def supersede(self, npub: str, now: float) -> int:
        """The person behind `npub` is on this board again (a new household pass, or their own key
        file): a pass of theirs set aside as another board's ends (the record stays), so nobody asks
        them to scan any more. Returns how many ended."""
        with self._lock:
            gone = [g.grant_id for g in self._household.values()
                    if g.aside == "other_board" and g.ended_ts is None and g.parent_npub == npub]
        for gid in gone:
            self.end(gid, now)
        return len(gone)

    def end(self, grant_id: str, now: float) -> GuestEntry | None:
        """Ends the pass now (a guest's or a member's): the guest key is deleted, the record stays."""
        with self._lock:
            g = self._guests.get(grant_id) or self._household.get(grant_id)
        if g is None:
            return None
        rec = self._prior(grant_id, g.permanent)
        evt = rec.get("event")
        ended = dataclasses.replace(g, ended_ts=now)
        self._write(ended, evt if isinstance(evt, dict) else None, None)
        if g.permanent:
            self._drop_slot_key(grant_id)
        with self._lock:
            (self._household if g.permanent else self._guests)[grant_id] = ended
        # A pass set aside here names another board: this K does not end it.
        if g.aside is None and isinstance(evt, dict) and self.on_pass_ended is not None:
            self.on_pass_ended(evt, now)
        return ended

    def end_by_parent(self, grant_id: str, signer_hex: str, event_id: str, now: float) -> GuestEntry:
        """The phone ended its own pass with a signed event (gp.check_end has checked its shape and
        signature). Only the pass's parent may; each event works once."""
        from trainer.identity import bech32_encode
        with self._lock:
            self._ended_events = {k: t for k, t in self._ended_events.items() if now - t <= END_REPLAY_S}
            if event_id in self._ended_events:
                raise gp.PassError("replayed")
            g = self._guests.get(grant_id) or self._household.get(grant_id)
        if g is None:
            raise gp.PassError("unknown_pass")
        try:
            signer = bech32_encode("npub", bytes.fromhex(signer_hex))
        except ValueError:
            raise gp.PassError("bad_event") from None
        if signer != g.parent_npub:
            raise gp.PassError("wrong_signer")
        with self._lock:
            self._ended_events[event_id] = now
        if g.ended_ts is not None:
            return g
        ended = self.end(grant_id, now)
        if ended is None:
            raise gp.PassError("unknown_pass")
        return ended

    def aside_venue(self, grant_id: str) -> str | None:
        """The venue of a household pass kept aside here because it names another board, or None.
        Lets that pass's own phone end it with an event signed for its venue (routes.guest)."""
        g = self._household.get(grant_id or "")
        if g is None or g.aside != "other_board":
            return None
        return _venue((self._read(g.grant_id, True) or {}).get("event"))

    def rename(self, grant_id: str, display: str) -> GuestEntry | None:
        """The player of a live pass changed their board name: the record's `display` moves, the
        signed `name` and the pass stay as signed (the guest key and the event are kept as they are)."""
        with self._lock:
            g = self._guests.get(grant_id or "") or self._household.get(grant_id or "")
        if g is None:
            return None
        rec = self._prior(g.grant_id, g.permanent)
        sk = rec.get("guest_sk")
        moved = dataclasses.replace(g, display=display.strip())
        self._write(moved, rec.get("event"), bytes.fromhex(sk) if isinstance(sk, str) and sk else None)
        with self._lock:
            (self._household if g.permanent else self._guests)[g.grant_id] = moved
        return moved

    def remember_end(self, event_id: str, now: float) -> bool:
        """True when this end-event id was already used (within END_REPLAY_S). Records it otherwise."""
        if not isinstance(event_id, str) or not event_id:
            return False
        with self._lock:
            self._ended_events = {k: t for k, t in self._ended_events.items() if now - t <= END_REPLAY_S}
            if event_id in self._ended_events:
                return True
            self._ended_events[event_id] = now
        return False

    def entry_by_event(self, event_id: str) -> GuestEntry | None:
        """The guest or household pass whose signed event has this id."""
        if not isinstance(event_id, str) or not event_id:
            return None
        with self._lock:
            rows = (*self._guests.values(), *self._household.values())
        for g in rows:
            evt = (self._read(g.grant_id, g.permanent) or {}).get("event")
            if isinstance(evt, dict) and evt.get("id") == event_id:
                return g
        return None

    def stored_events(self) -> builtins.list[dict]:
        """Every signed pass still on disk (guests and household), live or ended."""
        with self._lock:
            rows = (*self._guests.values(), *self._household.values())
        out: builtins.list[dict] = []
        for g in rows:
            evt = (self._read(g.grant_id, g.permanent) or {}).get("event")
            if isinstance(evt, dict):
                out.append(evt)
        return out

    def needs_rescan_key(self, display: str) -> bool:
        """A phone Home pass marked because the board key it named was replaced."""
        m = self.member(display)
        if m is None:
            return False
        rec = self._read(m.grant_id, True)
        return isinstance(rec, dict) and rec.get("rescan_key") is True

    def mark_rescan_key(self, grant_id: str) -> None:
        """Keep the Home-pass record and set `rescan_key`. The signed event is unchanged."""
        g = self.entry(grant_id)
        if g is None or not g.permanent:
            return
        rec = self._prior(grant_id, True)
        rec["rescan_key"] = True
        self._dump_household(grant_id, rec)

    def needs_rescan_app(self, display: str) -> bool:
        """A live Home pass with empty content, signed before this key was first shown.

        A pass signed at or after that time is a deliberate play-only choice. No record,
        an unreadable record, or one that names another pubkey: no prompt. The key
        file's creation time is not a substitute.
        """
        m = self.member_active(display)
        if m is None or not m.permanent:
            return False
        rec = self._read(m.grant_id, True)
        if not isinstance(rec, dict) or rec.get("rescan_app_dismissed") is True:
            return False
        if rec.get("consent") is True:
            return False
        evt = rec.get("event")
        if not isinstance(evt, dict) or evt.get("content") != "":
            return False
        created = evt.get("created_at")
        if type(created) is not int:
            return False
        root = self.root if isinstance(getattr(self, "root", None), str) else ""
        if not root:
            return False
        shown = rig_key.current_advertised_at(root)
        if shown is None:
            return False
        return created < shown

    def dismiss_rescan_app(self, grant_id: str) -> bool:
        """Remember Not now on this Home pass. The signed event is unchanged."""
        g = self.entry(grant_id)
        if g is None or not g.permanent:
            return False
        rec = self._prior(grant_id, True)
        if not rec:
            return False
        rec["rescan_app_dismissed"] = True
        self._dump_household(grant_id, rec)
        return True

    def _dump_household(self, grant_id: str, rec: dict) -> None:
        os.makedirs(self.household_dir, mode=0o700, exist_ok=True)
        path = self._path(grant_id, True)
        tmp = path + ".tmp"
        fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(rec, f)
        os.replace(tmp, path)

    def _replaced(self, npub: str, evt: dict | None, now: float) -> None:
        cb = self.on_pass_replaced
        if cb is None:
            return
        kept = evt.get("id") if isinstance(evt, dict) else ""
        cb(npub, kept if isinstance(kept, str) else "", now)

    def event(self, grant_id: str) -> dict | None:
        """The pass as its phone signed it (public: no key in it), or None. An upload of a pass game
        carries it as the player's delegation."""
        with self._lock:
            g = self._guests.get(grant_id or "") or self._household.get(grant_id or "")
        if g is None:
            return None
        evt = (self._read(g.grant_id, g.permanent) or {}).get("event")
        return evt if isinstance(evt, dict) else None

    def entry(self, grant_id: str) -> GuestEntry | None:
        """The pass with this grant id (a guest's or a household one), live or not."""
        with self._lock:
            return self._guests.get(grant_id) or self._household.get(grant_id)

    def need_rescan(self) -> int:
        """How many people have a household pass from another board here that was never ended:
        each needs to scan once on this board ("this board has a new ID")."""
        return len({g.parent_npub for g in self._household.values()
                    if g.aside == "other_board" and g.ended_ts is None})

    def member(self, display: str) -> GuestEntry | None:
        """The newest household pass under this board name, live or not."""
        key = normalize_player(display or "")
        hits = [g for g in self._household.values() if normalize_player(g.display) == key
                and not self._retired(key, g.parent_npub)]
        return max(hits, key=lambda g: g.confirmed_ts) if hits else None

    def member_active(self, display: str, now: float | None = None,
                      started_ts: float | None = None) -> GuestEntry | None:
        """The household member under this board name whose pass is live — or was when the game
        being played STARTED (a member removed mid-game finishes it as themselves)."""
        now = time.time() if now is None else now
        key = normalize_player(display or "")
        for g in self._household.values():
            if normalize_player(g.display) != key or g.aside is not None:
                continue                         # a set-aside pass was never live here: no grace
            if g.live(now) or (started_ts is not None and g.ended_ts is not None and started_ts < g.ended_ts):
                return g
        return None

    def members(self, now: float) -> builtins.list[GuestEntry]:
        """The live household passes, oldest first."""
        return sorted((g for g in self._household.values() if g.live(now)), key=lambda g: g.confirmed_ts)

    def live_guests(self, now: float) -> builtins.list[GuestEntry]:
        """The live guest passes, oldest first."""
        return sorted((g for g in self._guests.values() if g.live(now)), key=lambda g: g.confirmed_ts)

    def active(self, display_or_npub: str, now: float | None = None,
               started_ts: float | None = None) -> GuestEntry | None:
        """The guest with this board name (or parent npub) whose pass covers `now` — or, given the
        start of the game being played, whose pass was live when that game STARTED: a game running
        when a pass ends may finish with the guest still themselves ("played, not
        uploaded"). Callers that START something never pass started_ts."""
        now = time.time() if now is None else now
        key = normalize_player(display_or_npub or "")
        for g in self._guests.values():
            if normalize_player(g.display) != key and g.parent_npub != display_or_npub:
                continue
            if g.live(now):
                return g
            if started_ts is not None and started_ts < self._end(g):
                return g
        return None

    def last_of(self, display: str) -> GuestEntry | None:
        """The newest pass under this board name, a guest's or a household one, ended ones too."""
        key = normalize_player(display or "")
        with self._lock:
            hits = [g for g in (*self._guests.values(), *self._household.values())
                    if normalize_player(g.display) == key]
        return max(hits, key=lambda g: g.confirmed_ts, default=None)

    def passes_of(self, npub: str | None) -> builtins.list[GuestEntry]:
        """Every pass this Player ID signed for this board, ended ones too."""
        with self._lock:
            return [g for g in (*self._guests.values(), *self._household.values())
                    if npub and g.parent_npub == npub]

    @staticmethod
    def _end(g: GuestEntry) -> float:
        exp = float("inf") if g.exp is None else float(g.exp)
        return exp if g.ended_ts is None else min(exp, float(g.ended_ts))

    def ended_at(self, display: str) -> float | None:
        """When the newest pass under this board name ended (None while it is live or unknown)."""
        g = self.by_display(display)
        if g is None or g.live(time.time()):
            return None
        return self._end(g)

    def by_display(self, display: str) -> GuestEntry | None:
        """The newest pass under this board name, live or not."""
        key = normalize_player(display or "")
        hits = [g for g in self._guests.values() if normalize_player(g.display) == key
                and not self._retired(key, g.parent_npub)]
        return max(hits, key=lambda g: g.confirmed_ts) if hits else None

    def list(self, now: float) -> builtins.list[dict]:   # the method's name shadows the builtin here
        """Every pass on this board, guests and household, oldest first (`permanent` tells them apart)."""
        both = (*self._guests.values(), *self._household.values())
        return [g.view(now) for g in sorted(both, key=lambda g: g.confirmed_ts)]

    def load_all(self) -> None:
        loaded: dict[bool, dict[str, GuestEntry]] = {False: {}, True: {}}
        for permanent in (False, True):
            try:
                names = os.listdir(self.household_dir if permanent else self.dir)
            except OSError:
                names = []
            for n in names:
                if not n.endswith(".json"):
                    continue
                rec = self._read(n[:-5], permanent)
                if not rec:
                    continue
                try:
                    if bool(rec.get("permanent")) != permanent:
                        continue                         # a file in the wrong folder is not trusted
                    aside = None
                    if permanent:
                        # a pass counts only on its venue; fail closed when it cannot be read
                        venue = _venue(rec.get("event"))
                        aside = ("no_venue" if venue is None else None if venue == self.rig_id
                                 else "restart" if venue == self.pending_rig_id else "other_board")
                    loaded[permanent][rec["grant_id"]] = GuestEntry(
                        grant_id=rec["grant_id"], display=rec["display"], name=rec["name"],
                        parent_npub=rec["parent_npub"], guest_pk=rec["guest_pk"],
                        exp=None if permanent else int(rec["exp"]),
                        confirmed_ts=float(rec["confirmed_ts"]), ended_ts=rec.get("ended_ts"),
                        approved_by=rec.get("approved_by"), aside=aside)
                except (KeyError, TypeError, ValueError):
                    continue
        with self._lock:
            self._guests, self._household = loaded[False], loaded[True]
        self._load_slot_keys()

    # ── files ─────────────────────────────────────────────────────────────────────────────────
    def _slot_key_path(self, grant_id: str) -> str:
        safe = "".join(c for c in grant_id if c in "0123456789abcdef")
        return os.path.join(self.household_dir, ".slot-" + safe)

    def _write_slot_key(self, grant_id: str, nonce: str, host_key: str) -> None:
        os.makedirs(self.household_dir, mode=0o700, exist_ok=True)
        path = self._slot_key_path(grant_id)
        fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"nonce": nonce, "host_key": host_key}, f)

    def _drop_slot_key(self, grant_id: str) -> None:
        with self._lock:
            self._slot_keys.pop(grant_id, None)
        try:
            os.unlink(self._slot_key_path(grant_id))
        except OSError:
            pass

    def _load_slot_keys(self) -> None:
        found: dict[str, tuple[str, str]] = {}
        try:
            names = os.listdir(self.household_dir)
        except OSError:
            names = []
        for n in names:
            if not n.startswith(".slot-"):
                continue
            grant_id = n[len(".slot-"):]
            try:
                with open(os.path.join(self.household_dir, n)) as f:
                    rec = json.load(f)
                nonce, key = rec.get("nonce"), rec.get("host_key")
            except (OSError, ValueError, AttributeError):
                continue
            if isinstance(nonce, str) and isinstance(key, str) and grant_id in self._household:
                found[grant_id] = (nonce, key)
        with self._lock:
            self._slot_keys = found

    def _path(self, grant_id: str, permanent: bool = False) -> str:
        return os.path.join(self.household_dir if permanent else self.dir,
                            "%s.json" % "".join(c for c in grant_id if c in "0123456789abcdef"))

    def _read(self, grant_id: str, permanent: bool = False) -> dict | None:
        try:
            with open(self._path(grant_id, permanent)) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def _prior(self, grant_id: str, permanent: bool) -> dict:
        """Keys already on disk worth keeping. A missing file, or JSON that is not an object,
        is nothing to keep: a list or a string must not raise, and is not carried forward."""
        rec = self._read(grant_id, permanent)
        return rec if isinstance(rec, dict) else {}

    def _known_rig_pk(self) -> str | None:
        """The public key already on disk, or None. Does not create a key. A store built without
        ``__init__`` (a test of one offer) has no root and no key."""
        root = getattr(self, "root", None)
        if not isinstance(root, str) or not root:
            return None
        try:
            key = rig_key.load(root)
        except (OSError, ValueError):
            return None
        return key.pubkey if key is not None else None

    def drop_displaced_challenge(self) -> bool:
        """Drop an open slot that named a key other than the one now on disk.

        The next slot advertises the key on disk. A slot that already names that key stays.
        The secret is not logged.
        """
        current = self._known_rig_pk()
        with self._lock:
            ch = self._challenge
            if ch is None or ch.rig_pk == current:
                return False
            self._challenge = None
            return True

    def _write(self, g: GuestEntry, event: dict | None, guest_sk: bytes | None, *,
               stamp_consent: bool = False, consent: bool = False, rig_pk: str | None = None) -> None:
        """Rewrite one record. The fields set here always win; every other key already on disk
        is kept, so a later version's fields survive end and rename. A prior value that is not
        an object is nothing to keep.

        ``consent`` and ``rig_pk`` are written only when the host confirms the pass. End and
        rename leave whatever was already there, including a value this version did not write."""
        os.makedirs(self.household_dir if g.permanent else self.dir, mode=0o700, exist_ok=True)
        owned = {"grant_id", "display", "name", "parent_npub", "guest_pk", "exp", "confirmed_ts",
                 "ended_ts", "event", "guest_sk"}
        if g.permanent:
            owned |= {"permanent", "approved_by"}
        prior = self._prior(g.grant_id, g.permanent)
        rec = {k: v for k, v in prior.items() if k not in owned}
        rec.update(grant_id=g.grant_id, display=g.display, name=g.name, parent_npub=g.parent_npub,
                   guest_pk=g.guest_pk, exp=g.exp, confirmed_ts=g.confirmed_ts, ended_ts=g.ended_ts,
                   event=event, guest_sk=guest_sk.hex() if guest_sk else None)
        if stamp_consent:
            rec["consent"] = bool(consent)
            rec["rig_pk"] = rig_pk
        if g.permanent:
            rec.update(permanent=True, approved_by=g.approved_by)
        path = self._path(g.grant_id, g.permanent)
        tmp = path + ".tmp"
        fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)   # 0600 from the first byte
        with os.fdopen(fd, "w") as f:
            json.dump(rec, f)
        os.replace(tmp, path)
