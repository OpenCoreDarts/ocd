"""Post-game recap aggregates — PDC match avg (incl. bounce), median fix-mm, small-n early."""
from trainer.stats.store import StatsStore
from trainer.stats import recap


def _setup_x01(tmp_path, throws, player="ann", mode="x01", run="run-1",
               model="m1", summary=None):
    s = StatsStore(str(tmp_path))
    s.new_game(run, mode, {"start": 501, "double_out": True}, player, "rig", 1000.0)
    for i, t in enumerate(throws, 1):
        ctx = t.get("context") or {}
        s.add_throw(
            run_id=run, round_idx=1 + (i - 1) // 3, dart_in_visit=1 + (i - 1) % 3,
            captured_ts=1000.0 + i, score=t["score"], sector=t.get("sector", 20),
            ring=t.get("ring", "triple"),
            x_mm=t.get("x", 0.0) if not t.get("bounce") else None,
            y_mm=t.get("y", 103.0) if not t.get("bounce") else None,
            proposed_mm=t.get("proposed"), source=t.get("source", "model"),
            corrected=t.get("corrected", False), late_add=False, context=ctx,
            bounce=t.get("bounce", False), model_version=t.get("model", model))
    s.finish_game(run, 2000.0, float(len(throws)), "lower_better",
                  summary or {"game": "x01", "darts": len(throws), "three_dart_avg": 0,
                              "start": 501, "finish": 40, "out": "double", "won": True})
    return s


def test_match_avg_includes_bounce_as_a_dart(tmp_path):
    # 3 darts: T20 (60) + T20 (60) + bounce MISS (0) => points 120 / 3 * 3 = 120.0
    # summary deliberately lacks three_dart_avg: this test pins the THROW-DERIVED fallback
    # (hero prefers the game's own summary average when present — bust-correct by construction).
    s = _setup_x01(tmp_path, summary={"game": "x01", "darts": 3}, throws=[
        {"score": "T20", "proposed": {"x": 0, "y": 103}},
        {"score": "T20", "proposed": {"x": 0, "y": 103}},
        {"score": "MISS", "ring": "miss", "bounce": True, "x": None, "y": None,
         "proposed": {"x": 10, "y": 10}},
    ])
    block = recap.build_recap(s, "run-1")["by_player"]["ann"]
    assert block["hero"]["value"] == 120.0
    assert block["hero"]["label"] == "3-dart avg"


def test_an_x01_result_says_how_many_darts_the_finish_took(tmp_path):
    """The big number stays the 3-dart average. Under it, how many darts the finish
    took. On 501 a 9 is perfect, 10–13 very good, 14–18 very good for an amateur; a longer
    leg, a start this reading does not know, or a leg that was not finished is the count only.
    A match is one line per leg, and a leg this player did not check out is never praised."""
    def say(n, start=501, finished=True):
        return recap.finish_lines([{"score": "T20"}] * n, start,
                                  {"finish": 40} if finished else {})

    assert say(9) == ["9 darts · perfect"]
    assert say(10) == ["10 darts · very good"]
    assert say(13) == ["13 darts · very good"]
    assert say(14) == ["14 darts · very good for an amateur"]
    assert say(18) == ["18 darts · very good for an amateur"]
    assert say(19) == ["19 darts"]
    assert say(8) == ["8 darts"]                          # shorter than a perfect leg
    assert say(9, finished=False) == ["9 darts"]          # the same nine, not checked out
    assert say(6, start=301) == ["6 darts · perfect"]
    assert say(12, start=701) == ["12 darts · perfect"]
    assert say(15, start=901) == ["15 darts · perfect"]
    assert say(9, start=201) == ["9 darts"]               # a start this reading does not know
    assert recap.finish_lines([], 501, {}) == []          # nothing thrown: no sentence
    assert recap.finish_lines([{"score": "T20"}] * 9, None, {"finish": 40}) == \
        ["9 darts · perfect"]                             # no start stored: 501

    won = [{"score": "T20", "context": {"won": True}}]
    eight = [{"score": "T20"}] * 8
    s = _setup_x01(tmp_path, eight + won, run="nine",
                   summary={"game": "x01", "darts": 9, "start": 501, "finish": 40, "out": "double"})
    hero = recap.build_recap(s, "nine")["by_player"]["ann"]["hero"]
    assert hero["label"] == "3-dart avg" and hero["darts"] == 9
    assert hero["finish_read"] == ["9 darts · perfect"]

    # a bounce counts: eight scoring darts and one bounce that checks out is still nine
    bounce = [{"score": "MISS", "ring": "miss", "bounce": True, "context": {"won": True}}]
    assert recap.finish_lines(eight + bounce, 501, {"finish": 50}) == ["9 darts · perfect"]

    legs = (
        [{"score": "T20", "round_idx": i // 3, "context": {"leg": 1}} for i in range(17)]
        + [{"score": "D16", "ring": "double", "round_idx": 5,
            "context": {"leg": 1, "leg_won": True}}]
        + [{"score": "S20", "round_idx": 6 + i // 3, "context": {"leg": 2}} for i in range(9)]
    )
    # A won leg is "won in N darts"; a leg
    # this player did not check out has no dart count — nine darts they did not finish is not
    # perfect, and is not a nine-dart leg at all. Leg 2 is the last and nobody won it: open.
    assert recap.finish_lines(legs, 501, {}) == [
        "Leg 1 · won in 18 darts · very good for an amateur · Ø 175.3",
        "Leg 2 · not finished · 321 left · Ø 60.0",
    ]
    report = recap.match_report(["ann"], {"ann": legs}, {"players": ["ann"], "start": 501})
    assert report["players"][0]["legs_read"] == [
        "Leg 1 · won in 18 darts · very good for an amateur · Ø 175.3",
        "Leg 2 · not finished · 321 left · Ø 60.0",
    ]


def _leg(n, leg, *, won=False, at=0, hit=0, thrower=None, left_after=None):
    """`n` darts of one leg, 20s; the last `at` of them at a double, the last one checking out
    when `won` (then `hit` is 1)."""
    out: list[dict] = []
    for i in range(n):
        c: dict = {"leg": leg}
        if thrower:
            c["thrower"] = thrower
        if i >= n - at:
            c["at_double"] = True
        if won and i == n - 1:
            c["leg_won"] = True
        out.append({"score": "D10" if (won and i == n - 1) else "S20",
                    "round_idx": 100 * leg + i // 3, "context": c})
    if left_after is not None:
        out[-1]["context"]["remaining_after"] = left_after
    return out


def test_a_lost_leg_never_reads_as_a_finish():
    """Ann finished leg 1 in 24 darts, bob had thrown 23
    when that leg ended. Bob's 23 is darts THROWN, not a finish — beside "24 darts" it read as the better
    leg. Bob's leg says lost, what was left, and the darts at a double; it has no dart count."""
    ann = _leg(24, 1, won=True, at=3)
    bob = _leg(23, 1, at=5, left_after=32)
    rep = recap.match_report(["ann", "bob"], {"ann": ann, "bob": bob},
                             {"players": ["ann", "bob"], "start": 501, "winner": "ann"})
    a, b = rep["players"]
    assert a["leg_rows"] == [{"leg": 1, "result": "won", "darts": 24, "avg": a["leg_rows"][0]["avg"],
                              "hit": 1, "at": 3, "read": "Leg 1 · won in 24 darts"}]
    assert b["leg_rows"][0]["result"] == "lost"
    assert b["leg_rows"][0]["left"] == 32
    assert "darts" not in b["leg_rows"][0]                       # no darts-to-finish for a lost leg
    assert b["legs_read"] == ["Leg 1 · lost · 32 left · Ø %s · checkout 0 of 5" % b["leg_rows"][0]["avg"]]
    assert "23" not in b["legs_read"][0]
    assert a["legs_read"][0].startswith("Leg 1 · won in 24 darts")
    assert a["fastest_leg"] == 24 and b["fastest_leg"] is None      # only won legs count
    # bob's own result (the hero) says the same, from his stream and the match's winner
    hero_rows = recap.leg_rows(bob, 501, {"winner": "ann"}, "bob")
    assert [r["result"] for r in hero_rows] == ["lost"] and "darts" not in hero_rows[0]


def test_the_hero_lost_last_leg_matches_the_table_when_the_summary_has_no_winner(tmp_path):
    """The match table already knows another seat closed the last leg (`won_by_others`).
    The hero used to call `leg_rows` without that set, so a last leg this player did not
    check out stayed "not finished · N left" whenever the summary had no winner string.
    A finished lost last leg reads "lost · N left"; a leg nobody won still reads
    "not finished · N left"."""
    s = StatsStore(str(tmp_path))
    s.new_game("m501-hero", "match501", {}, "ann", "rig", 1.0)
    # Ann checks out leg 1; Bob threw and had 32 left. Summary names no winner.
    throws = (
        [("ann", t) for t in _leg(24, 1, won=True, at=3)]
        + [("bob", t) for t in _leg(23, 1, at=5, left_after=32)]
    )
    for i, (name, t) in enumerate(throws, 1):
        ctx = dict(t.get("context") or {})
        ctx["thrower"] = name
        s.add_throw(run_id="m501-hero", round_idx=1 + (i - 1) // 3, dart_in_visit=1 + (i - 1) % 3,
                    captured_ts=1.0 + i, score=t["score"], sector=20,
                    ring="double" if t["score"].startswith("D") else "single",
                    x_mm=0.0, y_mm=103.0, proposed_mm={"x": 0.0, "y": 103.0},
                    source="model", corrected=False, late_add=False, context=ctx,
                    model_version="m1")
    s.finish_game("m501-hero", 500.0, 0.0, "higher_better",
                  {"game": "match501", "players": ["ann", "bob"], "legs": [1, 0],
                   "start": 501, "out": "double"})
    body = recap.build_recap(s, "m501-hero")
    bob = body["by_player"]["bob"]["hero"]
    assert bob["leg_rows"][0]["result"] == "lost"
    assert bob["leg_rows"][0]["left"] == 32
    assert bob["leg_rows"][0]["read"] == "Leg 1 · lost · 32 left"
    assert "darts" not in bob["leg_rows"][0]
    assert bob["finish_read"][0].startswith("Leg 1 · lost · 32 left")
    table = {p["name"]: p for p in body["match"]["players"]}
    assert table["bob"]["leg_rows"][0]["read"] == bob["leg_rows"][0]["read"]

    # Nobody checked the last leg out: still "not finished", on the hero and the table.
    open_s = StatsStore(str(tmp_path / "open"))
    open_s.new_game("m501-open", "match501", {}, "ann", "rig", 1.0)
    open_throws = (
        [("ann", t) for t in _leg(9, 1, left_after=321)]
        + [("bob", t) for t in _leg(9, 1, left_after=321)]
    )
    for i, (name, t) in enumerate(open_throws, 1):
        ctx = dict(t.get("context") or {})
        ctx["thrower"] = name
        open_s.add_throw(run_id="m501-open", round_idx=1 + (i - 1) // 3,
                         dart_in_visit=1 + (i - 1) % 3, captured_ts=1.0 + i,
                         score=t["score"], sector=20, ring="single",
                         x_mm=0.0, y_mm=103.0, proposed_mm={"x": 0.0, "y": 103.0},
                         source="model", corrected=False, late_add=False, context=ctx,
                         model_version="m1")
    open_s.finish_game("m501-open", 500.0, 0.0, "higher_better",
                       {"game": "match501", "players": ["ann", "bob"], "legs": [0, 0],
                        "start": 501, "out": "double"})
    open_body = recap.build_recap(open_s, "m501-open")
    for name in ("ann", "bob"):
        row = open_body["by_player"][name]["hero"]["leg_rows"][0]
        assert row["result"] == "open"
        assert row["read"] == "Leg 1 · not finished · 321 left"
        table_row = {p["name"]: p for p in open_body["match"]["players"]}[name]["leg_rows"][0]
        assert table_row["read"] == row["read"]


def test_in_a_team_match_a_leg_the_partner_finished_is_not_lost():
    """2v2: ann finishes leg 1 for the team; the partner cat did not lose it."""
    ann = _leg(24, 1, won=True, at=3, thrower="ann")
    cat = _leg(21, 1, at=2, thrower="cat", left_after=40)
    bob = _leg(23, 1, at=5, thrower="bob", left_after=32)
    dan = _leg(21, 1, thrower="dan", left_after=90)
    summary = {"players": ["ann", "bob", "cat", "dan"], "teams": [["ann", "cat"], ["bob", "dan"]],
               "start": 501, "winner": "ann"}
    rep = recap.match_report(["ann", "bob", "cat", "dan"],
                             {"ann": ann, "bob": bob, "cat": cat, "dan": dan}, summary)
    by = {p["name"]: p["leg_rows"][0] for p in rep["players"]}
    # the leg is the team's: the darts of one of them are not what it took
    assert by["ann"]["result"] == "won" and "darts" not in by["ann"]
    assert by["ann"]["read"] == "Leg 1 · finished for the team"
    assert by["cat"]["result"] == "won" and "darts" not in by["cat"]
    assert by["cat"]["read"] == "Leg 1 · won by the team"
    assert by["bob"]["result"] == "lost" and by["dan"]["result"] == "lost"
    assert [r["result"] for r in recap.leg_rows(cat, 501, summary, "cat")] == ["open"]


def test_the_field_match_reads_each_leg_won_or_lost():
    """A saved match journal replayed into both players' streams, as the board's recap does.
    Bob lost leg 5 with 24 darts thrown and 74 left; it used to read "Leg 5 · 24 darts" beside ann's 27."""
    import json
    from pathlib import Path
    from trainer.tournament.replay import journal_streams
    rows = [json.loads(line) for line in
            (Path(__file__).parent / "data" / "online_match_lost_legs.jsonl").read_text().splitlines()]
    started = rows[0]
    streams = journal_streams({"mode": "match501", "start": 501, "legs_to_win": 3, "double_out": True},
                              started["players"], rows)
    # the journal's own counts: every committed dart less the one voided
    committed = {}
    leg = 1
    for r in rows:
        if r["type"] == "throw_committed":
            committed[(leg, r["entrant"])] = committed.get((leg, r["entrant"]), 0) + 1
        if r["type"] == "throw_voided":
            committed[(leg, 1)] -= 1          # the voided dart (leg 2) was bob's: the replay agrees
        if r["type"] in ("leg_won", "match_won"):
            leg += 1
    rep = recap.match_report(["ann", "bob"], streams,
                             {"players": ["ann", "bob"], "start": 501, "winner": "ann"})
    a, b = rep["players"]
    assert [(r["leg"], r["result"], r.get("darts"), r.get("left")) for r in a["leg_rows"]] == [
        (1, "won", 29, None), (2, "lost", None, 2), (3, "lost", None, 20),
        (4, "won", 55, None), (5, "won", 27, None)]
    assert [(r["leg"], r["result"], r.get("darts"), r.get("left")) for r in b["leg_rows"]] == [
        (1, "lost", None, 10), (2, "won", 39, None), (3, "won", 32, None),
        (4, "lost", None, 2), (5, "lost", None, 74)]
    for row, seat in ((r, 0) for r in a["leg_rows"]):
        if row["result"] == "won":
            assert row["darts"] == committed[(row["leg"], seat)]
    for row in b["leg_rows"]:
        if row["result"] == "won":
            assert row["darts"] == committed[(row["leg"], 1)]
    assert committed[(5, 1)] == 24                         # bob's 24 is a true count of THROWN darts
    # each lost leg's "left" is the journal's own remaining after that seat's last dart of the leg
    last_rem = {}
    for r in rows:
        if r["type"] == "throw_committed" and isinstance(r.get("after"), dict):
            last_rem[(r["leg"], r["entrant"])] = r["after"]["remaining"][r["entrant"]]
    for seat, p in ((0, a), (1, b)):
        for row in p["leg_rows"]:
            if row["result"] == "lost":
                assert row["left"] == last_rem[(row["leg"], seat)], (seat, row)
    assert b["legs_read"][4] == "Leg 5 · lost · 74 left · Ø 53.4"          # no dart at a double
    assert a["legs_read"][2] == "Leg 3 · lost · 20 left · Ø 46.5 · checkout 0 of 9"
    assert a["legs_read"][0] == "Leg 1 · won in 29 darts · Ø 51.8 · checkout 1 of 1"
    assert (a["fastest_leg"], b["fastest_leg"]) == (27, 32)


def test_missed_double_flag_on_coords(tmp_path):
    s = _setup_x01(tmp_path, [
        {"score": "S16", "ring": "single", "sector": 16, "x": 0, "y": 80,
         "context": {"at_double": True, "double_target": 16, "won": False},
         "proposed": {"x": 0, "y": 80}},
        {"score": "D16", "ring": "double", "sector": 16, "x": 0, "y": 99,
         "context": {"at_double": True, "double_target": 16, "won": True},
         "proposed": {"x": 0, "y": 99}},
    ])
    coords = recap.build_recap(s, "run-1")["by_player"]["ann"]["coords"]
    assert coords[0]["missed_double"] is True
    assert coords[1]["missed_double"] is False


def test_match501_leg_win_counts_toward_checkout_pct(tmp_path):
    """In match501 the leg-winning dart is `leg_won`, never `won`.

    MultiPlayer._win_leg STRIPS the sub-game's game_over event and emits leg_complete instead
    (games/multiplayer.py), so session.context_outcome can only ever set leg_won. Counting
    `won` alone made checkout % structurally 0.0 for every match501 game.
    """
    s = _setup_x01(tmp_path, mode="match501", throws=[
        {"score": "S16", "ring": "single", "sector": 16, "x": 0, "y": 80,
         "context": {"at_double": True, "double_target": 16, "won": False, "leg_won": False},
         "proposed": {"x": 0, "y": 80}},
        {"score": "D16", "ring": "double", "sector": 16, "x": 0, "y": 99,
         "context": {"at_double": True, "double_target": 16, "won": False, "leg_won": True},
         "proposed": {"x": 0, "y": 99}},
    ])
    co = next(c for c in recap.build_recap(s, "run-1")["by_player"]["ann"]["companions"]
              if c["label"] == "Checkout")
    assert co["value"] == "50.0%"
    assert co["sub"] == "1/2"


def test_match501_leg_win_is_not_a_missed_double(tmp_path):
    """The same blind spot mislabels the recap heatmap: the dart that WON the leg was being
    drawn as a missed double."""
    s = _setup_x01(tmp_path, mode="match501", throws=[
        {"score": "D16", "ring": "double", "sector": 16, "x": 0, "y": 99,
         "context": {"at_double": True, "double_target": 16, "won": False, "leg_won": True},
         "proposed": {"x": 0, "y": 99}},
    ])
    coords = recap.build_recap(s, "run-1")["by_player"]["ann"]["coords"]
    assert coords[0]["missed_double"] is False


def test_model_uses_median_fix_mm_not_mean(tmp_path):
    # three corrections: 3, 4, 100 mm → median 4, mean huge
    def prop(dx):
        return {"x": dx, "y": 0.0}

    s = _setup_x01(tmp_path, [
        {"score": "T20", "proposed": prop(3), "corrected": True, "x": 0, "y": 0},
        {"score": "T20", "proposed": prop(4), "corrected": True, "x": 0, "y": 0},
        {"score": "T20", "proposed": prop(100), "corrected": True, "x": 0, "y": 0},
    ])
    m = recap.build_recap(s, "run-1")["by_player"]["ann"]["model"]["this_game"]
    assert m["median_fix_mm"] == 4.0
    assert m["mean_fix_mm"] > 30


def test_usual_is_early_when_n_lt_20(tmp_path):
    s = _setup_x01(tmp_path, [
        {"score": "T20", "proposed": {"x": 0, "y": 103}, "corrected": False},
        {"score": "T20", "proposed": {"x": 0, "y": 103}, "corrected": False},
        {"score": "T20", "proposed": {"x": 0, "y": 103}, "corrected": False},
    ], model="brand-new")
    m = recap.build_recap(s, "run-1")["by_player"]["ann"]["model"]
    ya = m["usual"]
    assert ya["throws"] == 3
    assert ya["early"] is True
    assert ya["label"] == "right first time · your last darts"
    assert m["your_acceptance"] == ya          # the name an older hosted page reads


def test_usual_spans_model_versions_and_is_the_newest_darts(tmp_path):
    """The card's "accepted · your last N darts" does not reset or jump with a model version."""
    s = StatsStore(str(tmp_path))
    s.new_game("old", "x01", {"start": 501}, "ann", "rig", 1.0)
    for i in range(25):                        # 25 darts moved to another field, on the old model
        s.add_throw(run_id="old", round_idx=1, dart_in_visit=1, captured_ts=2.0 + i,
                    score="S20", sector=20, ring="single", x_mm=0, y_mm=80,
                    proposed_mm={"x": 0, "y": 103}, source="model", corrected=True,
                    late_add=False, context={}, model_version="old-model")
    s.finish_game("old", 100.0, 25.0, "lower_better", {"game": "x01", "darts": 25})
    s.new_game("new", "x01", {"start": 501}, "ann", "rig", 200.0)
    for i in range(25):
        s.add_throw(run_id="new", round_idx=1, dart_in_visit=1, captured_ts=201.0 + i,
                    score="T20", sector=20, ring="triple", x_mm=0, y_mm=103,
                    proposed_mm={"x": 0, "y": 103}, source="model", corrected=False,
                    late_add=False, context={}, model_version="new-model")
    s.finish_game("new", 300.0, 25.0, "lower_better", {"game": "x01", "darts": 25})
    m = recap.build_recap(s, "new")["by_player"]["ann"]["model"]
    assert m["usual"]["throws"] == 50 and m["usual"]["early"] is False
    assert abs(m["usual"]["acceptance"] - 0.5) < 1e-9          # both versions count
    assert m["this_game"]["throws"] == 25 and m["this_game"]["acceptance"] == 1.0
    assert m["version"] == "new-model"
    recap_n = recap.USUAL_N
    try:
        recap.USUAL_N = 25                     # only the newest darts
        assert recap.build_recap(s, "new")["by_player"]["ann"]["model"]["usual"]["acceptance"] == 1.0
    finally:
        recap.USUAL_N = recap_n


def test_a_tap_that_stays_in_the_field_is_accepted(tmp_path):
    """The card counts fields, not taps: a dart nudged inside its bed is not a miss of the board;
    one moved to the other single, or a bounce, is."""
    s = _setup_x01(tmp_path, [
        {"score": "T20", "proposed": {"x": 0, "y": 103}, "corrected": True, "x": 2.0, "y": 104.0},   # same bed
        {"score": "S20", "proposed": {"x": 0, "y": 103}, "corrected": True, "x": 0.0, "y": 80.0,
         "ring": "single"},                                                                          # inner single
        {"score": "S20", "proposed": {"x": 0, "y": 120}, "corrected": True, "x": 0.0, "y": 80.0,
         "ring": "single"},                                                                          # outer -> inner
        {"score": "MISS", "proposed": {"x": 0, "y": 103}, "corrected": True, "bounce": True},
        {"score": "T20", "proposed": {"x": 0, "y": 103}, "corrected": False},
    ])
    tg = recap.build_recap(s, "run-1")["by_player"]["ann"]["model"]["this_game"]
    # The bounce is the board's
    # detection miss, not a field correction — counted apart, and out of the model-shaped figures
    assert (tg["throws"], tg["accepted"], tg["corrected"]) == (4, 2, 2)
    assert (tg["moved"], tg["moved_field"], tg["bounce_missed"]) == (3, 2, 1)   # three moved, two to another field
    assert abs(tg["acceptance"] - 0.5) < 1e-9
    assert (tg["darts"], tg["right"]) == (5, 2)             # right first time: every correction counts
    assert tg["second_look"] is None           # this board does not serve it: no line on the card


def test_the_card_counts_what_the_second_look_changed(tmp_path):
    serve = lambda served: {"arb": {"refiner": {"mode": "serve", "state": "ok", "served": served}}}  # noqa: E731
    s = _setup_x01(tmp_path, [
        {"score": "T20", "proposed": {"x": 0, "y": 103}, "context": serve(True)},
        {"score": "T20", "proposed": {"x": 0, "y": 103}, "context": serve(False)},
        {"score": "T20", "proposed": {"x": 0, "y": 103}, "context": serve(False)},
        {"score": "T20", "proposed": {"x": 0, "y": 103},
         "context": {"arb": {"refiner": {"mode": "shadow", "state": "ok", "flip": True, "served": False}}}},
    ])
    tg = recap.build_recap(s, "run-1")["by_player"]["ann"]["model"]["this_game"]
    assert tg["second_look"] == {"darts": 3, "changed": 1}     # a shadow answer changed nothing


def test_multipass_pn_runs_one_payload(tmp_path):
    s = StatsStore(str(tmp_path))
    for i, name in enumerate(("ann", "bob")):
        rid = "base-p%d" % i
        s.new_game(rid, "x01", {"start": 301}, name, "rig", 1000.0 + i)
        s.add_throw(run_id=rid, round_idx=1, dart_in_visit=1, captured_ts=1001.0,
                    score="T20", sector=20, ring="triple", x_mm=0, y_mm=103,
                    proposed_mm={"x": 0, "y": 103}, source="model", corrected=False,
                    late_add=False, context={}, model_version="m1")
        s.finish_game(rid, 1100.0, 9.0, "lower_better",
                      {"game": "x01", "darts": 9, "three_dart_avg": 100.0, "start": 301})
    body = recap.build_recap(s, "base")
    assert set(body["by_player"]) == {"ann", "bob"}
    assert len(body["players"]) == 2


def test_thrower_split_shared_run(tmp_path):
    """match501/cricket: one run_id, context.thrower attributes the dart."""
    s = StatsStore(str(tmp_path))
    s.new_game("m501", "match501", {}, "ann", "rig", 1.0)
    for name, y in (("Ann", 103.0), ("Bob", 50.0)):
        s.add_throw(run_id="m501", round_idx=1, dart_in_visit=1, captured_ts=2.0,
                    score="T20", sector=20, ring="triple", x_mm=0, y_mm=y,
                    proposed_mm={"x": 0, "y": y}, source="model", corrected=False,
                    late_add=False, context={"thrower": name, "at_double": False},
                    model_version="m1")
    s.finish_game("m501", 3.0, 0.0, "higher_better", {"game": "match501"})
    body = recap.build_recap(s, "m501")
    assert "ann" in body["by_player"] and "bob" in body["by_player"]
    assert body["by_player"]["ann"]["coords"][0]["y"] == 103.0


def test_group_builder_hero_is_best_spread(tmp_path):
    s = StatsStore(str(tmp_path))
    s.new_game("gb", "group_builder", {"rounds": 2}, "ann", "rig", 1.0)
    s.add_throw(run_id="gb", round_idx=1, dart_in_visit=1, captured_ts=2.0,
                score="S20", sector=20, ring="single", x_mm=0, y_mm=100,
                proposed_mm={"x": 0, "y": 100}, source="model", corrected=False,
                late_add=False, context={"target": 20}, model_version="m1")
    s.add_throw(run_id="gb", round_idx=1, dart_in_visit=2, captured_ts=3.0,
                score="S20", sector=20, ring="single", x_mm=3, y_mm=100,
                proposed_mm={"x": 3, "y": 100}, source="model", corrected=False,
                late_add=False, context={"target": 20}, model_version="m1")
    s.finish_game("gb", 4.0, 3.0, "lower_better",
                  {"game": "group_builder", "score": 3.0, "darts": 2, "rounds": 2})
    block = recap.build_recap(s, "gb")["by_player"]["ann"]
    assert block["hero"]["lower_better"] is True
    assert block["hero"]["value"] == 3.0


def test_treble20_hit_pct_hero(tmp_path):
    s = StatsStore(str(tmp_path))
    s.new_game("t", "treble20", {}, "ann", "rig", 1.0)
    for score, ring, sector in (("T20", "triple", 20), ("T20", "triple", 20),
                                ("S20", "single", 20), ("S5", "single", 5)):
        s.add_throw(run_id="t", round_idx=1, dart_in_visit=1, captured_ts=2.0,
                    score=score, sector=sector, ring=ring,
                    x_mm=0, y_mm=103, proposed_mm={"x": 0, "y": 103}, source="model",
                    corrected=False, late_add=False, context={}, model_version="m1")
    s.finish_game("t", 3.0, 2.0, "higher_better",
                  {"game": "treble20", "score": 2, "darts": 4, "hit_pct": 50.0})
    blk = recap.build_recap(s, "t")["by_player"]["ann"]
    # The headline is the game's OWN score (trebles hit), so "your usual" compares like with like;
    # the hit rate is a tile beside it.
    assert blk["hero"]["value"] == 2 and blk["hero"]["lower_better"] is False
    assert any(c["label"] == "T20 hit %" and c["value"] == "50.0 %" for c in blk["companions"])


def _until_game(s, run, darts, hits=3, goal=3, ts=1.0):
    """A finished "Treble 20 until N": `darts` thrown, `hits` of them in T20."""
    s.new_game(run, "treble20_until", {"hits": goal}, "ann", "rig", ts)
    for i in range(darts):
        t20 = i >= darts - hits
        s.add_throw(run_id=run, round_idx=1 + i // 3, dart_in_visit=1 + i % 3, captured_ts=ts + i,
                    score="T20" if t20 else "S20", sector=20, ring="triple" if t20 else "single",
                    x_mm=0, y_mm=103 if t20 else 120, proposed_mm={"x": 0, "y": 103}, source="model",
                    corrected=False, late_add=False, context={}, model_version="m1")
    s.finish_game(run, ts + darts, float(darts), "lower_better",
                  {"game": "treble20_until", "score": darts, "darts": darts})


def test_treble20_until_leads_with_the_darts_it_took_and_compares_darts_with_darts(tmp_path):
    """The card led with "7.3 % T20 hit %" and compared it with
    "your usual 53" — the usual is DARTS, the game's score — so it showed "▼ -45.7". The game is
    "how many darts until three trebles": that number leads, and the usual is the same number."""
    s = StatsStore(str(tmp_path))
    _until_game(s, "old1", 50, ts=1.0)
    _until_game(s, "old2", 56, ts=100.0)
    _until_game(s, "now", 41, ts=200.0)
    blk = recap.build_recap(s, "now")["by_player"]["ann"]
    hero, car = blk["hero"], blk["career"]
    assert hero["value"] == 41 and hero["lower_better"] is True and "3 trebles" in hero["label"]
    assert "darts" not in hero                      # the headline IS the dart count: not said twice
    assert car["value"] == 53.0 and car["delta"] == -12.0 and car["n_games"] == 2
    labels = {c["label"]: c["value"] for c in blk["companions"]}
    assert labels["T20 hit %"] == "7.3 %" and labels["Hits"] == "3/41"


def test_treble20_until_compares_only_games_with_the_same_number_of_trebles(tmp_path):
    s = StatsStore(str(tmp_path))
    _until_game(s, "five", 120, hits=5, goal=5, ts=1.0)       # a different discipline
    _until_game(s, "three", 50, ts=300.0)
    _until_game(s, "now", 41, ts=500.0)
    car = recap.build_recap(s, "now")["by_player"]["ann"]["career"]
    assert car["value"] == 50.0 and car["n_games"] == 1


def test_unknown_run_empty_by_player(tmp_path):
    s = StatsStore(str(tmp_path))
    body = recap.build_recap(s, "nope")
    assert body["by_player"] == {} and body["players"] == []


def test_match_avg_zeroes_a_busted_visit(tmp_path):
    """X01 bust reverts the WHOLE visit — but each dart's label still carries its points, and the
    darts thrown BEFORE the busting dart were stamped counted=True at commit time (they could not
    know the visit would bust). Summing label points therefore inflates the average; a 60-left
    visit busted with T20-T20 in a 15-dart leg reads ~124 vs a true 100 — next to a CAREER number
    computed correctly from summary.three_dart_avg. Same card, two definitions.

    Rule: a visit containing any bust=True dart contributes its darts and ZERO points."""
    throws = [
        # visit 1 (round 1): 140
        {"score": "T20", "proposed": {"x": 0, "y": 103}},
        {"score": "T20", "proposed": {"x": 0, "y": 103}},
        {"score": "S20", "ring": "single", "proposed": {"x": 0, "y": 110}},
        # visit 2 (round 2): BUSTED — labels sum 120 but the game scored 0
        {"score": "T20", "proposed": {"x": 0, "y": 103}},
        {"score": "T20", "proposed": {"x": 0, "y": 103},
         "context": {"bust": True, "counted": False}},
    ]
    s = _setup_x01(tmp_path, throws,
                   summary={"game": "x01", "darts": 5, "three_dart_avg": 84.0,
                            "start": 501, "finish": None, "out": "double", "won": False})
    block = recap.build_recap(s, "run-1")["by_player"]["ann"]
    # hero prefers the game's own accounting (bust-correct by construction)
    assert block["hero"]["value"] == 84.0
    # and the throw-derived fallback must agree with visit-zeroing: 140 pts / 5 darts * 3 = 84.0
    assert recap.x01_match_avg(throws_from_store(s)) == 84.0


def test_match_avg_fallback_when_summary_lacks_avg(tmp_path):
    """Unfinished / summary-less runs fall back to the throw-derived number — WITH visit-zeroing."""
    throws = [
        {"score": "T20", "proposed": {"x": 0, "y": 103}},                     # visit 1: 60
        {"score": "T20", "proposed": {"x": 0, "y": 103}},
        {"score": "T20", "proposed": {"x": 0, "y": 103}},                     # 180 total
        {"score": "T20", "proposed": {"x": 0, "y": 103},
         "context": {"bust": True, "counted": False}},                        # visit 2: bust -> 0
    ]
    s = _setup_x01(tmp_path, throws, summary={"game": "x01", "darts": 4})
    block = recap.build_recap(s, "run-1")["by_player"]["ann"]
    # 180 pts / 4 darts * 3 = 135.0 (NOT (180+60)/4*3 = 180.0)
    assert block["hero"]["value"] == 135.0


def throws_from_store(s):
    return s.throws("run-1")


def test_career_compares_like_with_like_variants(tmp_path):
    """A 314-dart Clock DOUBLES run vs an any-variant career mean of ~50 read as '+263.6 worse'
    on the recap. Career must filter to the same variant."""
    s = StatsStore(str(tmp_path))
    for i, (variant, metric) in enumerate([("any", 48.0), ("any", 52.0), ("doubles", 200.0)]):
        rid = "run-%d" % i
        s.new_game(rid, "around_the_clock", {"variant": variant}, "ann", "rig", 1000.0 + i)
        s.finish_game(rid, 2000.0 + i, metric, "lower_better",
                      {"game": "around_the_clock", "score": metric})
    s.new_game("run-x", "around_the_clock", {"variant": "doubles"}, "ann", "rig", 3000.0)
    s.add_throw(run_id="run-x", round_idx=1, dart_in_visit=1, captured_ts=3001.0,
                score="D5", sector=5, ring="double", x_mm=-27.6, y_mm=163.5,
                proposed_mm={"x": -27.6, "y": 163.5}, source="model", corrected=False,
                late_add=False, context={"target": 5})
    s.finish_game("run-x", 3100.0, 314.0, "lower_better",
                  {"game": "around_the_clock", "score": 314.0})
    blk = recap.build_recap(s, "run-x")["by_player"]["ann"]
    # career = the OTHER doubles run only (200.0) — never the any-variant 48/52
    assert blk["career"]["value"] == 200.0
    assert blk["career"]["n_games"] == 1
    # and no raw enums on the card
    comps = {c["label"]: c for c in blk["companions"]}
    assert "Mode" not in comps and "Metric" not in comps
    # The companions are RESULTS, not captions: Variant is not a
    # statistic (it is in the recap title, playedLabel) and neither is Goal (the direction rides
    # on hero.lower_better, which is what draws the career arrow). The variant still decides what
    # counts as a hit — D5 on target 5 is one, an S5 would not be.
    assert list(comps) == ["Darts", "Hit %", "Hardest"]
    assert comps["Hit %"]["value"] == "100%" and comps["Hit %"]["sub"] == "1/1"
    assert comps["Hardest"]["lines"] == ["5 · 1"]
    assert blk["hero"]["lower_better"] is True


def _finished_match501(store, run, summary, per_player, ts=1.0):
    """A finished 2-player match501: ONE run row, both throwers on it (as the rig writes it).
    `per_player` maps display name -> list of score labels."""
    store.new_game(run, "match501", {}, "ann", "rig", ts)
    i = 0
    for name, scores in per_player.items():
        for sc in scores:
            i += 1
            store.add_throw(run_id=run, round_idx=1 + (i - 1) // 3, dart_in_visit=1 + (i - 1) % 3,
                            captured_ts=ts + i, score=sc, sector=20, ring="triple",
                            x_mm=0.0, y_mm=103.0, proposed_mm={"x": 0.0, "y": 103.0},
                            source="model", corrected=False, late_add=False,
                            context={"thrower": name, "at_double": False}, model_version="m1")
    store.finish_game(run, ts + 500, 0.0, "higher_better", summary)


# --- match501 writes three_dart_avg as a PER-PLAYER LIST -------------
# MultiPlayer.state() has emitted `"three_dart_avg": [<p0>, <p1>]` since 0.9.63 ("2-player Ø").
# Every reader assumed the x01 scalar and raised TypeError on it, so /stats/run 500'd for EVERY
# finished match and the recap fell back to "stats unavailable".

_M501_SUMMARY = {"game": "match501", "players": ["ann", "bob"], "legs": [2, 0],
                 "darts": [29, 30], "three_dart_avg": [51.8, 38.7],
                 "start": 501, "out": "double", "winner": "ann"}


def test_match501_list_avg_does_not_crash_the_recap(tmp_path):
    s = StatsStore(str(tmp_path))
    _finished_match501(s, "m501", _M501_SUMMARY,
                       {"Ann": ["T20", "T20", "T20"], "Bob": ["S20", "S20", "S20"]})
    body = recap.build_recap(s, "m501")
    assert set(body["by_player"]) == {"ann", "bob"}


def test_match501_hero_is_the_match_average_not_the_final_leg(tmp_path):
    """The summary list describes the FINAL LEG — MultiPlayer._win_leg rebuilds the sub-games
    every leg — so it must not be printed as the match hero. It would also contradict the
    match report's own avg one card below it."""
    s = StatsStore(str(tmp_path))
    _finished_match501(s, "m501", _M501_SUMMARY,
                       {"Ann": ["T20", "T20", "T20"], "Bob": ["S20", "S20", "S20"]})
    body = recap.build_recap(s, "m501")
    assert body["by_player"]["ann"]["hero"]["value"] == 180.0   # 180 pts / 3 darts * 3
    assert body["by_player"]["bob"]["hero"]["value"] == 60.0
    # ...and the hero agrees with the match report row for the same player.
    rows = {p["name"]: p for p in body["match"]["players"]}
    assert rows["ann"]["avg"] == body["by_player"]["ann"]["hero"]["value"]
    assert rows["bob"]["avg"] == body["by_player"]["bob"]["hero"]["value"]


def test_match501_career_is_per_player_not_the_pooled_run(tmp_path):
    """The career mean also read summary['three_dart_avg'] as a scalar — a SECOND match in the
    history is enough to crash the recap of the first. Its throw-derived fallback must split
    the shared run by thrower: pooling both players gives ann (180+3)/6*3 = 91.5."""
    s = StatsStore(str(tmp_path))
    _finished_match501(s, "m501-old", dict(_M501_SUMMARY, three_dart_avg=[41.8, 30.7]),
                       {"Ann": ["T20", "T20", "T20"], "Bob": ["S1", "S1", "S1"]}, ts=1.0)
    _finished_match501(s, "m501", _M501_SUMMARY,
                       {"Ann": ["T20", "T20", "T20"], "Bob": ["S20", "S20", "S20"]}, ts=1000.0)
    career = recap.build_recap(s, "m501")["by_player"]["ann"]["career"]
    assert career["value"] == 180.0
    assert career["n_games"] == 1


def _routes_game(s, run, score, cfg, ts):
    """A finished Checkout Routes game, one dart, `score` points."""
    s.new_game(run, "checkout_routes", cfg, "ann", "rig", ts)
    s.add_throw(run_id=run, round_idx=1, dart_in_visit=1, captured_ts=ts, score="D16",
                sector=16, ring="double", x_mm=0, y_mm=163, proposed_mm={"x": 0, "y": 163},
                source="model", corrected=False, late_add=False, context={}, model_version="m1")
    s.finish_game(run, ts + 1, float(score), "higher_better",
                  {"game": "checkout_routes", "score": score})


def test_the_coachs_d16_drill_is_never_compared_with_standard_checkout_routes(tmp_path):
    s = StatsStore(str(tmp_path))
    drill = {"routes": "D16,D16,D16", "rounds": 10}         # diagnosis.weakest_double's drill
    _routes_game(s, "std", 100, {}, ts=1.0)
    _routes_game(s, "d16a", 300, drill, ts=10.0)
    _routes_game(s, "d16b", 200, drill, ts=20.0)
    _routes_game(s, "std2", 120, {}, ts=30.0)
    assert recap.build_recap(s, "d16b")["by_player"]["ann"]["career"]["value"] == 300.0
    assert recap.build_recap(s, "std2")["by_player"]["ann"]["career"]["value"] == 100.0
