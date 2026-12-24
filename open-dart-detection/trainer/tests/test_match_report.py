"""End-of-match report: patch_summary, match_report(), the /stats/run
match block, and elo persistence. Fixtures build the SHARED match run shape match501
actually writes: one run, throws attributed by context.thrower, legs by context.leg."""

from trainer.stats.store import StatsStore


def test_patch_summary_merges_into_existing(tmp_path):
    s = StatsStore(str(tmp_path))
    s.new_game("m1", "match501", {"legs": 2}, "ann", "rig", 1.0)
    s.finish_game("m1", 9.0, 1.0, "higher_better",
                  {"players": ["ann", "bob"], "legs": [2, 0], "ranked": True})
    s.patch_summary("m1", {"elo": {"ann": {"before": 1500.0, "after": 1516.0}}})
    g = next(g for g in s.games() if g["run_id"] == "m1")
    assert g["summary"]["elo"]["ann"]["after"] == 1516.0
    assert g["summary"]["legs"] == [2, 0]          # merge, not replace


def test_patch_summary_unknown_run_is_noop(tmp_path):
    s = StatsStore(str(tmp_path))
    s.patch_summary("ghost", {"elo": {}})          # must not raise
    assert not [g for g in s.games() if g["run_id"] == "ghost"]


from trainer.stats.recap import match_report


def _t(thrower, leg, round_idx, dart, score, ts, **ctx):
    """A stats.db-shaped throw dict — only the fields match_report reads."""
    return {"score": score, "round_idx": round_idx, "dart_in_visit": dart,
            "captured_ts": ts, "voided": 0,
            "context": {"thrower": thrower, "leg": leg, **ctx}}


def _two_leg_match():
    """ann wins 2-0. Leg 1: ann T20 T20 S20 (140), T20 S20 D10(leg_won, at_double) = 100
    checkout in 6 darts; bob throws S5 S5 S5, S1 S1 S1 (loses). Leg 2: ann 180 then
    T20 S20 D10 checkout (again 6 darts); bob S1 S1 S1, then a BUSTED visit.

    Note: finishing visit is T20 S20 D10 (60+20+20=100), not S20 S20 D20 (80) — the
    spec arithmetic (520 pts → avg 130, high_finish 100, n100=1) requires a true 100 visit."""
    ann = [
        _t("ann", 1, 1, 1, "T20", 10.0), _t("ann", 1, 1, 2, "T20", 11.0), _t("ann", 1, 1, 3, "S20", 12.0),
        _t("ann", 1, 3, 1, "T20", 30.0), _t("ann", 1, 3, 2, "S20", 31.0),
        _t("ann", 1, 3, 3, "D10", 32.0, at_double=True, leg_won=True),
        _t("ann", 2, 5, 1, "T20", 50.0), _t("ann", 2, 5, 2, "T20", 51.0), _t("ann", 2, 5, 3, "T20", 52.0),
        _t("ann", 2, 7, 1, "T20", 70.0), _t("ann", 2, 7, 2, "S20", 71.0),
        _t("ann", 2, 7, 3, "D10", 72.0, at_double=True, leg_won=True),
    ]
    bob = [
        _t("bob", 1, 2, 1, "S5", 20.0), _t("bob", 1, 2, 2, "S5", 21.0), _t("bob", 1, 2, 3, "S5", 22.0),
        _t("bob", 1, 4, 1, "S1", 40.0), _t("bob", 1, 4, 2, "S1", 41.0), _t("bob", 1, 4, 3, "S1", 42.0),
        _t("bob", 2, 6, 1, "S1", 60.0), _t("bob", 2, 6, 2, "S1", 61.0), _t("bob", 2, 6, 3, "S1", 62.0),
        _t("bob", 2, 8, 1, "T20", 80.0, bust=True), _t("bob", 2, 8, 2, "S20", 81.0, bust=True),
    ]
    summary = {"players": ["ann", "bob"], "legs": [2, 0], "ranked": True}
    return {"ann": ann, "bob": bob}, summary


def test_match_report_core_and_finishing():
    streams, summary = _two_leg_match()
    m = match_report(["ann", "bob"], streams, summary)
    assert m["legs"] == [2, 0] and m["ranked"] is True
    assert m["duration_s"] == 71                       # 81.0 - 10.0
    a, b = m["players"]
    assert a["name"] == "ann" and b["name"] == "bob"   # slot order
    # ann: 12 darts, 140+100+180+100 = 520 points -> 130.0 match avg
    assert a["avg"] == 130.0
    # first 9 = darts 1..9 = 140 + 100 + 180 = 420 -> 140.0
    assert a["first9"] == 140.0
    assert a["leg_avgs"] == [120.0, 140.0]             # 240/6*3, 280/6*3
    assert a["checkout_pct"] == 100.0 and a["checkouts"] == "2/2"
    assert a["high_finish"] == 100                     # T20 S20 D10 finishing visit
    assert a["fastest_leg"] == 6
    assert b["fastest_leg"] is None                    # no leg won
    assert b["high_finish"] is None


def test_match_report_n_plus_means_n_or_more_and_is_bust_aware():
    """Inclusive bands. Before, each band
    stopped where the next began (a 180 was in no other band), so two 180s showed "140+: 0"."""
    streams, summary = _two_leg_match()
    m = match_report(["ann", "bob"], streams, summary)
    a, b = m["players"]
    # ann's visits: 140, 100, 180, 100
    assert (a["n180"], a["n140"], a["n100"]) == (1, 2, 4)
    assert a["high_visit"] == 180
    # bob's busted visit (T20 S20, bust) scores ZERO — no 80-point visit, and no bands
    assert (b["n180"], b["n140"], b["n100"]) == (0, 0, 0)
    assert b["high_visit"] == 15                        # S5 S5 S5


def test_match_report_friendly_has_no_elo_key_ranked_syncing_is_null():
    streams, summary = _two_leg_match()
    m = match_report(["ann", "bob"], streams, summary)
    assert m["elo"] is None                            # ranked, not yet synced
    summary2 = dict(summary, ranked=False)
    m2 = match_report(["ann", "bob"], streams, summary2)
    assert "elo" not in m2                             # friendly: key absent
    summary3 = dict(summary, elo={"ann": {"before": 1500.0, "after": 1516.0}})
    m3 = match_report(["ann", "bob"], streams, summary3)
    assert m3["elo"]["ann"]["after"] == 1516.0


def test_match_report_fallback_segmentation_without_leg_stamp():
    streams, summary = _two_leg_match()
    for th in streams.values():
        for t in th:
            t["context"].pop("leg")                    # pre-stamp data
    m = match_report(["ann", "bob"], streams, summary)
    a = m["players"][0]
    assert a["fastest_leg"] == 6                       # leg_won cut still segments the winner
    assert len(a["leg_avgs"]) == 2


from fastapi.testclient import TestClient

from trainer.server import create_app


def _seed_match(store, run_id="match-1", ranked=True, finish=True):
    streams, summary = _two_leg_match()
    summary["ranked"] = ranked
    store.new_game(run_id, "match501", {"legs": 2}, "ann", "rig", 1.0)
    for th in streams.values():
        for t in th:
            store.add_throw(run_id=run_id, round_idx=t["round_idx"],
                            dart_in_visit=t["dart_in_visit"],
                            captured_ts=t["captured_ts"], score=t["score"], sector=20,
                            ring="single", x_mm=0.0, y_mm=100.0, proposed_mm=None,
                            source="model", corrected=False, late_add=False,
                            context=t["context"], model_version="m1")
    if finish:
        store.finish_game(run_id, 99.0, 1.0, "higher_better", summary)
    return summary


def test_stats_run_carries_match_block(tmp_path):
    store = StatsStore(str(tmp_path))
    _seed_match(store)
    store.close()
    c = TestClient(create_app(str(tmp_path), capture_fn=lambda: {}, ts_fn=lambda: "1",
                              telemetry_start=False))
    body = c.get("/stats/run/match-1").json()
    assert body["mode"] == "match501" and "match" in body
    assert body["match"]["legs"] == [2, 0]
    assert [p["name"] for p in body["match"]["players"]] == ["ann", "bob"]


def test_abandoned_match_gets_no_match_block(tmp_path):
    store = StatsStore(str(tmp_path))
    _seed_match(store, run_id="match-2", finish=False)   # never finished
    store.close()
    c = TestClient(create_app(str(tmp_path), capture_fn=lambda: {}, ts_fn=lambda: "1",
                              telemetry_start=False))
    body = c.get("/stats/run/match-2").json()
    assert "match" not in body                            # generic recap only


from trainer.central_client import Submitter
from trainer.outbox import Outbox


class _EloClient:
    """Central stand-in: returns the real /v1/elo response shape (dataset routes/game.py)."""
    def post_elo(self, payload):
        assert payload["run_id"] == "match-elo"          # run_id must ride the job
        return {"winner": {"player": payload["winner"], "rating": 1516.0, "delta": 16.0},
                "loser": {"player": payload["loser"], "rating": 1484.0, "delta": -16.0}}


def test_elo_flush_persists_before_after_into_summary(tmp_path):
    store = StatsStore(str(tmp_path))
    store.new_game("match-elo", "match501", {}, "ann", "rig", 1.0)
    store.finish_game("match-elo", 9.0, 1.0, "higher_better",
                      {"players": ["ann", "bob"], "legs": [2, 0], "ranked": True})
    sub = Submitter(_EloClient(), Outbox(str(tmp_path / "outbox")), auto_flush=False)
    sub.attach_stats(store)
    sub.post_elo({"winner": "Ann", "loser": "Bob", "rig_id": "rig", "legs_to_win": 2,
                  "legs": [2, 0], "start": 501, "run_id": "match-elo"})
    assert sub.flush() == 1
    g = next(g for g in store.games() if g["run_id"] == "match-elo")
    assert g["summary"]["elo"]["ann"] == {"before": 1500.0, "after": 1516.0}
    assert g["summary"]["elo"]["bob"] == {"before": 1500.0, "after": 1484.0}


class _BareEloClient:
    def post_elo(self, payload):
        return {"winner": {}, "loser": {}}


def test_elo_flush_without_stats_or_run_id_still_succeeds(tmp_path):
    sub = Submitter(_BareEloClient(), Outbox(str(tmp_path / "ob2")), auto_flush=False)
    sub.post_elo({"winner": "Ann", "loser": "Bob", "rig_id": "rig"})   # no run_id, no stats
    assert sub.flush() == 1                              # persistence is best-effort only


def test_coords_carry_leg_for_the_per_leg_board(tmp_path):
    """The recap board must be filterable per leg as well as whole-match — so every coord carries the leg it was thrown in."""
    from trainer.stats.recap import coords_for
    streams, _summary = _two_leg_match()
    for i, t in enumerate(streams["ann"]):      # the aggregation fixture carries no coords
        t["x_mm"], t["y_mm"] = float(i), 100.0
    coords = coords_for(streams["ann"])
    assert {c["leg"] for c in coords} == {1, 2}
    assert all(c.get("leg") is not None for c in coords)
