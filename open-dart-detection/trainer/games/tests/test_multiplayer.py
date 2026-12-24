"""MultiPlayer wraps N untouched single-player games into pass-and-play. Turn rotation is on the
PULL (new_visit) for casual/accumulate modes; the 15 game classes never change."""
from trainer.games.base import Throw
from trainer.games.multiplayer import MultiPlayer


def _t(score, sector, ring):
    return Throw(score, sector, ring, 0.0, 0.0)


def _count_up_2p():
    return MultiPlayer.init_from("count_up", ["Ann", "Bob"], {"rounds": 2})


def test_construction_one_subgame_per_player():
    g = MultiPlayer.init_from("count_up", ["Ann", "Bob", "Cy"], {"rounds": 2})
    assert g.name == "count_up" and g.metric_kind == "higher_better"
    assert g.players == ["Ann", "Bob", "Cy"] and len(g.games) == 3
    assert g.cur == 0 and g.current_player == "Ann" and g.per_player_stats is True


def test_throw_routes_to_active_and_does_not_rotate_in_casual():
    g = _count_up_2p()
    g.apply_throw(_t("T20", 20, "triple"))          # Ann's dart
    assert g.cur == 0 and g.current_player == "Ann"  # apply_throw NEVER rotates in casual
    assert g.games[0].state()["score"] == 60 and g.games[1].state()["score"] == 0


def test_new_visit_rotates_to_next_player():
    g = _count_up_2p()
    for _ in range(3):
        g.apply_throw(_t("S1", 1, "single"))        # Ann's visit of 3
    g.new_visit()                                    # pull -> Bob
    assert g.cur == 1 and g.current_player == "Bob"


def test_new_visit_runs_the_subgame_hook_first():
    # bermuda HAS a new_visit (ends the round / may halve). The wrapper must call it before rotating.
    g = MultiPlayer.init_from("bermuda", ["Ann", "Bob"], {})
    g.apply_throw(_t("MISS", 20, "miss"))            # Ann, round 1 target 20, no score
    before = g.games[0].live_round
    g.new_visit()                                    # sub-game hook ends Ann's round, THEN rotate
    assert g.games[0].live_round > before            # Ann's bermuda round advanced (hook ran)
    assert g.games[0].round == g.games[0].live_round  # pull also released the held label
    assert g.current_player == "Bob"                 # and the turn rotated


def test_accumulate_is_over_only_when_all_subgames_over():
    g = _count_up_2p()                               # 2 rounds = 6 darts each
    def visit(n):
        for _ in range(3):
            g.apply_throw(_t("S%d" % n, n, "single"))
        g.new_visit()
    visit(5)
    visit(5)                               # Ann r1, Bob r1
    visit(5)
    assert g.is_over is False              # Ann done, Bob not
    visit(5)                                          # Bob done
    assert g.is_over is True


def test_standings_sorted_by_metric_kind():
    g = _count_up_2p()                                # count_up = higher_better, 2 rounds
    def visit(g, sc, sec, ring):
        for _ in range(3):
            g.apply_throw(_t(sc, sec, ring))
        g.new_visit()
    visit(g, "T20", 20, "triple")                    # Ann v1
    visit(g, "S1", 1, "single")                      # Bob v1
    visit(g, "T20", 20, "triple")                    # Ann v2 -> Ann done, 360
    visit(g, "S1", 1, "single")                      # Bob v2 -> Bob done, 6
    st = g.standings()
    assert [s["player"] for s in st] == ["Ann", "Bob"]      # higher_better -> Ann first
    assert st[0]["rank"] == 1 and st[1]["rank"] == 2
    assert "label" in st[0]


def test_state_exposes_per_player_and_standings():
    g = _count_up_2p()
    s = g.state()
    assert s["game"] == "count_up" and s["players"] == ["Ann", "Bob"]
    assert s["current"] == 0 and len(s["per_player"]) == 2
    assert "standings" in s and s["is_over"] is False


def test_delegation_current_target_and_scoreboard_follow_active():
    g = MultiPlayer.init_from("around_the_clock", ["Ann", "Bob"], {})
    assert g.current_target == 1                      # Ann's ATC target
    assert g.scoreboard()["value"] is not None


def test_race_first_finisher_does_not_end_it_midround():
    # 2-player x01 casual (start low so it finishes fast). Ann can finish; Bob can't yet.
    g = MultiPlayer.init_from("x01", ["Ann", "Bob"], {"start": 120, "double_out": False})
    # Ann: 60+60 = 120 on darts 1-2 of visit 1 -> her sub-game is over after 2 darts
    g.apply_throw(_t("T20", 20, "triple"))
    g.apply_throw(_t("T20", 20, "triple"))          # Ann at 0 -> won
    assert g.games[0].is_over is True
    assert g.is_over is False                        # NOT over — Bob hasn't had his equalizing visit
    g.new_visit()                                    # Ann pulls (visit 1 done) -> Bob
    assert g.current_player == "Bob"
    # Bob throws his visit 1
    for _ in range(3):
        g.apply_throw(_t("S1", 1, "single"))
    g.new_visit()
    assert g.is_over is True                          # both have thrown visit 1 -> equal, over


def test_race_rotation_skips_finished_players():
    g = MultiPlayer.init_from("x01", ["Ann", "Bob", "Cy"], {"start": 120, "double_out": False})
    g.apply_throw(_t("T20", 20, "triple"))
    g.apply_throw(_t("T20", 20, "triple"))  # Ann done
    g.new_visit()                                    # -> Bob (Ann finished, but round not equalized)
    assert g.current_player == "Bob"
    for _ in range(3):
        g.apply_throw(_t("S1", 1, "single"))
    g.new_visit()                                    # -> Cy (skips Ann who is finished)
    assert g.current_player == "Cy"


def test_race_standings_finishers_before_unfinished():
    g = MultiPlayer.init_from("x01", ["Ann", "Bob"], {"start": 120, "double_out": False})
    g.apply_throw(_t("T20", 20, "triple"))
    g.apply_throw(_t("T20", 20, "triple"))  # Ann 0 in 2 darts
    g.new_visit()
    for _ in range(3):
        g.apply_throw(_t("S1", 1, "single"))                          # Bob leaves 117
    g.new_visit()
    st = g.standings()
    assert st[0]["player"] == "Ann"                  # lower_better: Ann darts=2 beats Bob's unfinished


def test_race_standings_rank_a_finisher_above_a_shorter_unfinished_run():
    """A finished game: one player checked out on 78, the other was left on 283 and ranked first.

    The finisher had thrown MORE darts (47 vs 21), and standings sorted on darts alone —
    lower_better — so the player who never finished won the board. A checkout must outrank
    an unfinished run no matter how few darts that run has spent. The sibling test above
    only ever saw the case where the finisher also had the lower dart count."""
    g = MultiPlayer.init_from("x01", ["Ann", "Bob"], {"start": 12, "double_out": False})
    for _ in range(4):
        for _ in range(3):
            g.apply_throw(_t("S1", 1, "single"))      # Ann: full 3-dart visits
        g.new_visit()
        g.apply_throw(_t("S1", 1, "single"))          # Bob: pulls after one dart
        g.new_visit()
    assert g.games[0].is_over is True and g.games[0].darts == 12   # Ann OUT on 12 darts
    assert g.games[1].is_over is False and g.games[1].darts == 4   # Bob still on 8, 4 darts

    st = g.standings()
    assert st[0]["player"] == "Ann" and st[0]["rank"] == 1
    assert st[1]["player"] == "Bob" and st[1]["rank"] == 2


def _match_501(start=501):
    return MultiPlayer.init_from("x01", ["Ann", "Bob"], {"start": start},
                                 legs_to_win=3, elo=True, name="match501")


def test_legged_bust_switches_turn_on_visit_commit():
    # A bust ends the turn in real darts, but x01 emits `bust` (not `round_complete`) before the 3rd
    # dart, so _apply_legged never switched — the player was stuck until a clean pull (which can be
    # misdetected). commit_visit_end() (server calls it at Confirm) now passes the turn.
    g = _match_501(start=40)
    evs = g.apply_throw(_t("T20", 20, "triple"))          # 40 - 60 < 0 -> BUST on dart 1
    assert any(e.type == "bust" for e in evs)
    assert g.cur == 0                                      # bust alone did NOT switch (the bug)
    g.commit_visit_end()
    assert g.cur == 1                                      # visit committed -> turn passes to Bob


def test_legged_short_visit_switches_on_commit():
    g = _match_501()
    g.apply_throw(_t("T20", 20, "triple"))                # 501 -> 441
    g.apply_throw(_t("T20", 20, "triple"))                # 441 -> 381 (2 darts, no round_complete)
    assert g.cur == 0
    g.commit_visit_end()
    assert g.cur == 1


def test_legged_full_visit_commit_is_idempotent():
    g = _match_501()
    for _ in range(3):
        g.apply_throw(_t("S20", 20, "single"))            # 3 darts -> round_complete already switched
    assert g.cur == 1
    g.commit_visit_end()
    assert g.cur == 1                                      # no double switch


def test_finishing50_multiplayer_reports_round_and_darts():
    """a two players on Finishing 50 had no "Rd N · M darts" — the wrapper's state
    carried neither, so the status line had nothing to paint."""
    from trainer.games.base import Throw
    mp = MultiPlayer.init_from("finishing50", ["mära", "cat"], {})
    s = mp.state()
    assert s["round"] == 1 and s["rounds"] == 25 and s["darts"] == [0, 0]
    for _ in range(3):
        mp.apply_throw(Throw("MISS", 0, "miss"))
    mp.new_visit()                                       # pull -> cat to throw
    s = mp.state()
    assert s["current"] == 1 and s["darts"] == [3, 0] and s["round"] == 1


def _bobs_visit(g, darts):
    for d in darts:
        g.apply_throw(d)
    g.new_visit()


def test_bobs_27_standings_rank_how_far_you_got_before_points():
    """Bob's 27 ranks reach first, points as the tie-break — the same rule
    as its leaderboard. Ann banks D1 x3 (27+6 = 33), then misses: 33-4-6-8-10 = 5 survives D5,
    -12 busts her on D6 at -7. Bob hits nothing and busts on D5 at -3. Points alone would rank
    Bob (-3) above Ann (-7) — but Ann got further."""
    miss = _t("MISS", 0, "miss")
    g = MultiPlayer.init_from("bobs_27", ["Ann", "Bob"], {})
    for n in range(1, 7):                              # targets D1..D6
        ann = [_t("D1", 1, "double")] * 3 if n == 1 else [miss] * 3
        if not g.games[0].is_over:
            _bobs_visit(g, ann)
        if not g.games[1].is_over:
            _bobs_visit(g, [miss] * 3)
    a, b = g.games
    assert (a.reached, a.score) == (6, -7) and (b.reached, b.score) == (5, -3)
    assert g.is_over
    st = g.standings()
    assert [r["player"] for r in st] == ["Ann", "Bob"]
    assert st[0]["metric"] == -7.0                     # the row still SHOWS points


def test_bobs_27_standings_a_bust_does_not_jump_a_player_still_in():
    """Mid-game: Bob busted on D5, Ann is alive on D6 — 'finished first' (the race rule) would
    put Bob's bust on top. Reach ranks Ann first."""
    miss = _t("MISS", 0, "miss")
    g = MultiPlayer.init_from("bobs_27", ["Ann", "Bob"], {})
    _bobs_visit(g, [_t("D1", 1, "double")] * 3)       # Ann 33
    _bobs_visit(g, [miss] * 3)                         # Bob 25
    for _ in range(2, 6):                              # D2..D5 for both
        _bobs_visit(g, [miss] * 3)
        if not g.games[1].is_over:
            _bobs_visit(g, [miss] * 3)
    assert g.games[1].is_over and not g.games[0].is_over
    assert g.standings()[0]["player"] == "Ann"
