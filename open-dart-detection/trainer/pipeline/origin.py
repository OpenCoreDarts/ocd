"""Who made a dart — the one derivation.

A leaf with no imports: the slim two-board image and every record path can carry it.

`dart_origin` names who CREATED the dart; the two review facts say what the player did to it,
judged on its FINAL state:

  detected          the detector proposed it (model / step3)
  auto_bounce       the rig recorded a bounce-out from motion (auto-bounce, or a parked one)
  added_by_player   the player typed it in with a position (review add, or /throw by hand)
  bounce_by_player  the player pressed Bounce with no dart on the card
  missed_board_by_player  the player said the dart never touched the board:
                    a dart of the visit that no board could detect — outside detection's denominator
  unknown           a source this table does not know — never guessed (fail closed)

  bounced_by_player       a DETECTED dart the player turned into a bounce-out (no position left)
  auto_bounce_overturned  an AUTO_BOUNCE that ends with a position: a real dart on the board that
                          detection failed to place. Keyed on the position, not the bounce flag —
                          a parked out-of-turn bounce is re-held without the flag.
"""

DETECTED_SOURCES = frozenset({"model", "step3"})
AUTO_BOUNCE_SOURCES = frozenset({"auto-bounce", "out-of-turn"})
PLAYER_SOURCES = frozenset({"manual-add", "manual"})
MISSED_BOARD_SOURCE = "missed-board"

ORIGINS = ("detected", "auto_bounce", "added_by_player", "bounce_by_player",
           "missed_board_by_player", "unknown")
FACT_KEYS = ("dart_origin", "bounced_by_player", "auto_bounce_overturned")


def origin_facts(source, bounce, has_position) -> dict:
    """{"dart_origin", "bounced_by_player", "auto_bounce_overturned"} for a dart as it is now."""
    src = str(source or "")
    if src in DETECTED_SOURCES:
        origin = "detected"
    elif src in AUTO_BOUNCE_SOURCES:
        origin = "auto_bounce"
    elif src in PLAYER_SOURCES:
        origin = "bounce_by_player" if (bounce and not has_position) else "added_by_player"
    elif src == MISSED_BOARD_SOURCE:
        # a tap that gives it a position afterwards makes it a dart the player added after all
        origin = "added_by_player" if has_position else "missed_board_by_player"
    else:
        origin = "unknown"
    return {"dart_origin": origin,
            "bounced_by_player": origin == "detected" and bool(bounce) and not has_position,
            "auto_bounce_overturned": origin == "auto_bounce" and bool(has_position)}
