"""Local board memory of known players, for quick multiplayer setup. Keyed by normalized name;
stores the npub (public) when known; never words/nsec; never central."""
from trainer.roster import Roster


def test_upsert_by_normalized_name_and_recency(tmp_path):
    r = Roster(str(tmp_path))
    r.remember("Ann", ts=1.0)
    r.remember("Bob", ts=2.0)
    r.remember("  ann ", ts=3.0)              # same player, refreshes recency
    names = [p["name"] for p in r.recent()]
    assert names == ["ann", "bob"]            # ann most-recent, deduped
    assert len(r.recent()) == 2


def test_npub_filled_when_known(tmp_path):
    r = Roster(str(tmp_path))
    r.remember("ann", ts=1.0)
    r.remember("ann", npub="npub1abc", ts=2.0)
    assert r.recent()[0]["npub"] == "npub1abc"


def test_cap_keeps_recent(tmp_path):
    r = Roster(str(tmp_path))
    for i in range(210):
        r.remember("p%03d" % i, ts=float(i))
    assert len(r.recent(20)) == 20            # returns 20
    # the on-disk file keeps at most 200 (see test_roster_eviction.py)
    import json
    stored = json.loads((tmp_path / "players.json").read_text())
    assert len(stored) <= 200
    assert r.recent(20)[0]["name"] == "p209"  # most-recent first


def test_persists_across_instances(tmp_path):
    Roster(str(tmp_path)).remember("ann", npub="npub1x", ts=1.0)
    assert Roster(str(tmp_path)).recent()[0] == {"name": "ann", "npub": "npub1x", "last_seen": 1.0}


def test_remove_drops_the_row(tmp_path):
    from trainer.roster import Roster
    r = Roster(str(tmp_path))
    r.remember("Ann", ts=1.0)
    r.remember("Bob", ts=2.0)
    assert r.remove("  ann ") is True                 # normalized match
    assert [p["name"] for p in r.recent()] == ["bob"]
    assert r.remove("ann") is False                   # already gone
    assert [p["name"] for p in Roster(str(tmp_path)).recent()] == ["bob"]   # persisted


def test_roster_remove_endpoint(tmp_path, mk_app):
    import numpy as np
    from fastapi.testclient import TestClient
    def _frames():
        f = np.zeros((720, 1280, 3), np.uint8)
        return {0: f, 1: f.copy(), 2: f.copy()}
    c = TestClient(mk_app(_frames,
                              telemetry_start=False))
    c.post("/game/new", json={"mode": "count_up", "player": "Ann",
                              "config": {"players": ["Ann", "Bob"]}})
    assert c.post("/roster/remove", json={"player": "Ann"}).json() == {"removed": True}
    assert [p["name"] for p in c.get("/roster").json()["players"]] == ["Bob"]
    assert c.post("/roster/remove", json={"player": "Ann"}).json() == {"removed": False}


def test_roster_endpoint_lists_players_seen_in_games(tmp_path, mk_app):
    import numpy as np
    from fastapi.testclient import TestClient
    def _frames():
        f = np.zeros((720, 1280, 3), np.uint8)
        return {0: f, 1: f.copy(), 2: f.copy()}
    c = TestClient(mk_app(_frames,
                              telemetry_start=False))
    c.post("/game/new", json={"mode": "count_up", "player": "Ann",
                              "config": {"players": ["Ann", "Bob"]}})
    names = [p["name"] for p in c.get("/roster").json()["players"]]
    assert set(names) == {"Ann", "Bob"}


def test_set_color_persists_and_recent_returns_it(tmp_path):
    r = Roster(str(tmp_path))
    r.remember("Ann", ts=1.0)
    assert r.set_color("  ANN ", "#FF5200") is True    # normalized match, stored lowercase
    assert r.color("ann") == "#ff5200"
    assert Roster(str(tmp_path)).recent()[0]["color"] == "#ff5200"   # persisted


def test_set_color_creates_row_before_first_game(tmp_path):
    # picking a color in setup must work before the player's first game
    r = Roster(str(tmp_path))
    assert r.set_color("Bob", "#00ffff") is True
    assert [p["name"] for p in r.recent()] == ["bob"]


def test_set_color_rejects_reserved_names(tmp_path):
    r = Roster(str(tmp_path))
    assert r.set_color("player", "#ff0000") is False
    assert r.set_color("ab", "#ff0000") is False
    assert r.recent() == []


def test_remember_preserves_color(tmp_path):
    r = Roster(str(tmp_path))
    r.set_color("Ann", "#80ff00")
    r.remember("Ann", ts=2.0)
    assert r.color("ann") == "#80ff00"


def test_clear_color(tmp_path):
    r = Roster(str(tmp_path))
    r.set_color("Ann", "#80ff00")
    assert r.set_color("Ann", None) is True
    assert r.color("Ann") is None
    assert "color" not in Roster(str(tmp_path)).recent()[0]


def test_set_checkout_persists_and_defaults_to_d20(tmp_path):
    r = Roster(str(tmp_path))
    r.remember("Ann", ts=1.0)
    assert r.checkout_style("ann") == "d20"            # missing field
    assert r.set_checkout("  ANN ", "D16") is True     # normalized, stored lowercase
    assert r.checkout_style("ann") == "d16"
    assert Roster(str(tmp_path)).recent()[0]["checkout"] == "d16"


def test_set_checkout_rejects_unknown_and_reserved(tmp_path):
    r = Roster(str(tmp_path))
    assert r.set_checkout("Ann", "cascade") is False
    assert r.set_checkout("player", "d16") is False
    assert r.set_checkout("ab", "d16") is False
    assert r.recent() == []


def test_clear_checkout(tmp_path):
    r = Roster(str(tmp_path))
    r.set_checkout("Ann", "aggressive")
    assert r.set_checkout("Ann", None) is True
    assert r.checkout_style("Ann") == "d20"
    assert "checkout" not in Roster(str(tmp_path)).recent()[0]


def test_remember_preserves_checkout(tmp_path):
    r = Roster(str(tmp_path))
    r.set_checkout("Ann", "d16")
    r.remember("Ann", ts=2.0)
    assert r.checkout_style("ann") == "d16"


def test_entered_capitals_are_kept_for_display(tmp_path):
    """Lookup stays lowercase; the entered form is what screens show."""
    r = Roster(str(tmp_path))
    r.remember("Sam", ts=1.0)
    assert r.recent()[0]["name"] == "sam"
    assert r.display("sam") == "Sam"
    r.remember("sam", ts=2.0)                 # game-start often re-sends the key
    assert r.display("SAM") == "Sam"
    assert r.shown(r.listed())[0]["name"] == "Sam"
    r.remember("sam", ts=3.0)
    assert Roster(str(tmp_path)).display("sam") == "Sam"
