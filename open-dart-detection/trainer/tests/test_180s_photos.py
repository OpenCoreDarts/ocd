"""The photo of each 180 (180s photos): the board asks central for a player's 180s and
their pictures, and hands them to the tablet. The tablet never talks to central."""
import numpy as np
from fastapi.testclient import TestClient

from trainer.central_client import NullCentral
from trainer.server import create_app

JPEG = b"\xff\xd8\xff\xe0fake-jpeg\xff\xd9"
VISIT = {"ts": "2026-11-24T19:05:00Z", "run_id": "online-e8", "game_mode": "match501",
         "capture_id": "capture-s71c3-r0007-t03", "cameras": ["cam0", "cam1", "cam2"]}


def _blank():
    return {c: np.zeros((720, 1280, 3), np.uint8) for c in (0, 1, 2)}


class _Central(NullCentral):
    configured = True

    def __init__(self):
        super().__init__()
        self.asked, self.photos = [], []

    def get_big_visits(self, *, scope, tag=None, since=None, player=None, player_key=None, limit=50):
        self.asked.append({"scope": scope, "tag": tag, "since": since, "player": player,
                           "player_key": player_key})
        return [VISIT]

    def get_big_photo(self, capture_id, camera):
        self.photos.append((capture_id, camera))
        return JPEG if capture_id == VISIT["capture_id"] else None


def _app(tmp_path, central):
    app = create_app(str(tmp_path), capture_fn=_blank, ts_fn=lambda: "1", rig_id="rig-z",
                     submitter=central, batch_review=True)
    return TestClient(app), app.state.ctx


def test_a_players_180s_come_from_central_in_the_lists_scope(tmp_path):
    central = _Central()
    cl, _ = _app(tmp_path, central)
    d = cl.get("/leaderboard/180s/visits?scope=board&player=ann&player_key=p_1&since=100").json()
    assert d["visits"] == [VISIT]
    assert central.asked == [{"scope": "board", "tag": "board:rig-z", "since": 100.0,
                              "player": "ann", "player_key": "p_1"}]
    cl.get("/leaderboard/180s/visits?scope=global&player=ann")
    assert central.asked[-1]["tag"] is None and central.asked[-1]["scope"] == "global"


def test_the_group_scope_names_the_group(tmp_path):
    central = _Central()
    cl, ctx = _app(tmp_path, central)
    ctx.groups.add("pub")
    cl.get("/leaderboard/180s/visits?scope=group&player=ann")
    assert central.asked[-1]["tag"] == "group:%s" % ctx.groups.list()[0]["hash"]


def test_without_central_the_list_says_offline(tmp_path):
    cl, _ = _app(tmp_path, NullCentral())
    assert cl.get("/leaderboard/180s/visits?scope=global&player=ann").json() == {"visits": [], "offline": True}


def test_the_photo_is_handed_over_and_kept(tmp_path):
    central = _Central()
    cl, _ = _app(tmp_path, central)
    url = "/leaderboard/180s/photo/%s/cam1" % VISIT["capture_id"]
    r = cl.get(url)
    assert r.status_code == 200 and r.content == JPEG and r.headers["content-type"] == "image/jpeg"
    assert cl.get(url).content == JPEG
    assert central.photos == [(VISIT["capture_id"], "cam1")]      # the second came from the board's cache


def test_no_photo_is_a_404(tmp_path):
    cl, _ = _app(tmp_path, _Central())
    assert cl.get("/leaderboard/180s/photo/session-1-r0001-t01/cam0").status_code == 404


def test_names_are_checked_before_anything_is_asked(tmp_path):
    central = _Central()
    cl, _ = _app(tmp_path, central)
    for bad in ("..%2F..%2Fetc/cam0", "x/camera1", "x/..", "a%20b/cam0"):
        assert cl.get("/leaderboard/180s/photo/" + bad).status_code in (404, 422)
    assert central.photos == []


def test_a_capture_id_with_a_trailing_line_break_is_refused(tmp_path):
    central = _Central()
    cl, _ = _app(tmp_path, central)
    r = cl.get("/leaderboard/180s/photo/%s%%0A/cam1" % VISIT["capture_id"])
    assert r.status_code in (404, 422)
    assert central.photos == []


def test_a_camera_name_with_a_trailing_line_break_is_refused(tmp_path):
    central = _Central()
    cl, _ = _app(tmp_path, central)
    r = cl.get("/leaderboard/180s/photo/%s/cam1%%0A" % VISIT["capture_id"])
    assert r.status_code in (404, 422)
    assert central.photos == []


def test_the_cache_keeps_at_most_its_cap(tmp_path, monkeypatch):
    from trainer.routes import big_photos
    monkeypatch.setattr(big_photos, "CACHE_MAX", 2)
    central = _Central()
    central.get_big_photo = lambda capture_id, camera: JPEG
    cl, _ = _app(tmp_path, central)
    for i in range(4):
        assert cl.get("/leaderboard/180s/photo/session-%d-r0001-t03/cam0" % i).status_code == 200
    assert len(list((tmp_path / "big_photos").glob("*.jpg"))) == 2
