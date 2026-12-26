"""Local and Group boards ask central for BOTH their scope and the variant.

Central took one tag, and the variant won: Local Cricket/Clock (on a board with no local rows yet) and Group
Cricket/Clock listed every board's runs worldwide — on Group even untrusted rigs' and opted-out players', since
the Global gates do not run there. The board now sends both tags; central ANDs them. The scope tag goes first:
an old central keeps only the LAST value of a repeated parameter, the variant, which is exactly today's answer.
"""
import json
import time

from fastapi.testclient import TestClient

from trainer.boards import group_hash
from trainer.server import create_app
from trainer.tests.test_leaderboard_pending import _iso, _row
from trainer.tests.test_server_boards import _Sub, _frames


class _Asked(_Sub):
    def __init__(self, entries=None):
        super().__init__()
        self.entries = entries or []
        self.asked = []

    def get_leaderboard(self, mode, limit=20, tag=None, scope=None, since=None):
        self.asked.append((mode, tag, scope))
        return list(self.entries)


def _app(tmp_path, central, rows=None):
    (tmp_path / "highscores.json").write_text(json.dumps({"cricket": rows or []}))
    return TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", rig_id="rig-z",
                                 submitter=central, telemetry_start=False))


def test_group_asks_for_the_group_and_the_variant(tmp_path):
    central = _Asked()
    cl = _app(tmp_path, central)
    cl.post("/settings/groups", json={"passphrase": "pub"})
    cl.get("/leaderboard?mode=cricket&scope=group&tag=variant%3Ascore")
    assert central.asked[-1] == ("cricket", ["group:%s" % group_hash("pub"), "variant:score"], "group")


def test_group_without_a_variant_asks_for_the_group_alone(tmp_path):
    central = _Asked()
    cl = _app(tmp_path, central)
    cl.post("/settings/groups", json={"passphrase": "pub"})
    cl.get("/leaderboard?mode=x01_501_do&scope=group")
    assert central.asked[-1] == ("x01_501_do", "group:%s" % group_hash("pub"), "group")


def test_an_empty_local_board_asks_central_for_this_board_and_the_variant(tmp_path):
    central = _Asked()
    cl = _app(tmp_path, central)
    cl.get("/leaderboard?mode=cricket&scope=board&tag=variant%3Ascore")
    assert central.asked[-1] == ("cricket", ["board:rig-z", "variant:score"], "board")


def test_an_empty_local_board_without_a_variant_asks_for_this_board(tmp_path):
    central = _Asked()
    cl = _app(tmp_path, central)
    cl.get("/leaderboard?mode=x01_501_do&scope=board")
    assert central.asked[-1] == ("x01_501_do", "board:rig-z", "board")


def test_global_still_asks_for_the_variant_alone(tmp_path):
    central = _Asked()
    cl = _app(tmp_path, central)
    cl.get("/leaderboard?mode=cricket&scope=global&tag=variant%3Ascore")
    assert central.asked[-1] == ("cricket", "variant:score", "global")


def test_group_pending_merges_only_runs_of_that_group(tmp_path):
    now = time.time()
    mine = _row("ann", 30.0, now - 60)
    mine["tags"] = ["variant:score", "group:%s" % group_hash("pub")]
    elsewhere = _row("bob", 31.0, now - 30)
    elsewhere["tags"] = ["variant:score"]                     # played before this board joined the group
    central = _Asked([{"player": "cam", "metric": 40.0, "ts": _iso(now - 9e5), "rig_id": "other"}])
    cl = _app(tmp_path, central, [mine, elsewhere])
    cl.post("/settings/groups", json={"passphrase": "pub"})
    e = cl.get("/leaderboard?mode=cricket&scope=group&tag=variant%3Ascore").json()["entries"]
    assert sorted(x["player"] for x in e) == ["ann", "cam"]
