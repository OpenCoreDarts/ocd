"""2v2 Teams — shared side score, A1→B1→A2→B2 turns, resume parity."""
from trainer.games.base import Throw
from trainer.games.cricket import Cricket
from trainer.games.multiplayer import MultiPlayer
from trainer.games.registry import make_game
from trainer.games.teams import TeamGame, throw_order, validate_teams
from trainer.game_resume import _rebuild_game, replay_game


def T(score, sector, ring):
    return Throw(score, sector, ring)


TEAMS = [["Ann", "Cat"], ["Bob", "Dan"]]
PLAYERS = ["Ann", "Bob", "Cat", "Dan"]


def _x01(start=501, legs=1, **extra):
    cfg = {"players": list(PLAYERS), "teams": [list(t) for t in TEAMS],
           "start": start, "double_out": True, **extra}
    if legs > 1:
        return TeamGame.init_from("x01", cfg, legs_to_win=legs, elo=True, name="match501")
    return TeamGame.init_from("x01", cfg)


def _cricket(variant="score"):
    return Cricket.init({"players": list(PLAYERS), "teams": [list(t) for t in TEAMS],
                         "variant": variant})


# --- validation ----------------------------------------------------------------

def test_throw_order_is_a1_b1_a2_b2():
    assert throw_order(TEAMS) == ["Ann", "Bob", "Cat", "Dan"]


def test_validate_teams_ok():
    assert validate_teams(TEAMS, PLAYERS) == [["Ann", "Cat"], ["Bob", "Dan"]]


def test_validate_teams_rejects_bad_shapes():
    for bad in (
        None,
        [],
        [["Ann", "Cat"]],
        [["Ann"], ["Bob", "Dan"]],
        [["Ann", "Cat", "Eve"], ["Bob", "Dan"]],
        "nope",
    ):
        try:
            validate_teams(bad, PLAYERS)
            assert False, repr(bad)
        except ValueError:
            pass


def test_validate_teams_requires_four_unique_names_in_players():
    try:
        validate_teams([["Ann", "Cat"], ["Bob", "Ann"]], PLAYERS)
        assert False
    except ValueError as e:
        assert "unique" in str(e).lower() or "duplicate" in str(e).lower()
    try:
        validate_teams([["Ann", "Cat"], ["Bob", "Eve"]], PLAYERS)
        assert False
    except ValueError as e:
        assert "players" in str(e).lower()


# --- X01 engine ----------------------------------------------------------------

def test_x01_turn_order_a1_b1_a2_b2():
    g = _x01(start=180)
    assert g.current_player == "Ann"
    for _ in range(3):
        g.apply_throw(T("S20", 20, "single"))
    g.new_visit()
    assert g.current_player == "Bob"
    for _ in range(3):
        g.apply_throw(T("S20", 20, "single"))
    g.new_visit()
    assert g.current_player == "Cat"
    for _ in range(3):
        g.apply_throw(T("S20", 20, "single"))
    g.new_visit()
    assert g.current_player == "Dan"


def test_x01_shared_team_score():
    """Ann and Cat share Team A's remaining — Bob's visit does not touch it."""
    g = _x01(start=501)
    for _ in range(3):
        g.apply_throw(T("T20", 20, "triple"))   # Ann −180 → Team A 321
    g.new_visit()
    assert g.team_scores() == [321, 501]
    for _ in range(3):
        g.apply_throw(T("S20", 20, "single"))   # Bob −60 → Team B 441
    g.new_visit()
    assert g.team_scores() == [321, 441]
    for _ in range(3):
        g.apply_throw(T("S20", 20, "single"))   # Cat −60 → Team A 261
    g.new_visit()
    assert g.team_scores() == [261, 441]
    assert g.current_player == "Dan"


def test_x01_events_name_the_individual_thrower():
    g = _x01(start=501)
    evs = g.apply_throw(T("S20", 20, "single"))
    assert any(e.type == "score_update" and e.payload.get("player") == "Ann" for e in evs)


def test_x01_state_exposes_teams_and_per_team_scoreboard():
    g = _x01(start=501)
    g.apply_throw(T("S20", 20, "single"))
    st = g.state()
    assert st["teams"] == TEAMS
    assert st["current_team"] == 0
    assert st["current_player"] == "Ann"
    assert "per_team" in st and len(st["per_team"]) == 2
    assert st["per_team"][0]["players"] == ["Ann", "Cat"]
    assert st["per_team"][1]["players"] == ["Bob", "Dan"]
    assert st["remaining"] == [481, 501] or st["per_team"][0]["score"] == 481


def test_legged_x01_alternates_starting_team_and_partner():
    """Leg openers: A1, B1, A2, B2 — every seat opens once across four legs."""
    g = _x01(start=40, legs=5)
    openers = []
    for _ in range(4):
        openers.append(g.current_player)
        g.apply_throw(T("D20", 20, "double"))   # checkout → next leg
        assert not g.is_over
    assert openers == ["Ann", "Bob", "Cat", "Dan"]
    assert g.legs == [2, 2]


def test_match501_registry_honours_teams():
    g = make_game("match501", {
        "players": PLAYERS, "teams": TEAMS, "legs": 2, "start": 501, "ranked": False,
    })
    assert isinstance(g, TeamGame)
    assert g.current_player == "Ann"
    assert g.legs_to_win == 2


# --- Cricket -------------------------------------------------------------------

def test_cricket_turn_order_and_shared_marks():
    g = _cricket("score")
    assert g.current_player == "Ann"
    assert len(g.marks) == 2 and len(g.points) == 2
    g.apply_throw(T("S20", 20, "single"))
    assert g.marks[0][0] == 1
    assert g.marks[1][0] == 0
    # finish Ann's visit
    g.apply_throw(T("MISS", 0, "miss"))
    g.apply_throw(T("MISS", 0, "miss"))
    assert g.current_player == "Bob"
    g.apply_throw(T("D20", 20, "double"))
    assert g.marks[1][0] == 2
    # Cat adds to Team A's 20 (shared with Ann)
    g.apply_throw(T("MISS", 0, "miss"))
    g.apply_throw(T("MISS", 0, "miss"))
    assert g.current_player == "Cat"
    g.apply_throw(T("S20", 20, "single"))
    assert g.marks[0][0] == 2


def test_cricket_cutthroat_coerced_to_score_for_teams():
    g = Cricket.init({"players": PLAYERS, "teams": TEAMS, "variant": "cutthroat"})
    assert g.variant == "score"
    assert g.teams == TEAMS


def test_cricket_state_exposes_teams():
    st = _cricket().state()
    assert st["teams"] == TEAMS
    assert st["current_team"] == 0
    assert st["current_player"] == "Ann"
    assert len(st["per_team"]) == 2


def test_cricket_score_update_names_thrower():
    g = _cricket()
    evs = g.apply_throw(T("S20", 20, "single"))
    assert evs[0].payload["player"] == "Ann"


# --- resume --------------------------------------------------------------------

def test_rebuild_game_x01_teams():
    cfg = {"players": PLAYERS, "teams": TEAMS, "start": 501}
    g = _rebuild_game("x01", cfg)
    assert isinstance(g, TeamGame)
    assert g.players == ["Ann", "Bob", "Cat", "Dan"]


def test_rebuild_game_cricket_teams():
    cfg = {"players": PLAYERS, "teams": TEAMS, "variant": "score"}
    g = _rebuild_game("cricket", cfg)
    assert getattr(g, "teams", None) == TEAMS
    assert g.current_player == "Ann"


def test_replay_x01_teams_matches_live():
    cfg = {"players": PLAYERS, "teams": TEAMS, "start": 501}
    throws = []
    # Ann T20×3, Bob S20×3, Cat S20×3
    for rnd, ring, score in (
        (1, "triple", "T20"), (1, "triple", "T20"), (1, "triple", "T20"),
        (2, "single", "S20"), (2, "single", "S20"), (2, "single", "S20"),
        (3, "single", "S20"), (3, "single", "S20"), (3, "single", "S20"),
    ):
        throws.append({"round_idx": rnd, "dart_in_visit": 1, "score": score,
                       "sector": 20, "ring": ring, "x_mm": 0.0, "y_mm": 0.0, "voided": 0})
    g = replay_game("x01", cfg, throws)
    st = g.state()
    # Casual rotation is on new_visit between rounds — after Cat's visit, still Cat until pull.
    assert st["current_player"] == "Cat"
    assert st["remaining"] == [261, 441]


def test_ffa_four_still_uses_multiplayer_without_teams():
    """Without config.teams, 4-player x01 stays FFA MultiPlayer (independent scores)."""
    g = MultiPlayer.init_from("x01", PLAYERS, {"start": 501})
    assert not isinstance(g, TeamGame)
    assert len(g.games) == 4


def test_leg_starter_selects_opening_seat():
    g = TeamGame.init_from(
        "x01",
        {"players": PLAYERS, "teams": TEAMS, "start": 40},
        legs_to_win=3, elo=True, name="match501", leg_starter=2,
    )
    assert g.current_player == "Cat"
    assert g.leg_starter == 2
    g.apply_throw(T("D20", 20, "double"))
    assert g.current_player == "Dan"          # next opener in the %4 cycle


def test_stats_off_aligned_when_wire_players_are_team_grouped():
    """Team-grouped players + Cat OFF must stay on Cat after throw-order remap.
    (The pipeline's reading of it, seat_stats_off, is tested in trainer/tests/test_teams_stats_off.py:
    this file runs in CI's core job, which has no OpenCV.)"""
    wire = ["Ann", "Cat", "Bob", "Dan"]       # team A then team B — not throw order
    cfg = {
        "players": wire, "teams": TEAMS, "start": 501,
        "stats_off": [False, True, False, False],   # Cat OFF at wire index 1
    }
    g = TeamGame.init_from("x01", cfg)
    assert g.players == ["Ann", "Bob", "Cat", "Dan"]
    assert g.config["stats_off"] == [False, False, True, False]


def test_stamp_checkout_style_reaches_a2_side_game(tmp_path):
    from trainer.roster import Roster
    r = Roster(str(tmp_path))
    r.remember("Cat")
    r.set_checkout("Cat", "d16")
    g = _x01(start=501)
    # Advance to Cat (seat 2): Ann visit + pull, Bob visit + pull
    for _ in range(2):
        for _ in range(3):
            g.apply_throw(T("S1", 1, "single"))
        g.new_visit()
    assert g.cur == 2 and g.current_player == "Cat"
    r.stamp_game(g, "Cat")
    assert g.checkout_style == "d16"
    assert g.games[0].checkout_style == "d16"   # Team A side (cur % 2 == 0)


def test_resume_tiv_safe_when_cat_mid_visit():
    """Service resume used games[cur] — seats 2/3 IndexError on TeamGame (review Critical)."""
    cfg = {"players": PLAYERS, "teams": TEAMS, "start": 501}
    throws = []
    # Full Ann + Bob visits, then Cat one dart mid-visit
    for rnd, n in ((1, 3), (2, 3), (3, 1)):
        for i in range(n):
            throws.append({"round_idx": rnd, "dart_in_visit": i + 1, "score": "S20",
                           "sector": 20, "ring": "single", "x_mm": 0.0, "y_mm": 0.0, "voided": 0})
    g = replay_game("x01", cfg, throws)
    assert g.cur == 2 and g.current_player == "Cat"
    assert len(g.games) == 2
    # The install path must index the active SIDE, not the seat.
    sub = g.games[g.cur % len(g.games)]
    assert int(getattr(sub, "dart_in_visit", 0) or 0) == 1
    assert g.dart_in_visit == 1
