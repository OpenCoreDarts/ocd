"""No default 'player': a player is a NAME — 3+ chars, and the legacy default is reserved.

(4am, staring at a highest-finish board led by nobody): anonymous rows can
never be claimed by a 12-word identity, they pollute every leaderboard, and they split one
human's history across names. The FE refuses to start a game without a valid player; these pin
the server-side halves — the roster never learns junk names, and the reserved name never ranks.
"""
from trainer.leaderboard import LocalLeaderboard
from trainer.roster import Roster


def test_roster_refuses_short_and_reserved_names(tmp_path):
    r = Roster(str(tmp_path))
    r.remember("player")          # the legacy default
    r.remember("ab")              # too short
    r.remember("ann")
    assert [x["name"] for x in r.recent(10)] == ["ann"]


def test_roster_recent_hides_legacy_pollution(tmp_path):
    """Rows written before the rule (a, b, player) stay in the file — nothing-lost — but stop
    being offered in the picker."""
    r = Roster(str(tmp_path))
    r._rows = [{"name": "player", "npub": None, "last_seen": 3.0},
               {"name": "a", "npub": None, "last_seen": 2.0},
               {"name": "ann", "npub": None, "last_seen": 1.0}]
    assert [x["name"] for x in r.recent(10)] == ["ann"]


def test_leaderboard_reserved_name_never_ranks(tmp_path):
    lb = LocalLeaderboard(str(tmp_path))
    lb.add({"player": "player", "game_mode": "count_up", "metric": 999.0,
            "metric_kind": "higher_better", "run_id": "r1"}, ts="1")
    lb.add({"player": "ann", "game_mode": "count_up", "metric": 100.0,
            "metric_kind": "higher_better", "run_id": "r2"}, ts="2")
    assert [e["player"] for e in lb.top("count_up", 10)] == ["ann"]
