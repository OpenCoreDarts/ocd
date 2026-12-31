"""Pydantic request models for the trainer HTTP API (one class per POST body)."""
from typing import Literal, Optional

from pydantic import BaseModel


class Pt(BaseModel):
    x: float
    y: float


class GameNew(BaseModel):
    mode: str
    player: Optional[str] = None
    config: Optional[dict] = None
    # This screen can ask a player whether their games may leave the board: the start then waits for
    # the answer. Without it the game starts, and an unanswered player's games stay here.
    can_ask: bool = False


class GameResume(BaseModel):
    """POST /game/resume — rebuild the active free-play run from stats.db after a restart."""
    run_id: Optional[str] = None


class GameAbandon(BaseModel):
    """POST /game/abandon — drop the live game and/or mark an active stats family abandoned."""
    run_id: Optional[str] = None
    reason: str = "abandon"


class IdentityNew(BaseModel):
    player: str
    replace: bool = False


class IdentityImport(BaseModel):
    player: str
    words: str
    confirm_own_board: bool = False   # second confirmation: a raw key on a board with no ID yet


class IdentityScan(BaseModel):
    player: str
    image_b64: str        # photo of a words-QR; in-memory only — NEVER logged, NEVER persisted
    confirm_own_board: bool = False   # second confirmation: a raw key on a board with no ID yet


class IdentityScanText(BaseModel):
    player: str
    text: str             # a words-QR's text, scanned live by the tablet app — NEVER logged, NEVER persisted
    confirm_own_board: bool = False   # second confirmation: a raw key on a board with no ID yet


class IdentityForget(BaseModel):
    player: str
    # "Switch to a guest pass": the same removal, said in the decision log
    switch: bool = False


class IdentityRename(BaseModel):
    """POST /identity/rename — a player with an ID changes their board name (an alias: the old name
    stays theirs, stats.db keeps its rows)."""
    player: str
    new_name: str


class IdentityApprove(BaseModel):
    """POST /identity/approve — a resident's tap at the board. The
    import that waits for it is named by `pending_id`; the import itself never names an approver."""
    pending_id: str
    # the tapping resident's npub, from the list the board offered (an open board); a PIN-protected
    # board takes an admin's token (X-OCD-Admin) instead, and a tap approves nothing
    approver: str | None = None


class IdentityBackup(BaseModel):
    """POST /identity/backup, /identity/backup/done — "Back up your ID" for a key the board made
    when the player was added. /identity/backup asks for a one-time display
    token (`approver`: the resident who tapped their name, where someone lives); /done says the words
    are written down and needs the token that showed them, plus the `screen` secret that show
    handed only to that screen."""
    player: str
    approver: str | None = None
    token: str | None = None
    screen: str | None = None


class IdentityBackupShow(BaseModel):
    """POST /identity/backup/show — the display token, redeemed once for the 12 words."""
    token: str


class IdentityFree(BaseModel):
    """POST /identity/free — "Free this name": `approver` is the npub of the
    resident who tapped their name (none on a board where nobody lives)."""
    player: str
    approver: str | None = None


class IdentityNudge(BaseModel):
    """POST /identity/nudge — a player's answer to a Player ID nudge.
    "not_now": no Save-your-ID card for a week on this board; "words_yes" / "words_help": the
    "still have your 12 words on paper?" check was answered and is not asked again."""
    player: str
    answer: str


class RosterPlayer(BaseModel):
    """One roster name — the body of both POST /roster (add) and POST /roster/remove."""
    player: str


class Callout(BaseModel):
    """POST /caller/callouts — a player's own recording: a short 16-bit mono WAV, base64."""
    player: str
    wav: str


class RosterColor(BaseModel):
    player: str
    color: "str | None" = None    # "#rrggbb" or null to clear


class RosterCheckout(BaseModel):
    player: str
    checkout: "str | None" = None    # d20 | d16 | aggressive, or null to clear


class RosterCorrection(BaseModel):
    player: str
    style: "str | None" = None       # tap | crosshair; null with confirm null clears (the tablet's applies)
    confirm: "str | None" = None     # timeout | button


class RosterGlobal(BaseModel):
    player: str
    show: bool                       # the player's yes or no to being on the Global board


class RosterSharing(BaseModel):
    player: str
    yes: bool                        # this player's games may be sent to the stats server


class RosterStats(BaseModel):
    player: str
    enabled: bool                    # False = do not record this player's games in Stats


class GroupJoin(BaseModel):
    passphrase: str
    name: str = ""


class GroupRemove(BaseModel):
    hash: str


class PlayerGroupJoin(BaseModel):
    """A player joins a group on their Player ID screen."""
    player: str
    passphrase: str
    name: str = ""


class PlayerGroupLeave(BaseModel):
    player: str
    hash: str


class IdentityRestoreReq(BaseModel):
    player: str


class ThrowReq(BaseModel):
    confirmed_mm: Pt
    proposed_mm: Optional[Pt] = None
    source: str = "manual"
    confidence: Optional[float] = None


class CorrectReq(BaseModel):
    contact_mm: Pt
    # Optional identity guard: the target throw's PRE-correction position, as the
    # crosshair edit itself last knew it (crosshair.ts bd.XH.original). /correct 409s untouched if
    # this doesn't match what the server currently has for "the last committed throw" — protects
    # against a stale commit landing after something else already advanced past the throw this
    # edit was for (idle-commit / zombie-tab races). Omitted -> today's unguarded behavior.
    expect_mm: Optional[Pt] = None


class OrientationReq(BaseModel):
    cams: dict[int, int]    # {camera_index: confirmed sector-rotation k in 0..19 (which spoke is 20)}


class ReviewCorrectReq(BaseModel):   # batch-review: move a held dart's contact before commit
    idx: int
    contact_mm: Pt


class JoinReq(BaseModel):            # Party 501: somebody new comes into the running game
    player: str
    double_out: Optional[bool] = None   # their own rules; without them the game's
    double_in: Optional[bool] = None
    can_ask: bool = False               # as in GameNew


class SitOutReq(BaseModel):          # Party 501: this player leaves the turn order, or is back
    seat: int
    sitting: bool


class ReviewIdxReq(BaseModel):       # batch-review: remove a held dart (phantom / bounce-out)
    idx: int
    # WHY it was removed. A bounce-out is a real dart that did not stay; a PHANTOM is a dart that was
    # never thrown at all — the detector invented it. They are completely different signals and used
    # to be recorded as the same shrug. A phantom is a labelled NEGATIVE ("no dart here"), and it is
    # the only thing that can tell us where to set the confidence gate. See.
    reason: str = "remove"          # "phantom" | "bounce" | "remove"


class ReviewBounceReq(BaseModel):    # batch-review: mark a held dart as a bounce-out (no position)
    idx: Optional[int] = None       # None/len(held): the dart was never detected at all


class ReviewAddReq(BaseModel):       # batch-review: add a dart the monitor missed entirely
    contact_mm: Pt
    idx: Optional[int] = None       # WHICH slot. None/out-of-range: append (old behaviour).
    # Without this, a missed dart 2 recovered after dart 3 was detected landed at the END, so the
    # visit recorded darts 2 and 3 in swapped positions — reported from the board.
    # ReviewBounceReq has carried idx for exactly this reason; add was the odd one out.


class TournamentEntrant(BaseModel):
    name: str
    # this player's own rules, set once at entry; needs the tournament's `handicap`
    start: Optional[Literal[501, 301, 170]] = None
    out: Optional[Literal["double", "straight"]] = None


class TournamentNew(BaseModel):
    name: str
    format: str
    legs_to_win: int
    final_legs_to_win: Optional[int] = None
    ranked: bool = True
    starter_mode: Optional[str] = None
    start: Literal[501, 301, 170] = 501
    out: Literal["double", "straight"] = "double"
    handicap: bool = False
    target_games: Optional[Literal[2, 3, 4]] = None      # open pool: games each, for the estimate only
    semis: Optional[bool] = None                         # groups and finals: with semi-finals
    entrants: Optional[list[TournamentEntrant]] = None   # entered in the same step, all or none
    draw: bool = False               # they are in the order of the draw: start with them


class TournamentDraw(BaseModel):
    order: Optional[list[str]] = None


class TournamentMatchStart(BaseModel):
    slot_id: Optional[str] = None
    can_ask: bool = False            # as in GameNew


class TournamentMatchVoid(BaseModel):
    match_id: str
    running: bool = False           # void it only while it runs: a result it got meanwhile stays


class TournamentPlayoffs(BaseModel):
    """Close an open pool: a bracket of the best 2 to 8, or 0 = the leader wins now."""
    size: Literal[0, 2, 3, 4, 5, 6, 7, 8]
    legs_to_win: int
    final_legs_to_win: Optional[int] = None
    bronze: bool = False
    seeds: Optional[list[str]] = None        # who plays, best first; None = as the table has them


class TournamentFinals(BaseModel):
    """Groups and finals, once the groups are done: how the matches after them are played."""
    semis: bool
    legs_to_win: int
    final_legs_to_win: Optional[int] = None


class TournamentRetire(BaseModel):
    entrant_id: str


class TournamentAway(BaseModel):
    entrant_id: str
    away: bool


class FeedbackReq(BaseModel):        # "something's wrong", from the person at the board
    text: str = ""
    player: Optional[str] = None
    screenshot_b64: Optional[str] = None     # PNG of the screen BEFORE the dialog covered it
    client: Optional[dict] = None            # what the UI was showing (scores, slots, msg)
    quick: bool = False                      # a quick snap: no words yet, finished later on a PC
    audio_b64: Optional[str] = None          # a voice note the browser recorded (webm/ogg/mp4)
    board_mic: bool = False                  # attach the clip the board's own microphone recorded


class ClientResume(BaseModel):
    """UI woke from hidden/frozen; gap_s is how long since last successful contact."""
    gap_s: float


class ClientShown(BaseModel):
    """The UI painted a new dart (landing -> visible timing): how many darts the card
    holds now, and the state rev it drew. Both optional; the rig adds its own clock."""
    held_n: int | None = None
    rev: int | None = None
    hosted: bool | None = None          # the hosted page (the report crossed the internet)
    paint_ms: int | None = None         # rendered -> painted, on the tablet
    rtt_ms: int | None = None           # the tablet's previous report round trip
    relayed: bool | None = None         # the opponent's dart, from the hub (online), not this board's


class PhotoPrefReq(BaseModel):
    send_dart_photos: bool


class ModelSelect(BaseModel):        # follow the promoted stable head, or pin one version
    mode: Optional[str] = "stable"   # trainer.model_pref.STABLE | MANUAL
    version: Optional[str] = ""      # the UI sends null while following stable


class BackupConfig(BaseModel):
    """Settings → Backup. `dir` empty means write nothing. The directory must already exist."""
    dir: str = ""
    daily: bool = True


class BackupExport(BaseModel):
    """Export now. `keys` adds the board key, pairing and player keys (manual only, never the
    timer); `password` seals them. Never logged, never stored."""
    keys: bool = False
    password: str = ""


class BackupNudge(BaseModel):
    """The one-time "back up your players' IDs once" line in Settings → Backup: "not_now" ends it."""
    answer: str


class BackupImport(BaseModel):
    name: str                        # basename, trainer-backup-YYYYMMDD-HHMMSS[-keys].tar
    password: str = ""               # opens sealed keys; ignored for any other archive
