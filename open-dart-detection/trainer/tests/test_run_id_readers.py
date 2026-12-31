"""Run-id readers keep working for the old <rig>-<session>-<round> form and for r-<24 hex>."""
import time
from types import SimpleNamespace

from trainer.game_resume import base_run_id, family_run_ids
from trainer.ocd_verify import base_run
from trainer.pipeline.events import throw_run_id
from trainer.pipeline.score import post_x01_finish
from trainer.stats import chalk
from trainer.stats.practice import last7
from trainer.stats.recap import _recap_inputs
from trainer.stats.store import StatsStore

OLD = "pub-pi-session-1"
NEW = "r-" + "ab" * 12


def test_base_run_id_strips_only_a_trailing_seat() -> None:
    assert base_run_id(OLD) == OLD
    assert base_run_id(OLD + "-p0") == OLD
    assert base_run_id(NEW) == NEW
    assert base_run_id(NEW + "-p1") == NEW
    # -fin is not a seat. game_resume leaves it; ocd_verify strips the stack.
    assert base_run_id(NEW + "-p0-fin") == NEW + "-p0-fin"
    assert base_run(NEW + "-p0-fin") == NEW
    assert base_run(NEW + "-l2-fin") == NEW
    assert base_run(OLD + "-p0-fin") == OLD
    assert base_run(OLD) == OLD
    # "pub-pi-session-10" starts with "pub-pi-session-1" but is a different base.
    assert base_run("pub-pi-session-10") == "pub-pi-session-10"
    assert "pub-pi-session-10".startswith(OLD)


def test_family_run_ids_for_both_forms() -> None:
    active = [
        {"run_id": OLD + "-p0"}, {"run_id": OLD + "-p1"},
        {"run_id": NEW + "-p0"}, {"run_id": "other"},
    ]
    assert family_run_ids(active, OLD) == [OLD + "-p0", OLD + "-p1"]
    assert family_run_ids(active, NEW) == [NEW + "-p0"]


def test_last7_does_not_merge_bj_pi_with_bj_p0() -> None:
    now = 1_700_000_000.0

    def row(run: str) -> dict:
        return {"status": "finished", "ended_ts": now, "run_id": run, "mode": "x01",
                "player": "ann", "config": {}}

    games = [row(OLD), row("cy-p0"), row(NEW), row(NEW + "-p0")]
    match = next(item for item in last7(games, "ann", now) if item["label"] == "Match")
    # OLD stays intact, cy-p0 is its own game, NEW and NEW-p0 are one game.
    assert match["n"] == 3


def test_chalk_appends_seats_and_does_not_split_bj_pi() -> None:
    race = SimpleNamespace(per_player_stats=True, players=["ann", "bob"])
    solo = SimpleNamespace(per_player_stats=False)
    assert chalk.run_ids(race, OLD) == [OLD + "-p0", OLD + "-p1"]
    assert chalk.run_ids(race, NEW) == [NEW + "-p0", NEW + "-p1"]
    assert chalk.run_ids(solo, NEW) == [NEW]
    assert chalk._seat({"run_id": OLD}, ["ann", "bob"]) == 0
    assert chalk._seat({"run_id": OLD + "-p1"}, ["ann", "bob"]) == 1
    assert chalk._seat({"run_id": NEW + "-p0"}, ["ann", "bob"]) == 0
    assert chalk._seat({"run_id": NEW + "-bull", "context": {}}, ["ann", "bob"]) == 0


def test_throw_run_id_appends_suffixes() -> None:
    plain = SimpleNamespace(run_id=OLD, game=SimpleNamespace(name="x01", per_player_stats=False))
    assert throw_run_id(plain) == OLD
    seated = SimpleNamespace(
        run_id=NEW, game=SimpleNamespace(name="x01", per_player_stats=True, cur=1))
    assert throw_run_id(seated) == NEW + "-p1"
    bull = SimpleNamespace(
        run_id=OLD, game=SimpleNamespace(name="bulloff", per_player_stats=False))
    assert throw_run_id(bull) == OLD + "-bull"
    new_bull = SimpleNamespace(
        run_id=NEW, game=SimpleNamespace(name="bulloff", per_player_stats=False))
    assert throw_run_id(new_bull) == NEW + "-bull"


def test_finish_row_appends_fin() -> None:
    posted: list = []
    st = SimpleNamespace(config={})
    for run in (OLD, NEW):
        posted.clear()
        post_x01_finish(st, "rig", posted.append, "ann", 15, 40, "double", run)
        assert [p["run_id"] for p in posted] == [run, run + "-fin"]


def test_active_games_and_throws_with_rig_strip_only_a_bull_suffix(tmp_path) -> None:
    store = StatsStore(str(tmp_path))
    try:
        bare = "pub-pi-session-2"
        opaque = "r-" + "cd" * 12
        store.start_multi(
            [(OLD, "ann"), (OLD + "-bull", "ann"), (NEW, "bob"), (NEW + "-bull", "bob"),
             (bare, "cara"), (opaque, "cara")],
            "x01", {}, "rig-z", 1.0)
        active = [g["run_id"] for g in store.active_games()]
        assert OLD in active and NEW in active and bare in active
        assert OLD + "-bull" not in active and NEW + "-bull" not in active
        # These two bull ids have no games row: rig_id comes from stripping `-bull`.
        for base in (bare, opaque):
            store.add_throw(
                base + "-bull", 0, 0, 1.0, "25", 25, "single", 0.0, 0.0, None,
                "manual", False, False, {})
        by_run = {t["run_id"]: t["rig_id"] for t in store.throws_with_rig()}
        assert by_run[bare + "-bull"] == "rig-z"
        assert by_run[opaque + "-bull"] == "rig-z"
    finally:
        store.close()


def test_recap_does_not_treat_bj_pi_as_a_seat_suffix(tmp_path) -> None:
    store = StatsStore(str(tmp_path))
    try:
        store.new_game(OLD, "x01", {}, "ann", "rig", 1.0)
        store.new_game("cy-p0", "x01", {}, "bob", "rig", 2.0)
        got = _recap_inputs(store, OLD)
        assert got is not None
        _groups, _local, exclude = got
        assert OLD in exclude
        assert "cy-p0" not in exclude

        store.new_game(OLD + "-p0", "x01", {}, "ann", "rig", 3.0)
        store.new_game(OLD + "-p1", "x01", {}, "bob", "rig", 4.0)
        got_old = _recap_inputs(store, OLD + "-p0")
        assert got_old is not None
        assert OLD + "-p0" in got_old[2] and OLD + "-p1" in got_old[2]

        store.new_game(NEW + "-p0", "x01", {}, "ann", "rig", 5.0)
        store.new_game(NEW + "-p1", "x01", {}, "bob", "rig", 6.0)
        got_new = _recap_inputs(store, NEW + "-p0")
        assert got_new is not None
        assert NEW + "-p0" in got_new[2] and NEW + "-p1" in got_new[2]
        assert "cy-p0" not in got_new[2]
    finally:
        store.close()


def test_an_old_stored_run_id_is_not_rewritten(tmp_path) -> None:
    store = StatsStore(str(tmp_path))
    try:
        assert store._conn is not None
        store.new_game(OLD, "x01", {}, "ann", "rig", time.time())
        row = store._conn.execute("SELECT run_id FROM games").fetchone()
        assert row[0] == OLD
    finally:
        store.close()
