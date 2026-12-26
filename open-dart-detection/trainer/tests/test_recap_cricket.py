"""Cricket's post-game recap, reproduced from the rig's own row.

Two players, ONE stats row. Cricket owns shared marks across players, so `_build_game`
deliberately does NOT wrap it in MultiPlayer and `start_game` opens a single game; the
recap splits the throws by `context.thrower`. The game ROW, however, stays shared — so
reading `game["metric"]` gave every player the same number:

    "both players 138. what does that even mean"

The truth, from one capture on the rig, is 138 and 122. The per-player
facts were in `summary.per_player` the whole time; nothing read them.

Also pinned: the death of the Goal tile. The old generic tile row rendered
`[59 Darts] [Score Variant] [higher is better Goal]`, which reads as a statement about
DARTS — "Darts higher is better? lower is better!". Re-wording it did not fix it; removed it, because a companion tile is a RESULT and not a caption. Cricket keeps
its Variant tile for now (out of that pass) — everywhere else it is gone too.
"""
from typing import Any

from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.stats.store import StatsStore

# The real summary from the rig, trimmed to what the recap reads.
SUMMARY: dict[str, Any] = {
    "game": "cricket", "variant": "score", "winner": "ann",
    "players": ["ann", "leftie"],
    "per_player": [
        {"player": "ann", "marks": [3, 3, 3, 3, 3, 3, 3],
         "closed": [True] * 7, "closed_count": 7, "points": 138, "darts": 59},
        {"player": "leftie", "marks": [3, 3, 3, 3, 3, 2, 2],
         "closed": [True] * 5 + [False, False], "closed_count": 5, "points": 122, "darts": 57},
    ],
}


def _app(tmp_path):
    return TestClient(create_app(
        str(tmp_path), capture_fn=lambda: {}, ts_fn=lambda: "1", telemetry_start=False))


def _throw(store, run, i, thrower, score, sector, ring):
    store.add_throw(
        run_id=run, round_idx=i, dart_in_visit=1 + (i % 3), captured_ts=float(i),
        score=score, sector=sector, ring=ring, x_mm=0.0, y_mm=100.0,
        proposed_mm={"x": 0.0, "y": 100.0}, source="model", corrected=False,
        late_add=False, context={"thrower": thrower}, model_version="m1")


def _seed(tmp_path, summary=SUMMARY, metric=138.0, kind="higher_better"):
    """One shared cricket run, throws attributed by context.thrower — as the rig writes it."""
    store = StatsStore(str(tmp_path))
    store.new_game("cr", "cricket", {"players": ["ann", "leftie"], "variant": "score"},
                   "ann", "rig", 1.0)
    i = 0
    # ann: 3 on a number, 1 dead wood  |  leftie: 1 on a number, 1 dead wood
    for score, sector, ring in [("T20", 20, "triple"), ("S19", 19, "single"),
                                ("BULL", 20, "bull"), ("S7", 7, "single")]:
        i += 1
        _throw(store, "cr", i, "ann", score, sector, ring)
    for score, sector, ring in [("S15", 15, "single"), ("S3", 3, "single")]:
        i += 1
        _throw(store, "cr", i, "leftie", score, sector, ring)
    store.finish_game("cr", 99.0, metric, kind, summary)
    store.close()
    return _app(tmp_path).get("/stats/run/cr").json()


def test_each_player_gets_their_own_number_not_the_winners(tmp_path):
    """THE report: both chips read 138 because both blocks read the shared game metric."""
    body = _seed(tmp_path)
    assert body["by_player"]["ann"]["hero"]["value"] == 138
    assert body["by_player"]["leftie"]["hero"]["value"] == 122, (
        "leftie scored 122 — the recap showed the winner's 138 for both")


def test_the_hero_says_points_not_score(tmp_path):
    body = _seed(tmp_path)
    assert body["by_player"]["ann"]["hero"]["label"] == "points"
    assert body["by_player"]["ann"]["hero"]["lower_better"] is False


def test_hit_rate_is_the_cricket_stat(tmp_path):
    """cricket is the one mode where "hit" is unambiguous — exactly
    seven numbers score, everything else is dead wood."""
    body = _seed(tmp_path)
    comps = {c["label"]: c for c in body["by_player"]["ann"]["companions"]}
    assert "Hit rate" in comps, comps
    assert comps["Hit rate"]["value"] == "75%", comps["Hit rate"]   # 3 of 4 on a number
    assert comps["Hit rate"]["sub"] == "3/4 on a number"
    lf = {c["label"]: c for c in body["by_player"]["leftie"]["companions"]}
    assert lf["Hit rate"]["value"] == "50%", lf["Hit rate"]         # 1 of 2


def test_bull_counts_as_a_hit_and_dead_wood_does_not(tmp_path):
    from trainer.stats.x01_metrics import cricket_hit
    assert cricket_hit({"ring": "bull", "sector": 20})
    assert cricket_hit({"ring": "25", "sector": 20})
    assert cricket_hit({"ring": "triple", "sector": 15})
    assert not cricket_hit({"ring": "triple", "sector": 14})
    assert not cricket_hit({"ring": "miss", "sector": None})


def test_closed_and_variant_replace_the_ambiguous_goal_tile(tmp_path):
    body = _seed(tmp_path)
    comps = {c["label"]: c for c in body["by_player"]["ann"]["companions"]}
    assert "Goal" not in comps, "cricket states the goal on the Variant tile, in words"
    assert comps["Closed"]["value"] == "7/7"
    assert comps["Variant"]["value"] == "Score"
    assert comps["Variant"]["sub"] == "most points wins"
    lf = {c["label"]: c for c in body["by_player"]["leftie"]["companions"]}
    assert lf["Closed"]["value"] == "5/7"


def test_noscore_is_darts_and_fewer_wins(tmp_path):
    s = {**SUMMARY, "variant": "noscore",
         "per_player": [dict(SUMMARY["per_player"][0]), dict(SUMMARY["per_player"][1])]}
    body = _seed(tmp_path, summary=s, metric=59.0, kind="lower_better")
    h = body["by_player"]["ann"]["hero"]
    assert h["label"] == "darts to close" and h["value"] == 59
    assert h["lower_better"] is True
    comps = {c["label"]: c for c in body["by_player"]["ann"]["companions"]}
    assert comps["Variant"]["sub"] == "fewest darts wins"


def test_the_goal_caption_is_gone_everywhere(tmp_path):
    """"Darts higher is better? lower is better!" — the Goal tile sat beside Darts and read as
    being about them. removed it entirely rather than re-wording it again: a
    companion is a RESULT, and the direction of the score rides on hero.lower_better (which is
    what actually draws the career arrow). Count-Up's second tile is now its 3-dart average."""
    store = StatsStore(str(tmp_path))
    store.new_game("cu", "count_up", {}, "ann", "rig", 1.0)
    _throw(store, "cu", 1, "ann", "T20", 20, "triple")
    store.finish_game("cu", 9.0, 60.0, "higher_better", {"game": "count_up", "score": 60})
    store.close()
    body = _app(tmp_path).get("/stats/run/cu").json()
    comps = {c["label"]: c for c in body["by_player"]["ann"]["companions"]}
    assert "Goal" not in comps and "Variant" not in comps, comps
    assert comps["3-dart avg"]["value"] == 180.0
    assert body["by_player"]["ann"]["hero"]["lower_better"] is False
