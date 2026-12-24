"""Guest pass rules.

A guest pass is a NIP-01 event the visitor's phone signs with their own key: "this board's guest
key may play and write stats as me until <exp>". The board made the guest key and the nonce, so it
can rebuild the whole event from its own challenge plus the few fields the phone sends back
(`rebuild`), then check it (`check`). The event id hashes exact bytes: the tag order below is
shared with the phone page and the app, and pinned by tests/fixtures/pass_vectors.json.

A household pass is the same event with `["length","permanent"]` in
place of `expiration`: valid on this one board until it is ended. Only the household route accepts
one (`check(.., allow_permanent=True)`); the guest route refuses it as `length_not_offered`.

Ending a pass from the phone is a second event, NIP-98 shaped (`check_end`).

A household pass stored in a backup is checked by `check_stored`, not by `check`. No route calls
`check_stored`. `check` with no `rig_pk` still requires empty content (a released board, and an
App 1.18–1.19 play-only pass). `check` given this board's key follows the consent rule: empty content is
play-only, consent for that key is accepted, another key is `wrong_rig_key`, and a pass signed
by the board's own key is `rig_key_as_player` whatever the content. `check_board_resident` is
the internal board-resident path. It is never mounted on HTTP.

Pure: no I/O, no clock (callers pass `now`)."""
from __future__ import annotations

import hashlib
import re
import struct
from dataclasses import dataclass

KIND_PASS = 31210            # an addressable event (30000-39999): it needs the `d` tag, which it has
MAX_GUEST_S = 24 * 3600 + 300  # "Tonight" or "24 hours", plus 5 min for clocks that disagree
CLOCK_SKEW_S = 300             # how far ahead of the board a phone's clock may be
PERMANENT = ["length", "permanent"]   # a household pass's length tag, in place of `expiration`

KIND_END = 27235               # NIP-98 HTTP auth: "end this pass", signed by the pass's parent
END_PATH = "/api/guest/v1/end"
END_SKEW_S = 120               # an end event's created_at must be this close to the board's clock

_SCOPES = (["scope", "play"], ["scope", "stats:write"])


class PassError(ValueError):
    """A pass that is refused; `code` is the machine-readable reason (never echoes input)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class StoredContentUnknown(Exception):
    """A stored household pass verified, and its content is a string this version does not restore.

    Not a PassError. `check` never raises it. A backup import leaves that one record out.
    """


# A later trainer signs this into a household pass. This version restores the record and does not read it.
_CONSENT_CONTENT = re.compile(r"^ocd-consent:v1:[0-9a-f]{64}$")


@dataclass(frozen=True)
class Pass:
    grant_id: str
    parent_npub: str
    guest_pk: str
    rig_id: str
    exp: int | None          # None: a household pass, valid until it is ended
    name: str
    created_at: int
    consent: bool = False       # True: content is ocd-consent:v1: for this board's key
    rig_pk: str | None = None   # that key when consent is True; None for a play-only pass

    @property
    def permanent(self) -> bool:
        return self.exp is None


def check_digits(guest_pk_hex: str, nonce_hex: str, rig_id: str, grant_id: str) -> str:
    """The four digits the board and the phone both show, so the host can see it is the same pass."""
    msg = "ocd-pass-check-v1:%s:%s:%s:%s" % (guest_pk_hex.lower(), nonce_hex.lower(), rig_id, grant_id.lower())
    return "%04d" % (struct.unpack(">I", hashlib.sha256(msg.encode("utf-8")).digest()[:4])[0] % 10000)


def build_tags(grant_id: str, guest_pk_hex: str, rig_id: str, exp: int | None, name: str,
               nonce_hex: str) -> list:
    """The canonical tag list, in the one order every implementation uses. `exp=None` is a household
    pass: `["length","permanent"]` stands where `expiration` would."""
    length = list(PERMANENT) if exp is None else ["expiration", str(int(exp))]
    return [["d", grant_id], ["guest", guest_pk_hex], ["venue", rig_id], length,
            list(_SCOPES[0]), list(_SCOPES[1]), ["name", name], ["nonce", nonce_hex]]


def rebuild(challenge: dict, answer: dict) -> dict:
    """The full signed event from the board's own challenge (grant_id, guest_pk, rig_id, nonce) and
    the phone's answer (pubkey, created_at, exp, name, sig). The id is computed, never taken.
    For a household challenge (`challenge["household"]`) the answer carries no `exp`: the board
    puts `length permanent` in itself, and an `exp` the answer may hold is not read.

    ``answer["c"]`` is consent only when it is exactly the integer 1 and the challenge carries a
    ``rig_pk`` string: content is then ``ocd-consent:v1:`` plus that key. ``true`` does not count.
    Anything else leaves content empty (a play-only pass, including today's answers with no ``c``)."""
    from trainer.ocd_verify import RulesError, rebuild_answer
    try:
        return rebuild_answer(challenge, answer)
    except RulesError as e:
        raise ValueError(e.code) from None


def _require_signed_pass(evt: dict) -> None:
    """The event is a signed pass, or PassError. Content is not looked at here."""
    from trainer.identity import verify_event
    if not isinstance(evt, dict) or not verify_event(evt):
        raise PassError("bad_event")
    if evt.get("kind") != KIND_PASS:
        raise PassError("wrong_kind")


def _pass_from_tags(evt: dict, *, rig_id: str, guest_pk_hex: str, nonce_hex: str, now: float,
                    allow_permanent: bool) -> Pass:
    """From the tag list through a Pass. The same checks `check` runs after the content line,
    in the same order, so a pass that is wrong in several ways still gets today's refusal code."""
    from trainer.identity import bech32_encode
    tags = evt.get("tags")
    if not isinstance(tags, list) or len(tags) != 8 or not all(isinstance(t, list) and len(t) == 2 for t in tags):
        raise PassError("bad_tags")
    permanent = tags[3][0] == "length"
    if permanent and not allow_permanent:
        raise PassError("length_not_offered")      # a household pass, on the guest route
    names = [t[0] for t in tags]
    if names != ["d", "guest", "venue", "length" if permanent else "expiration", "scope", "scope", "name", "nonce"] \
            or tags[4] != _SCOPES[0] or tags[5] != _SCOPES[1] \
            or not (tags[3] == PERMANENT if permanent else str(tags[3][1]).isdigit()):
        raise PassError("bad_tags")                # "permanent" is the one length there is
    grant_id, guest, venue, name, nonce = tags[0][1], tags[1][1], tags[2][1], tags[6][1], tags[7][1]
    exp = None if permanent else int(tags[3][1])
    if not str(name).strip():
        raise PassError("empty_name")
    if venue != rig_id:
        raise PassError("wrong_venue")
    if guest != guest_pk_hex:
        raise PassError("wrong_guest")
    if nonce != nonce_hex:
        raise PassError("wrong_nonce")
    created = int(evt["created_at"])
    if exp is None:
        # a household pass ends only when it is ended — but it is not dated ahead of the board either
        if created > now + CLOCK_SKEW_S:
            raise PassError("bad_created")
        return Pass(grant_id=grant_id, parent_npub=bech32_encode("npub", bytes.fromhex(evt["pubkey"])),
                    guest_pk=guest, rig_id=venue, exp=None, name=str(name).strip(), created_at=created)
    if not created < exp <= created + MAX_GUEST_S:
        raise PassError("bad_expiry")
    # ...and against the BOARD's clock: a pass dated a month ahead would otherwise be
    # live for a month. A phone a few minutes off still works.
    if created > now + CLOCK_SKEW_S or exp > now + MAX_GUEST_S:
        raise PassError("bad_expiry")
    if exp <= now:
        raise PassError("expired")
    return Pass(grant_id=grant_id, parent_npub=bech32_encode("npub", bytes.fromhex(evt["pubkey"])),
                guest_pk=guest, rig_id=venue, exp=exp, name=str(name).strip(), created_at=created)


def _pass_of(view: object) -> Pass:
    """A verifier PassView as this module's Pass. ``consent`` is the key, or None for play-only."""
    from trainer.identity import bech32_encode
    from trainer.ocd_verify import PassView
    if not isinstance(view, PassView):
        raise PassError("bad_event")
    consented = view.consent
    return Pass(
        grant_id=view.grant_id,
        parent_npub=bech32_encode("npub", bytes.fromhex(view.signer)),
        guest_pk=view.guest, rig_id=view.venue, exp=view.expires_at, name=view.name,
        created_at=view.created_at, consent=consented is not None, rig_pk=consented,
    )


def check(evt: dict, *, rig_id: str, guest_pk_hex: str, nonce_hex: str, now: float,
          allow_permanent: bool = False, rig_pk: str | None = None) -> Pass:
    """The pass, or PassError(code). The caller supplies what the board itself issued.
    `allow_permanent` is set by the household route only: a `length permanent` pass is refused
    everywhere else (`length_not_offered`).

    Without `rig_pk` (a released board, or a caller that does not know K) content must be empty.
    With this board's key, the answer is `ocd_verify.check_pass(path="lan")`: empty content is
    play-only (`consent=False`); consent for this key sets `consent=True` and `rig_pk` to that
    key; another key is `wrong_rig_key`; a pass signed by K is `rig_key_as_player` on every
    content, including an empty one. A stored backup record is `check_stored`, never this."""
    if not rig_pk:
        _require_signed_pass(evt)
        if evt.get("content") != "":
            raise PassError("bad_event")
        return _pass_from_tags(evt, rig_id=rig_id, guest_pk_hex=guest_pk_hex, nonce_hex=nonce_hex,
                               now=now, allow_permanent=allow_permanent)
    from trainer.ocd_verify import RulesError, check_pass
    try:
        view = check_pass(
            evt, path="lan", rig_pk=rig_pk, rig_id=rig_id, now=now,
            guest_pk=guest_pk_hex, nonce=nonce_hex, allow_permanent=allow_permanent,
        )
    except RulesError as e:
        raise PassError(e.code) from None
    return _pass_of(view)


def check_board_resident(evt: dict, *, rig_pk: str, rig_id: str) -> Pass:
    """A board self-issued resident pass, or PassError(code).

    The same rule as `ocd_verify.check_pass(path="board_resident")`. Internal: no route calls
    this, and a LAN `check` refuses the same event (`wrong_guest`, because the guest tag is K)."""
    from trainer.ocd_verify import RulesError, check_pass
    try:
        view = check_pass(evt, path="board_resident", rig_pk=rig_pk, rig_id=rig_id)
    except RulesError as e:
        raise PassError(e.code) from None
    return _pass_of(view)


def check_stored(evt: dict, *, rig_id: str, guest_pk_hex: str, nonce_hex: str, now: float,
                 grant_id: str, parent_npub: str) -> Pass:
    """A household pass as stored in a backup. Same signature and tag checks as `check` with
    `allow_permanent`, then the record binding, and only then the content: empty or a consent
    line restores; any other string raises StoredContentUnknown. A pass that does not verify
    raises PassError, never StoredContentUnknown. No route calls this."""
    _require_signed_pass(evt)
    p = _pass_from_tags(evt, rig_id=rig_id, guest_pk_hex=guest_pk_hex, nonce_hex=nonce_hex,
                        now=now, allow_permanent=True)
    if not p.permanent or p.grant_id != grant_id or p.parent_npub != parent_npub:
        raise PassError("bad_event")
    content = evt.get("content")
    if content == "" or (isinstance(content, str) and _CONSENT_CONTENT.fullmatch(content)):
        return p
    if isinstance(content, str):
        raise StoredContentUnknown("unknown_content")
    raise PassError("bad_event")


def check_end(evt: object, *, rig_id: str, urls: set, now: float) -> tuple[str, str]:
    """"End this pass", signed by its parent: a NIP-98 event (kind 27235) with the tags `u` (this
    board's own end address), `method` POST, `d` (the grant id) and `venue` (this board's rig id),
    each exactly once, in any order; empty content; `created_at` within END_SKEW_S of the board's
    clock. Returns (grant_id, the signer's x-only pubkey hex), or PassError(code). Whether the
    signer is the pass's parent, and whether the event was used before, is the store's to check."""
    from trainer.identity import verify_event
    if not isinstance(evt, dict):
        raise PassError("bad_event")
    if not verify_event(evt):
        raise PassError("bad_event")
    if evt.get("kind") != KIND_END:
        raise PassError("wrong_kind")
    tags = evt.get("tags")
    if not isinstance(tags, list) or not all(isinstance(t, list) and len(t) >= 2 for t in tags):
        raise PassError("bad_tags")
    want = ("u", "method", "d", "venue")
    found: dict[str, str] = {}
    for t in tags:
        if t[0] in want:
            if t[0] in found:
                raise PassError("bad_tags")
            found[t[0]] = str(t[1])
    if set(found) != set(want) or found["method"] != "POST" or evt.get("content") != "":
        raise PassError("bad_tags")
    if found["u"] not in urls:
        raise PassError("wrong_url")
    if found["venue"] != rig_id:
        raise PassError("wrong_venue")
    if abs(int(evt["created_at"]) - now) > END_SKEW_S:
        raise PassError("stale")
    return found["d"], str(evt["pubkey"]).lower()
