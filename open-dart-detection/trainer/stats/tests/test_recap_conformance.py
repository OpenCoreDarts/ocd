"""Every registered mode reaches its own recap — swept over the GAMES registry.

`/stats/run` 500'd for EVERY finished match501 because
`MultiPlayer.state()` writes `three_dart_avg` as a per-player LIST (since 0.9.63) while
`recap._companions_x01` did `float()` on it. Three weeks of matches, no test noticed,
because every recap test hand-writes its summary dict — so none of them ever saw the shape
a real game actually produces.

This sweep closes that gap the way test_packs_conformance closes it for packs: it walks
`registry.modes()`, PLAYS each mode with real Throws, and feeds the game's OWN `state()` to
`build_recap`. A new mode, or a new field on an existing one, is covered the day it lands.

Two claims, both about what the player sees:
  * the recap must not raise (a raise is "stats unavailable" on the board);
  * `hero.value` must be a scalar — a list there renders as "51.8,38.7" in the big number.
"""
import pytest

from trainer.games.base import Throw
from trainer.games.registry import modes, make_game
from trainer.stats import recap
from trainer.stats.store import StatsStore

# A spread wide enough to finish the counting modes and to walk the target ladders.
_SEQ = [Throw("T20", 20, "triple", 0.0, 103.0), Throw("S20", 20, "single", 0.0, 130.0),
        Throw("D20", 20, "double", 0.0, 166.0), Throw("BULL", 20, "bull", 0.0, 0.0),
        Throw("S1", 1, "single", 30.0, 100.0), Throw("MISS", None, "miss", None, None),
        Throw("S19", 19, "single", -30.0, 100.0), Throw("D16", 16, "double", -120.0, 110.0)]

_CONFIG = {"rounds": 3, "start": 101, "double_out": True, "legs_to_win": 2, "legs": 2, "goal": 1}


def _play(mode, players):
    # Party 501 plays 301 or 501 and refuses anything else
    own = {"start": 301} if mode == "party501" else {}
    g = make_game(mode, {**_CONFIG, **own, "players": list(players)})
    for i in range(240):
        if getattr(g, "is_over", False):
            break
        g.apply_throw(_SEQ[i % len(_SEQ)])
        new_visit = getattr(g, "new_visit", None)
        if not getattr(g, "is_over", False) and (i + 1) % 3 == 0 and callable(new_visit):
            new_visit()
    return g


def _store_run(tmp_path, mode, g, players):
    """Persist exactly as pipeline.score.record_highscore does: per-player `-pN` rows when the
    game asks for them, one shared row otherwise, and the game's own state() as the summary."""
    s = StatsStore(str(tmp_path))
    if getattr(g, "per_player_stats", False) and hasattr(g, "standings"):
        rows = [("run-p%d" % i, sub, players[i]) for i, sub in enumerate(g.games)]
    else:
        rows = [("run", g, players[0])]
    for rid, sub, owner in rows:
        s.new_game(rid, mode, {}, owner, "rig", 1.0)
        for j, name in enumerate(players):
            s.add_throw(run_id=rid, round_idx=1, dart_in_visit=1 + j, captured_ts=2.0 + j,
                        score="T20", sector=20, ring="triple", x_mm=0.0, y_mm=103.0,
                        proposed_mm={"x": 0.0, "y": 103.0}, source="model", corrected=False,
                        late_add=False, context={"thrower": name}, model_version="m1")
        s.finish_game(rid, 9.0, float(getattr(sub, "metric", 0) or 0),
                      getattr(sub, "metric_kind", "higher_better"), sub.state())
    return s, rows[0][0]


# Party / head-to-head modes refuse below their minimum; skip those cells.
_MIN_PLAYERS = {
    "match501": 2,
    "party501": 2,
    "gotcha": 2,
    "killer": 3,
    "tictactoe": 2,
    "pin_sniper": 2,
    "beat_score": 2,
    "scram": 2,
}


@pytest.mark.parametrize("mode", modes())
@pytest.mark.parametrize("n_players", [1, 2])
def test_every_mode_builds_a_recap_with_a_scalar_hero(tmp_path, mode, n_players):
    players = ["ann", "bob"][:n_players]
    need = _MIN_PLAYERS.get(mode)
    if need is not None and n_players < need:
        pytest.skip("%s needs ≥%d players" % (mode, need))
    g = _play(mode, players)
    store, run_id = _store_run(tmp_path, mode, g, players)
    body = recap.build_recap(store, run_id)          # raised TypeError for match501 pre-fix
    assert body["by_player"], mode
    for name, block in body["by_player"].items():
        value = block["hero"]["value"]
        assert not isinstance(value, (list, dict, tuple)), \
            "%s/%dP hero.value for %s is %r — a scalar reader will format it as junk" \
            % (mode, n_players, name, value)
