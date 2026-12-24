"""Board-wide aggregates from local stats.db."""
from trainer.stats.board import build_board_stats
from trainer.stats.store import StatsStore


def _throw(store, run_id, n=1, *, score="T20", sector=20, ring="triple",
           corrected=False, model_version="m1", proposed=True, voided=False,
           context=None, x=0.0, y=103.0, px=None, py=None):
    proposed_mm = None
    if proposed:
        proposed_mm = {"x": px if px is not None else x, "y": py if py is not None else y}
    tid = store.add_throw(
        run_id=run_id, round_idx=1, dart_in_visit=n, captured_ts=1000.0 + n,
        score=score, sector=sector, ring=ring, x_mm=x, y_mm=y,
        proposed_mm=proposed_mm, source="model" if proposed else "manual",
        corrected=corrected, late_add=False, context=context or {},
        model_version=model_version)
    if voided:
        store.void_last_throw(run_id)
    return tid


def test_empty_board(tmp_path):
    s = StatsStore(str(tmp_path))
    body = build_board_stats(s)
    assert body["totals"]["throws"] == 0 and body["totals"]["games"] == 0
    assert body["by_mode"] == [] and body["by_model"] == [] and body["players"] == []
    s.close()


def test_by_mode_and_players(tmp_path):
    s = StatsStore(str(tmp_path))
    s.new_game("r1", "x01", {}, "ann", "rig", 1.0)
    _throw(s, "r1", 1)
    _throw(s, "r1", 2)
    s.finish_game("r1", 2.0, 15.0, "lower_better", {})
    s.new_game("r2", "count_up", {}, "bob", "rig", 3.0)
    _throw(s, "r2", 1, model_version="m2")
    s.finish_game("r2", 4.0, 100.0, "higher_better", {})

    body = build_board_stats(s)
    assert body["totals"]["games"] == 2
    assert body["totals"]["finished"] == 2
    assert body["totals"]["throws"] == 3
    assert body["totals"]["players"] == 2

    modes = {r["mode"]: r for r in body["by_mode"]}
    assert modes["x01"]["games"] == 1 and modes["x01"]["throws"] == 2
    assert modes["x01"]["finished"] == 1 and modes["x01"]["abandoned"] == 0
    assert modes["count_up"]["games"] == 1 and modes["count_up"]["throws"] == 1
    assert body["totals"]["corrected"] == 0
    assert body["totals"]["model_throws"] == 3
    assert body["totals"]["acceptance"] == 1.0

    players = {p["player"]: p for p in body["players"]}
    assert players["ann"]["throws"] == 2 and players["ann"]["games"] == 1
    assert players["bob"]["throws"] == 1
    s.close()


def test_model_ranking_and_voided_excluded(tmp_path):
    s = StatsStore(str(tmp_path))
    s.new_game("r1", "x01", {}, "ann", "rig", 1.0)
    # m-good: 2 accepted
    _throw(s, "r1", 1, model_version="m-good", corrected=False)
    _throw(s, "r1", 2, model_version="m-good", corrected=False)
    # m-bad: 1 accepted, 1 corrected (fix 10mm)
    _throw(s, "r1", 3, model_version="m-bad", corrected=False)
    _throw(s, "r1", 4, model_version="m-bad", corrected=True, x=0.0, y=113.0,
           px=0.0, py=103.0)
    # voided — must not count
    _throw(s, "r1", 5, model_version="m-good", voided=True)
    # manual (no proposal) — volume only, not model ranking
    _throw(s, "r1", 6, proposed=False, model_version=None)

    body = build_board_stats(s)
    assert body["totals"]["throws"] == 5   # voided excluded
    models = {m["model_version"]: m for m in body["by_model"]}
    assert set(models) == {"m-good", "m-bad"}
    assert models["m-good"]["throws"] == 2 and models["m-good"]["acceptance"] == 1.0
    assert models["m-bad"]["throws"] == 2 and models["m-bad"]["acceptance"] == 0.5
    assert models["m-bad"]["median_fix_mm"] == 10.0
    # ranked: m-good (100%) before m-bad (50%), both early (n<20)
    assert body["by_model"][0]["model_version"] == "m-good"
    s.close()


def test_thrower_credited_on_shared_run(tmp_path):
    s = StatsStore(str(tmp_path))
    s.new_game("match", "match501", {}, "ann", "rig", 1.0)
    _throw(s, "match", 1, context={"thrower": "Bob"})
    _throw(s, "match", 2, context={"thrower": "Ann"})

    body = build_board_stats(s)
    players = {p["player"]: p for p in body["players"]}
    assert players["bob"]["throws"] == 1
    assert players["ann"]["throws"] == 1
    s.close()


def test_darts_scored_with_the_second_look_serving_get_their_own_model_row(tmp_path):
    """A version's numbers never mix darts with and without the second look."""
    from trainer.stats.board import build_board_stats as bbs
    from trainer.stats.store import StatsStore
    s = StatsStore(str(tmp_path))
    s.new_game("r1", "x01", {"start": 501}, "ann", "rig", 1.0)
    for i in range(4):
        ctx = {"arb": {"refiner": {"mode": "serve" if i >= 2 else "shadow", "served": False}}}
        s.add_throw(run_id="r1", round_idx=1, dart_in_visit=1, captured_ts=2.0 + i, score="T20", sector=20,
                    ring="triple", x_mm=0, y_mm=103, proposed_mm={"x": 0, "y": 103}, source="model",
                    corrected=(i == 0), late_add=False, context=ctx, model_version="m1")
    rows = {(r["model_version"], r["second_look"]): r for r in bbs(s)["by_model"]}
    assert rows[("m1", False)]["throws"] == 2 and rows[("m1", False)]["acceptance"] == 0.5
    assert rows[("m1", True)]["throws"] == 2 and rows[("m1", True)]["acceptance"] == 1.0


def test_each_player_counts_the_finished_games_they_threw_in(tmp_path):
    """Stats opens on the active player only when they have a finished game here; the
    second seat of a shared match run owns no games row and still counts it."""
    s = StatsStore(str(tmp_path))
    s.new_game("match", "match501", {}, "ann", "rig", 1.0)
    _throw(s, "match", 1, context={"thrower": "Bob"})
    _throw(s, "match", 2, context={"thrower": "Ann"})
    s.finish_game("match", 2.0, 1.0, "lower_better", {})
    s.new_game("open", "x01", {}, "cid", "rig", 3.0)
    _throw(s, "open", 1)
    players = {p["player"]: p for p in build_board_stats(s)["players"]}
    assert (players["ann"]["finished"], players["bob"]["finished"], players["cid"]["finished"]) == (1, 1, 0)
    s.close()
