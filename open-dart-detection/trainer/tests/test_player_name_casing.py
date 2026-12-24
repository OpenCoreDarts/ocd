"""Never auto-capitalize player names.

Lookup keys stay lowercase. Display, recap and stats keep the entered form.
Name fields tell the soft keyboard not to capitalize.
"""
from pathlib import Path

from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.stats.recap import build_recap, display_name
from trainer.stats.store import StatsStore

UI = Path(__file__).resolve().parents[1] / "ui"
NAME_INPUTS = (
    'id="play-add"',
    'id="user-add"',
    'id="guest-display"',
    'id="claim-rename-name"',
    'id="claim-import-name"',
    'id="t-entrant-name"',
)


def _app(tmp_path):
    return TestClient(create_app(
        str(tmp_path), capture_fn=lambda: {}, ts_fn=lambda: "1", telemetry_start=False))


def _finished_leg(store, run, player, ts=1.0):
    store.new_game(run, "x01", {"start": 501}, player, "rig", ts)
    store.add_throw(
        run_id=run, round_idx=1, dart_in_visit=1, captured_ts=ts + 1,
        score="T20", sector=20, ring="triple", x_mm=0.0, y_mm=103.0,
        proposed_mm={"x": 0.0, "y": 103.0}, source="model", corrected=False,
        late_add=False, context={}, model_version="m1")
    store.finish_game(run, ts + 2, 15.0, "lower_better",
                      {"game": "x01", "darts": 15, "three_dart_avg": 100.2, "start": 501})


def test_name_inputs_do_not_autocapitalize():
    html = (UI / "index.html").read_text()
    for marker in NAME_INPUTS:
        start = html.index(marker)
        tag = html[html.rfind("<input", 0, start):html.index(">", start) + 1]
        assert 'autocapitalize="none"' in tag, tag
        assert 'autocorrect="off"' in tag, tag
    setup = (UI / "src" / "panes" / "setup.ts").read_text()
    assert 'id="slot-\'+i+\'"' in setup
    slot = setup[setup.index('id="slot-\'+i+\'"'):setup.index('id="slot-\'+i+\'"') + 280]
    assert 'autocapitalize="none"' in slot
    assert 'autocorrect="off"' in slot


def test_display_name_keeps_the_entered_string():
    assert display_name("sam") == "sam"
    assert display_name("  Sam ") == "Sam"
    assert display_name("") == "Player"


def test_build_recap_keeps_entered_lowercase_name(tmp_path):
    store = StatsStore(str(tmp_path))
    _finished_leg(store, "run-z", "sam")
    body = build_recap(store, "run-z")
    store.close()
    assert body["players"][0]["name"] == "sam"
    assert body["players"][0]["display"] == "sam"
    assert body["by_player"]["sam"]["display"] == "sam"


def test_recap_keeps_entered_lowercase_name(tmp_path):
    store = StatsStore(str(tmp_path))
    _finished_leg(store, "run-z", "sam")
    store.close()
    c = _app(tmp_path)
    c.post("/roster", json={"player": "sam"})
    body = c.get("/stats/run/run-z").json()
    assert body["players"][0]["name"] == "sam"
    assert body["players"][0]["display"] == "sam"
    assert body["by_player"]["sam"]["display"] == "sam"


def test_recap_keeps_the_stored_form_even_before_the_roster_row(tmp_path):
    store = StatsStore(str(tmp_path))
    _finished_leg(store, "run-z", "sam")
    store.close()
    body = _app(tmp_path).get("/stats/run/run-z").json()
    assert body["players"][0]["display"] == "sam"
    assert body["by_player"]["sam"]["display"] == "sam"


def test_recap_does_not_lowercase_a_name_that_was_entered_with_a_capital(tmp_path):
    store = StatsStore(str(tmp_path))
    _finished_leg(store, "run-a", "Ann")
    store.close()
    body = _app(tmp_path).get("/stats/run/run-a").json()
    assert body["players"][0]["name"] == "ann"
    assert body["players"][0]["display"] == "Ann"
    assert body["by_player"]["ann"]["display"] == "Ann"


def test_recap_keeps_entered_mixed_case_and_a_capitals_rename(tmp_path):
    store = StatsStore(str(tmp_path))
    _finished_leg(store, "run-z", "sam")
    store.close()
    c = _app(tmp_path)
    assert c.post("/roster", json={"player": "Sam"}).status_code == 200
    body = c.get("/stats/run/run-z").json()
    assert body["players"][0]["display"] == "Sam"
    listed = [p["name"] for p in c.get("/roster").json()["players"] if p["name"].lower() == "sam"]
    assert listed == ["Sam"]


def test_stats_player_keeps_the_roster_display_form(tmp_path):
    store = StatsStore(str(tmp_path))
    _finished_leg(store, "run-z", "sam")
    store.close()
    c = _app(tmp_path)
    c.post("/roster", json={"player": "sam"})
    body = c.get("/stats/player?player=sam&mode=x01:501_do").json()
    assert body["player"] == "sam"
    assert body["display"] == "sam"
