"""The offline and online score cards are ONE layout ("i want both uis always
to be in sync"). They are two components — the offline .pcard (render.ts paint501 /
paintMultiplayer) and the online .mu-seat (index.html) — so the layout lives in ONE rule
set keyed on shared role classes: .sc-card > .sc-name / .sc-score / .sc-meta. These tests fail when
either card loses a role class, or when a component-specific layout creeps back into the tablet
rule, which is how the two drifted apart (the name moved left of the score online only, 0.10.28).
"""
import re
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "ui"
INDEX = (UI / "index.html").read_text()
RENDER = (UI / "src" / "app" / "render.ts").read_text()
# The card's layout moved to the shared stylesheet (one rule set with ocdarts.com).
CSS = (UI / "styles" / "custom.css").read_text() + "\n" + (UI / "styles" / "match-ui.css").read_text()


def _tablet_block() -> str:
    m = re.search(r"@media \(orientation:portrait\) and \(min-width:600px\)\{(.*?)\n\}", CSS, re.S)
    assert m, "the tablet-portrait block of custom.css is missing"
    return m.group(1)


def test_the_online_card_carries_the_shared_role_classes():
    seats = re.findall(r'<div class="([^"]*mu-seat[^"]*)" data-mu-seat="[01]">(.*?)\n        </div>', INDEX, re.S)
    assert len(seats) == 2, "both online seats"
    for cls, body in seats:
        assert "sc-card" in cls.split()
        assert re.search(r'class="[^"]*\bsc-name\b[^"]*" data-mu="player-name"', body)
        assert re.search(r'class="[^"]*\bsc-score\b[^"]*" data-mu="remaining"', body)
        assert re.search(r'class="[^"]*\bsc-meta\b[^"]*" data-mu="avg"', body)
        assert re.search(r'class="[^"]*\bsc-legs\b[^"]*" data-mu="legs"', body)


def test_the_offline_cards_carry_the_shared_role_classes():
    # paintMultiplayer, paint501, paintPinSniper, paintBeatScore and paintScram
    # each build one card
    assert len(re.findall(r"'<div class=\"pcard sc-card'", RENDER)) == 5
    assert len(re.findall(r'pcard-name sc-name', RENDER)) == 5
    assert len(re.findall(r'pcard-score sc-score', RENDER)) == 5
    assert 'mp-avg sc-meta' in RENDER


def test_the_layout_is_one_rule_for_both_cards_on_every_tier():
    shared = r':is\(\.pcards\[data-n="1"\],\.pcards\[data-n="2"\],#match-ui-root\) \.sc-card'
    for part in ("{display:grid", ">.sc-name{", ">.sc-meta{", ">.sc-score{"):
        assert re.search("^" + shared + re.escape(part), CSS, re.M), part   # top level, not in a media query
    # the tablet tier only sets the size; no per-component layout in it
    block = _tablet_block()
    assert "--card-score" in block
    assert "grid-template-areas" not in block and "player-name" not in block


# --- identical, not just alike ("both cards equal, make them identical,
# because that does not move anything"): equal widths, one score size, one turn mark, every tier

def _rules_for(selector_part: str) -> list[str]:
    return [m.group(0) for m in re.finditer(r"[^{}]*%s[^{}]*\{[^}]*\}" % re.escape(selector_part), CSS)]


def test_two_cards_are_always_equal_width():
    assert not re.search(r'\.pcards\[data-n="2"\]:has\(>\.is-turn', CSS), "the thrower's card must not widen"


def test_the_score_size_is_one_tier_variable_for_both_cards():
    assert re.search(r"\.sc-card>\.sc-score\{[^}]*font-size:var\(--card-score\)", CSS)
    # nothing else sizes a card's score: no turn-only size, no online-only size
    assert not re.search(r"\.pcard\.is-turn \.pcard-score\{", CSS)
    for r in _rules_for("[data-mu='remaining']") + _rules_for(".mu-rem") + _rules_for("#match-ui-root .sc-score"):
        assert "font-size" not in r, r


def test_the_turn_mark_and_the_waiting_card_are_one_rule():
    assert re.search(r"\.sc-card\.is-turn\{", CSS) and re.search(r"\.sc-card\.is-waiting\{", CSS)
    assert "filter:brightness(0.75)" not in RENDER, "the offline painter marks the waiting card with a class"
    assert not re.search(r"\.mu-seat\.is-turn\{", CSS) and not re.search(r"(^|[\s,])\.pcard\.is-turn\{", CSS, re.M)


ONLINE = (UI / "src" / "lib" / "online" / "online.ts").read_text()
# The online card's rows come from the shared painter (one rule set with
# ocdarts.com's match page): ui/src/matchview/card_text.ts, applied by dom_render.ts.
CARD = (UI / "src" / "matchview" / "card_text.ts").read_text()
PAINTER = (UI / "src" / "matchview" / "dom_render.ts").read_text()


def test_the_legs_stand_before_the_score_in_brackets_on_both_cards():
    """"when it shows the legs after first leg, that line gets too long. i would
    put the legs score before the score in brackets just (0) and (1) in smaller font than the score".
    One role class, one rule, both cards; never again a word on the round line."""
    assert re.search(r'class="[^"]*\bsc-legs\b[^"]*" data-mu="legs"', INDEX)
    assert "sc-legs" in RENDER
    assert "'legs ' + legsTxt" not in ONLINE
    rule = re.search(r"\.sc-card>\.sc-legs\{([^}]*)\}", CSS)
    assert rule and "var(--card-score)" in rule.group(1), "the legs are sized from the score, smaller"
    assert not re.search(r"\.sc-card>\[data-mu='legs'\]\{display:none\}", CSS)
    # no online-only rule may place or label the legs: one such rule (grid-area + a 'legs ' prefix)
    # outranked .sc-legs and put "(1)" behind the score in landscape (harness)
    assert not re.findall(r"\[data-mu='legs'\][^{]*\{", CSS), "the online card's legs follow .sc-legs only"


def test_name_round_and_average_each_have_their_own_row():
    """Same message: "the other lines, name average etc should go in their own rows". The round and
    the average are two sc-meta rows on both cards, not one 'Rd 3 · Ø 45' line."""
    assert re.search(r'class="[^"]*\bsc-meta\b[^"]*" data-mu-round', INDEX)
    assert "' · ' + avgTxt" not in ONLINE
    assert "bits.join(' · ')" not in RENDER


def test_the_visit_score_is_one_badge_in_both_cards():
    """the visit as '-N' top right, behind the number, bigger than 0.10.27's
    online badge — in BOTH cards (offline used '(45)' inside the number)."""
    assert re.search(r'class="[^"]*\bsc-visit\b[^"]*" data-mu="visit-total"', INDEX)
    assert "pcard-visit" not in RENDER and "sc-visit" in RENDER
    rule = re.search(r"\.sc-card>\.sc-visit\{([^}]*)\}", CSS)
    assert rule and "position:absolute" in rule.group(1) and "var(--card-score)" in rule.group(1)
    assert not re.search(r"\.mu-visit\{[^}]*font-size", CSS), "no online-only badge size"


def test_one_turn_message_above_the_cards():
    """the online card's own turn sentence
    ("THROW 1 · Owen to throw") repeated the turn, so the trainer hides it. The status cell is the one place that says it (test_one_status_one_grid.py)."""
    # top level, every orientation (it was hidden in portrait only, so landscape still showed it)
    assert re.search(r"^#match-ui-root \[data-mu='turn-line'\]\{display:none\}", CSS, re.M)


def test_the_name_sits_at_the_top_of_the_card():
    """the name and the legs overlapped in landscape; "can be fixed if the name is
    aligned to the top of that box". The name is row 1 at the top; round and Ø stay centred below."""
    rule = re.search(r"\.sc-card>\.sc-name\{([^}]*)\}", CSS)
    assert rule and "grid-row:1" in rule.group(1) and "align-self:start" in rule.group(1)


TURN = (UI / "src" / "app" / "online_turn.ts").read_text()


def test_the_turn_banner_is_gone_and_the_status_cell_says_the_turn():
    """The turn is said once, by the
    status cell. The banner over the panel that said it too (and kept a fixed two-line height so it
    never moved the cards) is gone; app/online_turn paints the cell from turnView's `say`."""
    assert 'id="online-turn"' not in (UI / "index.html").read_text()
    assert "paintBanner" not in TURN and "t.say" in TURN


def test_the_visit_badge_is_in_front_of_the_number_on_a_phone():
    """in a phone's narrow card the number covered '-20' / 'BUST' whole, so the
    badge sits in front. Landscape tablets give it a corner of its own instead (
    test_card_badge_room); three or more landscape cards keep it in front."""
    assert re.search(r"@media \(max-width:500px\)\{\.sc-card>\.sc-visit\{z-index:2", CSS)
    assert re.search(r"@media \(orientation:landscape\)\{\.sc-card>\.sc-visit\{z-index:2", CSS)
    landscape = CSS[CSS.index("@media (min-width:501px) and (orientation:landscape)"):]
    assert "container-type:inline-size" in landscape and "grid-column:5;grid-row:1" in landscape


def test_the_landscape_card_layout_needs_container_units_or_stays_as_before():
    """'s score size is in container units. A browser without them (Chrome < 105, iOS < 16)
    would drop that size and draw the score at body-text size, so the whole block sits behind
    @supports (width:1cqw): such a browser keeps the earlier layout, badge in front, big score."""
    at = CSS.index("@media (min-width:501px) and (orientation:landscape)")
    before = CSS[:at].rstrip()
    assert before.endswith("@supports (width:1cqw){"), "the landscape card must sit inside @supports (width:1cqw)"
    assert re.search(r"@media \(orientation:landscape\)\{\.sc-card>\.sc-visit\{z-index:2", CSS[:at]), \
        "the fallback (badge in front) must stay outside the @supports block"


def test_the_offline_footer_does_not_repeat_the_legs():
    """'legs 1-0' in the footer repeated the cards' '(1)' / '(0)' - removed."""
    assert "('legs '+esc(la)" not in RENDER



def test_every_offline_card_shows_its_round():
    """the one-player card had no round (it sat in the status bar) while the
    two-player and online cards carry it. paintMultiplayer draws the 1- and N-player cards."""
    body = RENDER[RENDER.index("function paintMultiplayer"):RENDER.index("function paint501")]
    assert "playerRoundLabel(" in body and "sc-meta" in body


def test_the_one_player_score_box_shows_its_round_above_the_average():
    """a solo game is the #objective box, not a card — it gets the round row
    too (right column, above Ø), and the status bar stops repeating it."""
    box = INDEX[INDEX.index('id="objective"'):]
    box = box[:box.index("</div>\n      <div id=\"darts\"")]
    assert box.index('id="ground"') < box.index('id="ginfo"')
    assert "$('ground')" in RENDER and "playerRoundLabel(" in RENDER


def test_who_started_the_leg_is_a_dot_without_a_word():
    """"I don't want to see break. Just who started. Like who serves in a
    tennis game." An empty marker before the name; the meaning is in title/aria only."""
    m = re.search(r"'<span class=\"pcard-first\"([^']*)'", RENDER)
    assert m, "the starter dot is gone from the match card"
    assert m.group(1).rstrip().endswith("></span>"), "the dot carries visible text: %r" % m.group(1)
    assert "break" not in m.group(1).lower()


def test_every_score_display_has_a_first9_row():
    """First 9 on every score display, a row under Ø, from dart 9."""
    seats = re.findall(r'data-mu-seat="[01]">(.*?)\n        </div>', INDEX, re.S)
    assert len(seats) == 2 and all("data-mu-f9" in body and "sc-meta" in body for body in seats)
    box = INDEX[INDEX.index('id="objective"'):]
    box = box[:box.index('<div id="darts"')]
    assert box.index('id="ginfo"') < box.index('id="gfirst9"')
    for fn in ("function paintMultiplayer", "function paint501"):
        body = RENDER[RENDER.index(fn):]
        body = body[:body.index("\nfunction ", 10)]
        assert "first9Label(" in body or "f9Row(" in body, fn
    assert "f9:" in CARD and "data-mu-f9" in PAINTER


def test_the_pass_the_board_card_shows_this_visit_too():
    """The thrower's "-N" badge on the pass-the-board card, as on
    the match and online cards."""
    body = RENDER[RENDER.index("function paintMultiplayer"):RENDER.index("function paint501")]
    assert 'class="sc-visit"' in body


def test_match_cards_show_the_whole_match_in_brackets():
    """this leg AND the whole match — "Ø 70.2 (64.8)", "F9 80.0 (77.1)"."""
    body = RENDER[RENDER.index("function paint501"):]
    body = body[:body.index("\nfunction ", 10)]
    assert "match_avg" in body and "match_first9" in body and ("matchPart(" in body or "mSpan(" in body)
    assert "function mSpan" in RENDER and "matchPart(" in RENDER
    assert "avgMatch" in CARD and "f9Match" in CARD and "cardText(" in PAINTER


def test_a_new_leg_shows_the_match_average_before_its_first_dart():
    """Harness: at the start of leg 2 the Ø row vanished while F9 showed "(167.0)"."""
    body = RENDER[RENDER.index("function paint501"):]
    assert "matchPart((s.match_avg||[])[i])" in body
    assert 'avgMatch ? "Ø" : ""' in CARD
