"""The detection meter — one definition for the board and for the hosted score check.

A leaf with no imports. The hosted copy must stay byte-for-byte identical, so
`/stats/rigs` on a board and the hosted stats route cannot drift.

It takes plain values, never rows: each side keeps its own few-line adapter.

    ok          = detected AND NOT corrected AND NOT bounced_by_player
                + auto_bounce AND NOT auto_bounce_overturned
    denominator = detected + auto_bounce + added_by_player + bounce_by_player + phantoms

A throw with no dart_origin is unstamped: counted, and on neither side. So is `unknown` (a source
the board could not name), a dart that missed the board, and a voided throw (counted once, as the
removed dart that voided it). Never a guess.
"""

SYSTEM_ORIGINS = frozenset({"detected", "auto_bounce"})
# A dart that never touched the board (review "missed the board", 0.11.43) is the player's too: no
# board could have detected it, so it is counted apart and kept OUT of the detection denominator.
MISSED_BOARD_ORIGIN = "missed_board_by_player"
PLAYER_ORIGINS = frozenset({"added_by_player", "bounce_by_player", MISSED_BOARD_ORIGIN})

LEGACY_BOUNCE_REASON = "bounce"     # the deprecated "remove as bounce" — a real dart, never a phantom
# Removed-dart reasons that are their OWN bucket, never a phantom, never in the detection denominator:
# an /undo of a throw central already had (it names the throw it voids), a held dart thrown away
# with Clear or a new game, the original of a reverted dart that was re-committed under a fresh id
# (superseded), and a dart the game refused to count. Bucketed by reason BEFORE the phantom rule.
OWN_BUCKET_REASONS = ("undone", "cleared", "superseded", "refused")

# Every count the meter reports, in the order it reports them.
COUNT_KEYS = ("detected", "detected_ok", "detected_corrected", "bounced_by_player",
              "auto_bounce", "auto_bounce_ok", "auto_bounce_overturned",
              "added_by_player", "bounce_by_player", "unknown", "unstamped",
              "phantoms", "removed_player_added", "removed_unknown", "removed_other",
              "voided", MISSED_BOARD_ORIGIN) + OWN_BUCKET_REASONS


def throw_bucket(origin, corrected, bounced_by_player, auto_bounce_overturned) -> tuple:
    """The counts one live throw adds to. `origin` is its stamped dart_origin (None/"" = unstamped),
    `corrected` the throw's corrected flag, the other two its review facts."""
    if not origin:
        return ("unstamped",)
    if origin == "detected":
        if bounced_by_player:
            return ("detected", "bounced_by_player")
        if corrected:
            return ("detected", "detected_corrected")
        return ("detected", "detected_ok")
    if origin == "auto_bounce":
        if auto_bounce_overturned:
            return ("auto_bounce", "auto_bounce_overturned")
        return ("auto_bounce", "auto_bounce_ok")
    if origin in ("added_by_player", "bounce_by_player", MISSED_BOARD_ORIGIN):
        return (origin,)            # missed_board_by_player is counted, never in the denominator
    return ("unknown",)


def is_phantom(reason, dart_origin) -> bool:
    """"a phantom is a dart that was inserted but there is none" — EVERY dart
    taken off the card is one, whatever reason the button sent ("phantom", "remove", none), except
    the deprecated reason "bounce" and the own-bucket reasons. It counts against detection when the
    SYSTEM made it; a player removing their own typed-in dart is their own slip, and an unknown
    origin stays out, as an unknown throw does."""
    return (reason != LEGACY_BOUNCE_REASON and reason not in OWN_BUCKET_REASONS
            and dart_origin in SYSTEM_ORIGINS)


def removed_bucket(reason, dart_origin) -> str:
    """The one count a removed-dart record adds to."""
    if reason in OWN_BUCKET_REASONS:
        return reason               # undone / cleared / superseded / refused: own count, never a phantom
    if is_phantom(reason, dart_origin):
        return "phantoms"
    if reason == LEGACY_BOUNCE_REASON:
        return "removed_other"
    if dart_origin in PLAYER_ORIGINS:
        return "removed_player_added"
    return "removed_unknown"


def summarize(throw_buckets, removed_buckets, n_voided: int = 0) -> dict:
    """The meter: `throw_buckets` = throw_bucket() of every live throw, `removed_buckets` =
    removed_bucket() of every removed-dart record, `n_voided` = throws a removed dart voided.
    Every part ships as a count so another cut can be recomputed."""
    c = {k: 0 for k in COUNT_KEYS}
    for keys in throw_buckets:
        for k in keys:
            c[k] += 1
    for k in removed_buckets:
        c[k] += 1
    c["voided"] += int(n_voided)
    num = c["detected_ok"] + c["auto_bounce_ok"]
    den = (c["detected"] + c["auto_bounce"] + c["added_by_player"] + c["bounce_by_player"]
           + c["phantoms"])
    return {"detection_acceptance": (num / den) if den else None,
            "numerator": num, "denominator": den, **c}
