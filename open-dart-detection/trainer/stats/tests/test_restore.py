"""restore_into(): central's record -> local stats.db rows. Idempotent, backfilled=1,
and pre-run_id throws land in one synthetic 'legacy-<session>-<mode>' game per (session, mode)."""
from trainer.stats.restore import restore_into
from trainer.stats.store import StatsStore

RECORD = {
    "player_id": "resto",
    "games": [{"run_id": "rig-s1-7", "game_mode": "x01", "metric": 9.0,
               "metric_kind": "lower_better", "game_config": {"start": 501},
               "details": {"three_dart_avg": 167.0}, "created_ts": "2026-07-15T01:00:00"}],
    "throws": [
        {"run_id": "rig-s1-7", "game_mode": "x01", "round": 7, "dart_index": 1, "score": "D20",
         "sector": 20, "ring": "double", "confirmed_mm": {"x": 0.0, "y": 166.0},
         "proposed_mm": None, "source": "manual", "corrected": False,
         "context": {"at_double": True}, "captured_ts": 1789.5,
         "created_ts": "2026-07-15T01:00:01", "session_id": "s1", "rig_id": "rig"},
        {"run_id": None, "game_mode": "count_up", "round": 2, "dart_index": 1, "score": "T20",
         "sector": 20, "ring": "triple", "confirmed_mm": {"x": 0.0, "y": 103.0},
         "proposed_mm": None, "source": "manual", "corrected": False, "context": None,
         "captured_ts": None, "created_ts": "2026-06-01T12:00:00", "session_id": "s0",
         "rig_id": "rig"},
    ],
}


def test_restore_writes_games_throws_and_legacy_bucket(tmp_path):
    store = StatsStore(str(tmp_path))
    n = restore_into(store, RECORD)
    assert n == {"games": 2, "throws": 2}          # 1 real + 1 synthetic legacy game

    games = {g["run_id"]: g for g in store.games()}
    assert games["rig-s1-7"]["status"] == "finished" and games["rig-s1-7"]["metric"] == 9.0
    assert games["legacy-s0-count_up"]["status"] == "legacy"

    t1 = store.throws("rig-s1-7")[0]
    assert t1["backfilled"] == 1 and t1["captured_ts"] == 1789.5
    assert t1["context"] == {"at_double": True}
    t2 = store.throws("legacy-s0-count_up")[0]
    assert t2["backfilled"] == 1 and t2["captured_ts"] > 0   # created_ts fallback (epoch seconds)


def test_restore_is_idempotent(tmp_path):
    store = StatsStore(str(tmp_path))
    restore_into(store, RECORD)
    n = restore_into(store, RECORD)
    assert n == {"games": 0, "throws": 0}
    assert len(store.games()) == 2


# --- leaderboard keys ---------------------------------------------------------------

def _hs(run_id, key, cfg, metric=20.0, kind="lower_better", details=None):
    return {"run_id": run_id, "game_mode": key, "metric": metric, "metric_kind": kind,
            "game_config": cfg, "details": details or {}, "created_ts": "2026-11-20T20:00:00"}


def _t(run_id, game, score="T20", ring="triple", sector=20, ctx=None):
    return {"run_id": run_id, "game_mode": game, "round": 1, "dart_index": 1, "score": score,
            "sector": sector, "ring": ring, "confirmed_mm": {"x": 0.0, "y": 103.0},
            "proposed_mm": {"x": 0.0, "y": 103.0}, "source": "model", "corrected": False,
            "context": ctx or {}, "captured_ts": 1795000000.0,
            "created_ts": "2026-11-20T20:00:01", "session_id": "s9", "rig_id": "rig"}


CENTRAL_SHAPED = {
    "player_id": "resto",
    "games": [
        _hs("r-170", "x01_170", {"start": 170, "players": ["resto"]}),
        _hs("r-170-fin", "x01_finish", {"start": 170, "players": ["resto"]}, metric=40.0),
        _hs("r-so", "x01_501_so", {"players": ["resto"]}),           # no start in the config
        # central's real shape: reach x 10000 + points (busted on D5 at -3), details carry the score
        _hs("r-bob", "bobs_27_reach", {"players": ["resto"]}, metric=49997.0, kind="higher_better",
            details={"game": "bobs_27", "score": -3, "busted": True}),
        _hs("r-bob", "bobs_27", {"players": ["resto"]}, metric=-3.0),   # a second row, same run
        _hs("r-bob2", "bobs_27_reach", {}, metric=220412.0, kind="higher_better"),   # no details
        # an instant-win Shanghai: the board ranks the darts it took, the game scores points
        _hs("r-sh", "shanghai_hit", {}, metric=9.0, details={"round": 3, "score": 28}),
        _hs("r-sh2", "shanghai_hit", {}, metric=6.0),                    # score unknown
        _hs("r-cr", "checkout_routes_custom", {"routes": "D16,D16,D16", "rounds": 10}),
    ],
    "throws": [_t("r-170", "x01"), _t("r-so", "x01"), _t("r-bob", "bobs_27"),
               _t("r-cr", "checkout_routes"),
               # a match has no Highscore row: it stays legacy (one seat's darts cannot tell a
               # lost match from an abandoned one)
               _t("r-m", "match501", ctx={"leg": 1, "leg_won": True})],
}


def test_a_restored_game_is_filed_under_its_own_name_not_its_leaderboard_key(tmp_path):
    from trainer.stats.window import collect, available
    store = StatsStore(str(tmp_path))
    restore_into(store, CENTRAL_SHAPED)
    games = {g["run_id"]: g for g in store.games()}
    assert "r-170-fin" not in games                       # the checkout's board row is no game
    assert games["r-170"]["mode"] == "x01" and games["r-170"]["config"]["start"] == 170
    assert games["r-so"]["mode"] == "x01" and games["r-so"]["config"]["double_out"] is False
    assert (games["r-bob"]["mode"], games["r-bob"]["metric"]) == ("bobs_27", -3.0)
    assert games["r-bob2"]["metric"] == 412.0                 # decoded: finished (22) at 412
    assert (games["r-sh"]["mode"], games["r-sh"]["metric"], games["r-sh"]["metric_kind"]) == \
        ("shanghai", 28.0, "higher_better")
    assert games["r-sh2"]["metric"] is None                    # never the darts in a points column
    assert games["r-cr"]["mode"] == "checkout_routes"
    assert games["r-m"]["mode"] == "match501" and games["r-m"]["status"] == "legacy"
    keys = {a["key"] for a in available(collect(store, "resto"))}
    assert {"x01:170_do", "x01:501_so", "bobs_27", "checkout_routes:custom"} <= keys


def test_a_board_restored_before_the_fix_is_healed_on_open_and_live_rows_are_untouched(tmp_path):
    store = StatsStore(str(tmp_path))
    # what the old restore_into wrote: leaderboard keys as modes, the checkout row as a game
    for run, key, cfg, metric, kind, det in (
            ("o-170", "x01_170", {"start": 170}, 21.0, "lower_better", {}),
            ("o-fin", "x01_finish", {}, 40.0, "higher_better", {}),
            ("o-bob", "bobs_27_reach", {}, 49997.0, "higher_better", {"score": -3}),
            ("o-sh", "shanghai_hit", {}, 9.0, "lower_better", {"score": 28})):
        store.new_game(run, key, cfg, "resto", None, 1.0)
        store.finish_game(run, 2.0, metric, kind, det)
    store.new_game("live", "x01", {"start": 501}, "resto", "rig", 3.0)     # a live game
    store.finish_game("live", 4.0, 18.0, "lower_better", {})
    store._close_unlocked()
    again = StatsStore(str(tmp_path))
    g = {r["run_id"]: r for r in again.games()}
    assert (g["o-170"]["mode"], g["o-170"]["config"]) == ("x01", {"start": 170, "double_out": True})
    assert (g["o-bob"]["mode"], g["o-bob"]["metric"]) == ("bobs_27", -3.0)
    assert (g["o-sh"]["mode"], g["o-sh"]["metric"], g["o-sh"]["metric_kind"]) == \
        ("shanghai", 28.0, "higher_better")
    assert g["o-170"]["metric"] == 21.0                                              # darts both ways
    assert g["o-fin"]["mode"] == "x01_finish" and g["o-fin"]["status"] == "legacy"   # kept, out
    assert g["live"]["mode"] == "x01" and g["live"]["config"] == {"start": 501}
    assert StatsStore(str(tmp_path)).games() == again.games()                        # idempotent


def test_a_restored_bobs_27_reads_as_points_on_stats_and_home(tmp_path):
    """One busted Bob's 27 from central read "Average 49997" on Stats,
    Recap and Home."""
    from trainer.stats.player import build_player_stats
    from trainer.stats.recent import recent_games
    store = StatsStore(str(tmp_path))
    restore_into(store, {"player_id": "resto", "throws": [], "games": [
        _hs("b1", "bobs_27_reach", {"players": ["resto"]}, metric=49997.0, kind="higher_better",
            details={"score": -3})]})
    assert recent_games(store.games(), "resto")[0]["last"]["value"] == -3.0
    page = str(build_player_stats(store, "resto", "bobs_27", 10))
    assert "49997" not in page


def test_restore_maps_dart_origin_and_only_detected_restored_rows_count_as_measured(tmp_path):
    from trainer.stats.target_miss import measured
    store = StatsStore(str(tmp_path))
    rec = {
        "player_id": "resto",
        "games": [_hs("r-orig", "x01", {"start": 501})],
        "throws": [
            {**_t("r-orig", "x01", "S20", "single", 20), "confirmed_mm": {"x": 0.0, "y": 140.0},
             "proposed_mm": {"x": 0.0, "y": 140.0}, "dart_index": 1, "dart_origin": "detected"},
            {**_t("r-orig", "x01", "S20", "single", 20), "confirmed_mm": {"x": 0.0, "y": 140.0},
             "proposed_mm": {"x": 0.0, "y": 140.0}, "dart_index": 2, "dart_origin": "added_by_player"},
            {**_t("r-orig", "x01", "S20", "single", 20), "confirmed_mm": {"x": 0.0, "y": 140.0},
             "proposed_mm": {"x": 0.0, "y": 140.0}, "dart_index": 3, "dart_origin": None},
            {**_t("r-orig", "x01", "MISS", "miss", None), "confirmed_mm": None,
             "proposed_mm": None, "round": 2, "dart_index": 1, "dart_origin": "bounce_by_player"},
        ],
    }
    restore_into(store, rec)
    ts = store.throws("r-orig")
    det, man, old, bnc = ts
    assert det["late_add"] == 0 and det["context"]["dart_origin"] == "detected" and measured(det) is True
    assert man["late_add"] == 1 and measured(man) is False
    assert old["late_add"] == 0 and old["backfilled"] == 1 and measured(old) is False
    assert bnc["late_add"] == 1 and bnc["bounce"] == 1 and measured(bnc) is False


def test_restore_canonicalizes_per_target_treble_and_group_builder_keys(tmp_path):
    store = StatsStore(str(tmp_path))
    rec = {
        "player_id": "resto",
        "games": [
            _hs("t14", "treble20_t14", {}, metric=7.0, kind="higher_better"),
            _hs("t14d", "treble20_t14_60d", {}, metric=14.0, kind="higher_better"),
            _hs("tu19", "treble20_until_t19", {}, metric=11.0, kind="lower_better"),
            _hs("gb19", "group_builder_19", {}, metric=18.5, kind="lower_better"),
            _hs("gb19r", "group_builder_19_10r", {}, metric=12.0, kind="lower_better"),
        ],
        "throws": [],
    }
    restore_into(store, rec)
    g = {r["run_id"]: r for r in store.games()}
    assert (g["t14"]["mode"], g["t14"]["config"]) == ("treble20", {"target": 14})
    assert (g["t14d"]["mode"], g["t14d"]["config"]) == ("treble20", {"target": 14, "darts": 60})
    assert (g["tu19"]["mode"], g["tu19"]["config"]) == ("treble20_until", {"target": 19})
    assert (g["gb19"]["mode"], g["gb19"]["config"]) == ("group_builder", {"target": 19})
    assert (g["gb19r"]["mode"], g["gb19r"]["config"]) == ("group_builder", {"target": 19, "rounds": 10})
