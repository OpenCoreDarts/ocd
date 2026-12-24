from trainer.games.base import Throw
from trainer.games.multiplayer import MultiPlayer


def _t(score, sector, ring):
    return Throw(score, sector, ring, 0.0, 0.0)


def _legged(start=40, legs=1):
    return MultiPlayer.init_from("x01", ["Ann", "Bob"], {"start": start},
                                 legs_to_win=legs, elo=True, name="match501")


def test_name_is_match501_not_x01():
    assert _legged().name == "match501"           # attribution key — must NOT be x01


def test_switch_on_third_dart_inside_apply_throw():
    g = _legged(start=180)
    g.apply_throw(_t("S1", 1, "single"))
    g.apply_throw(_t("S1", 1, "single"))
    assert g.current_player == "Ann"
    g.apply_throw(_t("S1", 1, "single"))          # 3rd dart -> switch INSIDE apply_throw
    assert g.current_player == "Bob"


def test_new_visit_noop_after_full_visit():
    g = _legged(start=180)
    for _ in range(3):
        g.apply_throw(_t("S1", 1, "single"))
    assert g.current_player == "Bob"
    g.new_visit()                                  # already switched -> no-op
    assert g.current_player == "Bob"


def test_checkout_ends_leg_and_match():
    g = _legged(start=40, legs=1)                  # D20 checks out 40
    g.apply_throw(_t("D20", 20, "double"))
    assert g.is_over is True
    assert g.result == ("Ann", "Bob")


def test_throw_context_has_h2h_fields():
    ctx = _legged(start=32).throw_context()
    assert ctx["thrower"] == "Ann" and ctx["opponent_remaining"] == 32
    assert "pressure" in ctx and ctx["at_double"] is True


def test_state_has_match501_shape():
    s = _legged().state()
    for k in ("players", "remaining", "legs", "current", "current_player", "legs_to_win",
              "darts", "winner", "is_over", "start", "out"):
        assert k in s
    assert s["start"] == 40 and s["out"] == "double"


def test_display_current_holds_on_thrower_until_pull():
    """The turn indicator must not flip on the 3rd dart while the darts are
    still in the board. `cur` rotates there (load-bearing turn logic); `display_current` is the
    UI's player and holds on the thrower until new_visit() — the pull."""
    g = _legged()
    for _ in range(3):
        g.apply_throw(_t("S20", 20, "single"))
    assert g.cur == 1                                  # turn logic rotated (unchanged)
    assert g.display_current == 0                      # display holds on the thrower
    assert g.state()["display_current"] == 0
    assert g.state()["display_current_player"] == "Ann"
    assert g.scoreboard()["label"].startswith("Ann")   # the big score is the thrower's
    g.new_visit()                                      # the PULL
    assert g.display_current == 1                      # now show the next player
    assert g.state()["display_current_player"] == "Bob"


def test_display_current_follows_cur_after_short_visit_commit():
    """A short/busted visit passes the turn via commit_visit_end (Confirm-time) — display still
    holds on the thrower until the pull, then follows."""
    g = _legged()
    g.apply_throw(_t("S20", 20, "single"))             # one dart, then the visit ends short
    g.commit_visit_end()                               # Confirm: turn passes, darts still standing
    assert g.cur == 1
    assert g.display_current == 0                      # still the thrower's board
    g.new_visit()
    assert g.display_current == 1
