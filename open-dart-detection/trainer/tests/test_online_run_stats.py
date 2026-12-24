"""An online match gets a stats.db run like a local match501 (the
result screen said "run not found" — resume_board mints no run)."""
import time

from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.stats.recap import build_recap
from trainer.tournament.replay import journal_streams, replay_match

CFG = {"legs_to_win": 1, "start": 501, "double_out": True, "leg_starter": 0}
PLAYERS = ["Ann", "Ben"]


def _row(seq, seat, score, sector, ring, **k):
    return {"seq": seq, "type": "throw_committed", "entrant": seat, "score": score,
            "sector": sector, "ring": ring, "x": None, "y": None, "leg": 1,
            "ts": 1000.0 + seq, **k}


def _journal():
    ev = [{"seq": 0, "type": "match_started"}]
    s = 1
    for seat, darts in ((0, [("T20", 20, "triple")] * 3), (1, [("S5", 5, "single")] * 3)):
        for d in darts:
            ev.append(_row(s, seat, *d))
            s += 1
        ev.append({"seq": s, "type": "visit_pull"})
        s += 1
    return ev


def test_journal_streams_carry_both_seats_with_local_context():
    st = journal_streams(CFG, PLAYERS, _journal())
    assert set(st) == {"Ann", "Ben"}
    assert set(journal_streams(CFG, PLAYERS, _journal(), skip_seats=(0,))) == {"Ben"}
    rows = st["Ben"]
    assert [r["score"] for r in rows] == ["S5"] * 3
    c = rows[0]["context"]
    assert c["thrower"] == "Ben" and c["leg"] == 1 and c["remote"] is True
    assert "bust" in c and "leg_won" in c              # the local commit's outcome keys
    assert {r["round_idx"] for r in rows} == {2}         # the hub's numbering: visit 2
    assert [r["dart_in_visit"] for r in rows] == [1, 2, 3]


def test_replay_callback_does_not_change_the_replay():
    a = replay_match(CFG, PLAYERS, _journal())
    seen = []
    b = replay_match(CFG, PLAYERS, _journal(), on_throw=lambda *x: seen.append(x))
    assert [s.score for s in a.games] == [s.score for s in b.games]
    assert len(seen) == 6


def _app(tmp_path):
    app = create_app(str(tmp_path), capture_fn=lambda: {}, ts_fn=lambda: "1",
                     batch_review=True)
    return app, app.state.test_hooks["pipe"], app.state.ctx


def test_warmup_online_run_is_untracked_and_hidden(tmp_path):
    """A warm-up game stays out of stats.db readers; a re-install still sees the row."""
    app, pipe, ctx = _app(tmp_path)
    cfg = {"legs": 1, "players": ["Ann", "Ben"], "warmup": True}
    assert pipe.open_external_run("online-warm", "match501", cfg, "Ann") is True
    assert [g for g in ctx.stats.games() if g["run_id"] == "online-warm"] == []
    row = [g for g in ctx.stats.games(include_untracked=True) if g["run_id"] == "online-warm"][0]
    assert row["tracked"] == 0
    assert row["config"].get("warmup") is True
    assert row["config"].get("stats_off") == [True, True]
    assert pipe.open_external_run("online-warm", "match501", cfg, "Ann") is False
    rows = [g for g in ctx.stats.games(include_untracked=True) if g["run_id"] == "online-warm"]
    assert len(rows) == 1


def test_open_external_run_is_idempotent(tmp_path):
    """A re-install after a reboot / re-seat must not open a second row or reset one."""
    app, pipe, ctx = _app(tmp_path)
    assert pipe.open_external_run("online-m1", "match501", {"legs": 1}, "Ann") is True
    t0 = [g for g in ctx.stats.games() if g["run_id"] == "online-m1"][0]["started_ts"]
    time.sleep(0.01)
    assert pipe.open_external_run("online-m1", "match501", {"legs": 1}, "Ann") is False
    rows = [g for g in ctx.stats.games() if g["run_id"] == "online-m1"]
    assert len(rows) == 1 and rows[0]["started_ts"] == t0 and rows[0]["status"] == "active"


def test_close_external_run_finishes_and_posts_no_board_row(tmp_path):
    app, pipe, ctx = _app(tmp_path)
    posted = []
    ctx.post_board = lambda *a, **k: posted.append(a)
    pipe.open_external_run("online-m1", "match501", {}, "Ann")
    ctx.st.game = replay_match(CFG, PLAYERS, _journal())
    ctx.st.run_id = "online-m1"
    extra = {"journal_streams": journal_streams(CFG, PLAYERS, _journal()),
             "players": PLAYERS}
    assert pipe.close_external_run("online-m1", extra) is True
    row = [g for g in ctx.stats.games() if g["run_id"] == "online-m1"][0]
    assert row["status"] == "finished"
    assert row["summary"]["journal_streams"]["Ben"]
    assert posted == [], "a match end posts no board row (only the winner's x01_finish)"


def test_recap_shows_both_players_of_an_online_match(tmp_path):
    app, pipe, ctx = _app(tmp_path)
    pipe.open_external_run("online-m1", "match501", {}, "Ann")
    for i in range(3):                      # this board's own darts, as a commit writes them
        ctx.stats.add_throw(run_id="online-m1", round_idx=5, dart_in_visit=i + 1,
                            captured_ts=1000.0 + i, score="T20", sector=20, ring="triple",
                            x_mm=None, y_mm=None, proposed_mm=None, source="model",
                            corrected=False, late_add=False,
                            context={"thrower": "Ann", "leg": 1})
    ctx.st.game = replay_match(CFG, PLAYERS, _journal())
    pipe.close_external_run("online-m1", {
        "journal_streams": journal_streams(CFG, PLAYERS, _journal()), "players": PLAYERS})
    rc = build_recap(ctx.stats, "online-m1")
    assert [p["name"] for p in rc["players"]] == ["ann", "ben"]
    assert rc["by_player"]["ben"]
    assert [p["name"] for p in rc["match"]["players"]] == ["ann", "ben"]
    ben = rc["match"]["players"][1]
    assert ben["avg"] == 15.0                # 3 x S5 in one visit
    r = TestClient(app).get("/stats/run/online-m1")
    assert r.status_code == 200, r.text


def test_the_diagnosis_after_the_result_reads_the_same_rows_online(tmp_path, monkeypatch):
    """Online: the remote seat has no line coming, and this board's seat gets the
    line from its OWN darts (not the journal's), exactly as the inline recap did."""
    from trainer.stats import diagnosis as dg
    from trainer.stats.recap import build_diagnosis
    app, pipe, ctx = _app(tmp_path)
    pipe.open_external_run("online-m1", "match501", {}, "Ann")
    for i in range(3):
        ctx.stats.add_throw(run_id="online-m1", round_idx=5, dart_in_visit=i + 1,
                            captured_ts=1000.0 + i, score="T20", sector=20, ring="triple",
                            x_mm=None, y_mm=None, proposed_mm=None, source="model",
                            corrected=False, late_add=False,
                            context={"thrower": "Ann", "leg": 1})
    ctx.st.game = replay_match(CFG, PLAYERS, _journal())
    pipe.close_external_run("online-m1", {
        "journal_streams": journal_streams(CFG, PLAYERS, _journal()), "players": PLAYERS})
    # a stand-in line that names the darts it was given
    monkeypatch.setattr(dg, "diagnose", lambda _h, throws: {
        "text": repr([t.get("captured_ts") for t in throws])})
    inline = build_recap(ctx.stats, "online-m1")["by_player"]
    quick = build_recap(ctx.stats, "online-m1", diagnosis=False)["by_player"]
    later = build_diagnosis(ctx.stats, "online-m1")["by_player"]
    assert inline["ann"]["diagnosis"] == {"text": "[1000.0, 1001.0, 1002.0]"}
    assert later == {"ann": inline["ann"]["diagnosis"], "ben": None}
    assert quick["ann"]["diagnosis_pending"] is True
    assert quick["ben"]["diagnosis_pending"] is False
    assert inline["ben"]["diagnosis"] is None


def test_remote_darts_never_reach_stats_db(tmp_path):
    """They must not credit a local profile named like the opponent."""
    app, pipe, ctx = _app(tmp_path)
    pipe.open_external_run("online-m1", "match501", {}, "Ann")
    ctx.st.game = replay_match(CFG, PLAYERS, _journal())
    pipe.close_external_run("online-m1", {
        "journal_streams": journal_streams(CFG, PLAYERS, _journal()), "players": PLAYERS})
    assert ctx.stats.throws("online-m1") == []


def _finished_online_board(tmp_path, own_darts, me):
    """One board's view of the same finished match: its OWN stats.db darts differ."""
    app, pipe, ctx = _app(tmp_path)
    pipe.open_external_run("online-m1", "match501", {}, me)
    for i, sc in enumerate(own_darts):
        ctx.stats.add_throw(run_id="online-m1", round_idx=9, dart_in_visit=i + 1,
                            captured_ts=5000.0 + i, score=sc, sector=1, ring="single",
                            x_mm=None, y_mm=None, proposed_mm=None, source="model",
                            corrected=False, late_add=False,
                            context={"thrower": me, "leg": 1})
    ctx.st.game = replay_match(CFG, PLAYERS, _journal())
    hub_recap = {"players": [{"name": "ann", "avg": 180.0}, {"name": "ben", "avg": 15.0}],
                 "legs": [0, 0]}
    pipe.close_external_run("online-m1", {
        "journal_streams": journal_streams(CFG, PLAYERS, _journal()), "players": PLAYERS,
        "hub_recap": hub_recap})
    return build_recap(ctx.stats, "online-m1")


def test_both_boards_read_identical_numbers_for_the_same_journal(tmp_path):
    """Bob's board said Ann 77.1, Ann's said Bob 74.2 vs the
    scoreboard's Ø167 / Ø100 — each board recapped from its own partial records."""
    a = _finished_online_board(tmp_path / "a", ["S1", "S1"], "Ann")     # stray local rows
    b = _finished_online_board(tmp_path / "b", ["S7"], "Ben")
    assert [p["name"] for p in a["players"]] == [p["name"] for p in b["players"]] \
        == ["ann", "ben"]
    for k in ("ann", "ben"):
        assert a["by_player"][k]["hero"] == b["by_player"][k]["hero"], k
        assert a["by_player"][k]["companions"] == b["by_player"][k]["companions"], k
    assert a["match"] == b["match"]
    assert a["match"]["players"][0]["avg"] == 180.0      # ocdarts.com's own report
    assert a["by_player"]["ann"]["hero"]["darts"] == 3   # journal, not the stray rows


def test_model_card_is_judged_on_this_boards_own_darts(tmp_path):
    """the online recap replaces every
    player's rows with the hub journal, which carries no model fields, so the model card said
    "accepted · 0 / median fix —" for the player who had just thrown 123 darts on this board.
    The card is this board's record: judged on its own stats.db rows for its own player; the
    opponent, whose darts never touched this model, stays at zero."""
    app, pipe, ctx = _app(tmp_path)
    pipe.open_external_run("online-m1", "match501", {}, "Ann")
    for i in range(3):
        ctx.stats.add_throw(run_id="online-m1", round_idx=5, dart_in_visit=i + 1,
                            captured_ts=1000.0 + i, score="T20", sector=20, ring="triple",
                            # the third dart is moved to another field (the card counts fields)
                            x_mm=0.0, y_mm=103.0, proposed_mm={"x": 0.0, "y": 100.0 if i < 2 else 80.0},
                            source="model", corrected=(i == 2), late_add=False,
                            context={"thrower": "Ann", "leg": 1}, model_version="m7")
    ctx.st.game = replay_match(CFG, PLAYERS, _journal())
    pipe.close_external_run("online-m1", {
        "journal_streams": journal_streams(CFG, PLAYERS, _journal()), "players": PLAYERS})
    rc = build_recap(ctx.stats, "online-m1")
    ann = rc["by_player"]["ann"]["model"]
    assert ann["version"] == "m7"
    assert ann["this_game"]["throws"] == 3
    assert ann["this_game"]["accepted"] == 2
    assert ann["this_game"]["corrected"] == 1
    # the numbers above are still the JOURNAL's (both boards agree) — only the card moved
    assert rc["by_player"]["ann"]["hero"]["darts"] == 3
    ben = rc["by_player"]["ben"]["model"]
    assert ben["version"] is None and ben["this_game"]["throws"] == 0


def test_hosted_page_reads_the_recap_in_parts_under_the_lane_cap(tmp_path):
    """A screenshot of ocdarts.com/board/<id> after a first-to-2: legs only,
    "no stats for me". The full recap was 17,966 bytes; board.http relays at most 15 KiB, so the
    tablet at the board saw everything and the hosted page saw the fallback. The hosted page now
    asks for the stats without dots, then one player's dots at a time, compact."""
    import json
    app, pipe, ctx = _app(tmp_path)
    pipe.open_external_run("online-m1", "match501", {}, "Ann")
    for i in range(3):
        ctx.stats.add_throw(run_id="online-m1", round_idx=5, dart_in_visit=i + 1,
                            captured_ts=1000.0 + i, score="T20", sector=20, ring="triple",
                            x_mm=1.5, y_mm=103.0, proposed_mm=None, source="model",
                            corrected=False, late_add=False,
                            context={"thrower": "Ann", "leg": 1})
    ev = _journal()
    for e in ev:                                  # journal darts with a resting point
        if e.get("type") == "throw_committed":
            e["x"], e["y"] = 1.5, 103.0
    ctx.st.game = replay_match(CFG, PLAYERS, ev)
    pipe.close_external_run("online-m1", {
        "journal_streams": journal_streams(CFG, PLAYERS, ev), "players": PLAYERS})
    c = TestClient(app)
    full = c.get("/stats/run/online-m1").json()
    assert full["by_player"]["ann"]["coords"], "the LAN tablet still gets the whole recap"

    stats = c.get("/stats/run/online-m1?part=stats").json()
    assert "coords" not in stats["by_player"]["ann"]
    assert stats["by_player"]["ann"]["hero"] == full["by_player"]["ann"]["hero"]
    assert stats["match"] == full["match"]

    dots = c.get("/stats/run/online-m1?part=coords&player=Ann").json()
    assert dots["player"] == "ann"
    assert dots["fields"] == ["x", "y", "ring", "missed_double", "leg"]
    assert dots["coords"] == [[c_["x"], c_["y"], c_["ring"], c_["missed_double"], c_["leg"]]
                              for c_ in full["by_player"]["ann"]["coords"]]
    assert len(json.dumps(dots)) < len(json.dumps(full["by_player"]["ann"]["coords"]))

    assert c.get("/stats/run/online-m1?part=coords&player=nobody").status_code == 404
    assert c.get("/stats/run/online-m1?part=whole").status_code == 400


def test_hosted_ui_reads_the_recap_in_parts_and_relays_feedback_through_the_hub():
    """The two halves of the hosted result screen, pinned in the shipped sources —
    and, since 0.9.156, feedback from ocdarts.com goes through the hub's stripped relay
    instead of being refused."""
    from pathlib import Path
    ui = Path(__file__).resolve().parents[1] / "ui" / "src" / "panes"
    summary = (ui / "summary.ts").read_text()
    # the result's URL is built in lib/recap_diagnosis (`part=stats&diagnosis=later`)
    lib = (ui.parent / "lib" / "recap_diagnosis.ts").read_text()
    assert "recapUrl(runId, isHostedSession())" in summary
    assert "'part=stats&'" in lib
    assert "part=coords&player=" in summary
    assert "loadRecapCoords" in summary
    feedback = (ui / "feedback.ts").read_text()
    assert "HOSTED_FEEDBACK_NOTE" in feedback
    assert "isHostedSession()" in feedback
    assert "hostedFeedbackHref" in feedback and "'/api/matches/'" in feedback
    assert "bridge_too_old" in feedback and "HOSTED_FEEDBACK_OLD_BRIDGE" in feedback
    assert "never your account" in feedback
    assert "It cannot be sent from ocdarts.com" not in feedback


def test_journal_chalk_has_both_columns_and_leaves_out_the_standing_visit():
    """The online chalkboard: stats.db holds one seat's darts, the journal holds both."""
    from trainer.tournament.replay import journal_chalk
    ev = _journal()                                    # Ann 180 pulled, Ben 15 pulled
    s = len(ev)
    ev += [_row(s, 0, "T20", 20, "triple"), _row(s + 1, 0, "S1", 1, "single")]   # Ann, standing
    game = replay_match(CFG, PLAYERS, ev)
    board = journal_chalk(CFG, PLAYERS, ev, game, open_seat=0)
    assert board["leg"] == 1
    ann, ben = board["cols"]
    assert (ann["name"], ann["start"], [r[:3] for r in ann["rows"]]) == ("Ann", 501, [[180, 321, 0]])
    assert (ben["name"], [r[:3] for r in ben["rows"]]) == ("Ben", [[15, 486, 0]])
    assert ann["rows"][0][3] == ["T20", "T20", "T20"]           # the darts ride along
    # pulled: the visit is written
    ev.append({"seq": s + 2, "type": "visit_pull"})
    game = replay_match(CFG, PLAYERS, ev)
    assert [r[:3] for r in journal_chalk(CFG, PLAYERS, ev, game)["cols"][0]["rows"]] == [[180, 321, 0], [61, 260, 0]]
    assert journal_chalk(CFG, PLAYERS, ev, game)["out"] == "double"      # the finish range's rule


def test_journal_chalk_is_empty_for_two_players_of_one_name():
    from trainer.tournament.replay import journal_chalk
    ev = [{"seq": 0, "type": "match_started"}]
    game = replay_match(CFG, ["Ann", "Ann2"], ev)
    assert journal_chalk(CFG, ["Ann", "Ann"], ev, game) == {}


def test_the_remote_opponent_gets_nothing_from_this_boards_history(tmp_path):
    """Online results: the opponent's darts never met this board. A local
    player who shares the pseudonym (here a finished local x01 game by "Ben") must not lend
    the remote seat a career, a usual or a diagnosis."""
    app, pipe, ctx = _app(tmp_path)
    ctx.stats.new_game("local-ben", "x01", {"start": 501, "double_out": True}, "Ben", "rig", 10.0)
    ctx.stats.add_throw(run_id="local-ben", round_idx=1, dart_in_visit=1, captured_ts=10.0,
                        score="T20", sector=20, ring="triple", x_mm=0.0, y_mm=103.0,
                        proposed_mm={"x": 0.0, "y": 103.0}, source="model", corrected=False,
                        late_add=False, context={}, model_version="m7")
    ctx.stats.finish_game("local-ben", 11.0, 1.0, "lower_better",
                          {"game": "x01", "three_dart_avg": 99.0})
    pipe.open_external_run("online-m1", "match501", {}, "Ann")
    ctx.st.game = replay_match(CFG, PLAYERS, _journal())
    pipe.close_external_run("online-m1", {
        "journal_streams": journal_streams(CFG, PLAYERS, _journal()), "players": PLAYERS})
    ben = build_recap(ctx.stats, "online-m1")["by_player"]["ben"]
    assert ben["career"]["value"] is None and ben["career"]["n_games"] == 0
    assert ben["model"]["usual"]["throws"] == 0
    assert ben["diagnosis"] is None and ben["targets"] is None
    assert ben["hero"]["darts"] == 3                    # the journal still answers the match


def test_three_seat_doubles_on_the_whiteboard_are_the_stats_checkout_numbers():
    """A 3-seat online match501, two legs to win. Each leg line's "at a double
    H/T" is the stats' own checkout count (x01_metrics.checkout_pct over the same darts, the
    game's `at_double` stamp): the leg's loser who threw at doubles has attempts, the winner's
    checkout is one hit, a bust on a double is an attempt, and a seat that never reached a double
    reads 0/0 — what that leg really was (ann left on 84, nia on 141)."""
    from trainer.stats.x01_metrics import checkout_pct
    from trainer.tournament.replay import journal_chalk, journal_streams
    cfg = {"legs_to_win": 2, "start": 501, "double_out": True, "leg_starter": 0}
    names = ["A", "B", "C"]
    ring = {"T": "triple", "S": "single", "D": "double"}
    ev: list[dict] = [{"seq": 0, "type": "match_started"}]

    def visit(seat, darts):
        for d in darts:
            sec, rg = (0, "miss") if d == "MISS" else (int(d[1:]), ring[d[0]])
            ev.append({**_row(len(ev), seat, d, sec, rg), "leg": None})
        ev.append({"seq": len(ev), "type": "visit_pull"})

    for _ in range(2):
        for seat in range(3):
            visit(seat, ["T20"] * 3)                       # 141 left each
    for seat in range(3):
        visit(seat, ["T20", "T20", "S1"] if seat < 2 else ["S1", "S1", "S1"])   # A, B on 20; C 138
    visit(0, ["MISS", "S10", "S9"])                          # A: 20, 20, then 10 (D5): 3, the 3rd busts
    visit(1, ["MISS", "D10"])                                # B: 2 at a double, the 2nd checks out
    visit(1, ["S5", "S5", "S5"])                             # leg 2, pulled
    game = replay_match(cfg, names, ev)
    board = journal_chalk(cfg, names, ev, game)
    assert board["leg"] == 2
    prior = {c["name"]: c["prior"] for c in board["cols"]}
    # B won leg 1; A and C lost it, so their darts are thrown, never a finish
    assert {k: [{f: p[f] for f in ("leg", "darts", "dbl", "won")} for p in v] for k, v in prior.items()} == {
        "A": [{"leg": 1, "darts": 12, "dbl": [0, 3], "won": False}],
        "B": [{"leg": 1, "darts": 11, "dbl": [1, 2], "won": True}],
        "C": [{"leg": 1, "darts": 9, "dbl": [0, 0], "won": False}]}
    assert prior["B"][0]["left"] == 0 and prior["A"][0]["left"] > 0 and prior["C"][0]["left"] > 0
    streams = journal_streams(cfg, names, ev)
    for name, rows in streams.items():
        _pct, hits, at = checkout_pct([r for r in rows if r["context"].get("leg") == 1])
        assert prior[name][0]["dbl"] == [hits, at], name


def _finished_replay_on_board(tmp_path, me="Ann"):
    """A replayed online match whose checkout is on the journal: st.finished, stats row still active."""
    app, pipe, ctx = _app(tmp_path)
    cfg = {"legs_to_win": 1, "start": 40, "double_out": True, "leg_starter": 0}
    ev = [{"seq": 0, "type": "match_started"},
          _row(1, 0, "D20", 20, "double")]
    pipe.open_external_run("online-m1", "match501", cfg, me)
    ctx.stats.add_throw(run_id="online-m1", round_idx=1, dart_in_visit=1,
                        captured_ts=1000.0, score="D20", sector=20, ring="double",
                        x_mm=None, y_mm=None, proposed_mm=None, source="model",
                        corrected=False, late_add=False,
                        context={"thrower": me, "leg": 1})
    game = replay_match(cfg, PLAYERS, ev)
    assert game.is_over
    ctx.st.game = game
    ctx.st.mode = "match501"
    ctx.st.run_id = "online-m1"
    ctx.st.finished = True                 # what the online install writes; record_highscore never ran
    ctx.st.player = me
    return app, pipe, ctx


def test_online_leave_of_a_replayed_finished_match_abandons_the_active_row(tmp_path):
    """Void/leave after a checkout took abandon_game's soft path and left
    the stats row `active`, so /game/resumable offered the dead match."""
    app, pipe, ctx = _finished_replay_on_board(tmp_path)
    assert [g["status"] for g in ctx.stats.games() if g["run_id"] == "online-m1"] == ["active"]
    out = pipe.abandon_game(reason="online_leave")
    assert out.get("cleared_finished") is not True
    row = [g for g in ctx.stats.games() if g["run_id"] == "online-m1"][0]
    assert row["status"] == "abandoned"
    cl = TestClient(app)
    assert cl.get("/game/resumable").json().get("resumable") is None


def test_clearing_a_replayed_finished_online_card_finishes_the_active_row(tmp_path):
    """New game / next seat over a finished online card: the row must not stay `active`."""
    app, pipe, ctx = _finished_replay_on_board(tmp_path)
    out = pipe.abandon_game(reason="post_game")
    assert out.get("cleared_finished") is True
    row = [g for g in ctx.stats.games() if g["run_id"] == "online-m1"][0]
    assert row["status"] == "finished"
    cl = TestClient(app)
    assert cl.get("/game/resumable").json().get("resumable") is None
