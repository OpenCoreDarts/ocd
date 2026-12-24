"""Preset storage and the zones config (ocd_wled.shim.presets): save/load/delete, corrupt-file safety, the status_segment rename."""
import json
import os

import pytest
from fastapi.testclient import TestClient

from ocd_wled.shim import api as m
from ocd_wled.shim import presets as presets_mod


RIG_CONFIG_OLD = {"segments": 2, "player_segment": 0,
                  "idle_segment": {"index": 1, "color": [0, 0, 255], "effect": 0}}


def test_manual_change_clears_preset_indicator(tmp_path, repo_presets, make_shim):
    s = make_shim(presets=repo_presets)
    s.set_state({"ps": 20})
    assert s.ps == 20
    s.set_state({"bri": 10})
    assert s.ps == -1


def test_player_color_preset_builds_zones(tmp_path, repo_presets, make_shim):
    s = make_shim(presets=repo_presets)
    s.set_state({"ps": 1})
    assert len(s.segments) == 2
    player, status = s.segments
    assert player.col == [[255, 82, 0, 0]] and player.fx == 0
    assert status.col == [[0, 0, 255, 0]]
    assert (player.start, player.stop, status.start, status.stop) == (0, 79, 79, 158)


def test_seg_preset_and_unknown_preset(tmp_path, repo_presets, make_shim):
    s = make_shim(presets=repo_presets)
    s.set_state({"ps": 10})
    assert s.bri == 200 and [x.fx for x in s.segments] == [23, 9]
    s.set_state({"ps": 99, "bri": 7})          # unknown preset: the rest still applies
    assert s.ps == -1 and s.bri == 7
    s.set_state({"ps": "junk", "bri": 8})
    assert s.bri == 8


def test_psave_pdel_roundtrip_persists(tmp_path, make_shim):
    s = make_shim(presets={})
    s.set_state({"seg": [{"fx": 9}, {"fx": 0}]})
    s.set_state({"psave": 5, "n": "five"})
    on_disk = json.loads((tmp_path / "presets.json").read_text())
    assert on_disk["5"]["n"] == "five" and [x["fx"] for x in on_disk["5"]["seg"]] == [9, 0]
    s2 = make_shim()                         # reload from disk
    assert "5" in s2.presets
    s2.set_state({"pdel": 5})
    assert "5" not in json.loads((tmp_path / "presets.json").read_text())


def test_psave_applies_cosent_state_first(tmp_path, make_shim):
    s = make_shim(presets={})
    s.set_state({"psave": 3, "on": True, "bri": 90})
    assert s.on is True and s.bri == 90
    assert s.presets["3"]["bri"] == 90 and s.presets["3"]["n"] == "Preset 3"


def test_corrupt_presets_file_is_moved_aside_not_overwritten(tmp_path, make_shim):
    bad = '{"1": {"n": "Player 1", "player_color": [255, 82, 0]},'   # truncated write
    s = make_shim(presets=bad)
    assert s.presets == {}
    asides = [p for p in os.listdir(tmp_path) if p.startswith("presets.json.corrupt-")]
    assert len(asides) == 1
    assert (tmp_path / asides[0]).read_text() == bad      # the original bytes survive
    s.set_state({"psave": 2})                             # a later save must not touch them
    assert (tmp_path / asides[0]).read_text() == bad
    assert list(json.loads((tmp_path / "presets.json").read_text())) == ["2"]


def test_non_object_presets_file_is_treated_as_corrupt(tmp_path, make_shim):
    s = make_shim(presets="[1, 2]")
    assert s.presets == {} and s.config == {}
    assert any(p.startswith("presets.json.corrupt-") for p in os.listdir(tmp_path))


def test_unmovable_corrupt_file_disables_saves(tmp_path, monkeypatch, make_shim):
    path = tmp_path / "presets.json"
    path.write_text("not json")

    def refuse(src, dst):
        raise OSError("read-only")
    monkeypatch.setattr(presets_mod.os, "replace", refuse)
    s = make_shim()
    s.set_state({"psave": 1})
    assert path.read_text() == "not json"


def test_missing_presets_file_is_empty(tmp_path, make_shim):
    s = make_shim()
    assert s.presets == {} and not any(p.startswith("presets.json.corrupt") for p in os.listdir(tmp_path))


@pytest.mark.parametrize("config", [
    RIG_CONFIG_OLD,                                                         # every rig today
    {**{k: v for k, v in RIG_CONFIG_OLD.items() if k != "idle_segment"},
     "status_segment": RIG_CONFIG_OLD["idle_segment"]},                     # new name
])
def test_status_zone_read_under_either_name(tmp_path, monkeypatch, config, make_shim):
    from ocd_wled.zones import Layout, layout_from_cfg
    s = make_shim(presets={"config": config, "1": {"player_color": [255, 82, 0]}})
    s.set_state({"ps": 1})
    assert s.segments[1].col == [[0, 0, 255, 0]] and s.segments[0].col == [[255, 82, 0, 0]]
    monkeypatch.setattr(m, "shim", s)
    cfg = TestClient(m.app).get("/json/cfg").json()
    assert cfg["zones"]["status_segment"] == cfg["zones"]["idle_segment"] == RIG_CONFIG_OLD["idle_segment"]
    assert layout_from_cfg(cfg) == Layout(segments=2, player=0, status=1)


def test_status_segment_wins_over_idle_segment(tmp_path, monkeypatch, make_shim):
    config = {**RIG_CONFIG_OLD, "status_segment": {"index": 1, "color": [0, 255, 0]}}
    s = make_shim(presets={"config": config, "1": {"player_color": [255, 82, 0]}})
    s.set_state({"ps": 1})
    assert s.segments[1].col == [[0, 255, 0, 0]]
    monkeypatch.setattr(m, "shim", s)
    zones = TestClient(m.app).get("/json/cfg").json()["zones"]
    assert zones["idle_segment"] == zones["status_segment"] == {"index": 1, "color": [0, 255, 0]}


def test_old_rig_presets_file_is_never_rewritten_by_the_rename(tmp_path, make_shim):
    raw = json.dumps({"config": RIG_CONFIG_OLD, "1": {"n": "P1", "player_color": [1, 2, 3]}})
    s = make_shim(presets=raw)
    s.set_state({"ps": 1})
    assert (tmp_path / "presets.json").read_text() == raw



def test_save_reports_failure(tmp_path, monkeypatch):
    from ocd_wled.shim import presets as presets_mod
    store = presets_mod.PresetStore(str(tmp_path / "p.json"))
    store.data["1"] = {"n": "one"}
    assert store.save() is True

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(presets_mod.os, "replace", boom)
    assert store.save() is False
    assert store.merge({"2": {"n": "two"}}) == ([], False)


def test_merge_rejects_malformed_presets(tmp_path):
    store = presets_mod.PresetStore(str(tmp_path / "p.json"))
    ignored, ok = store.merge({
        "1": {"player_color": 5},
        "2": {"seg": {}},
        "3": {"n": "ok", "player_color": [1, 2, 3]},
    })
    assert ok is True
    assert "1" in ignored and "2" in ignored
    assert store.data["3"]["n"] == "ok"
    assert "1" not in store.data and "2" not in store.data


def test_merge_caps_preset_count_and_name_length(tmp_path):
    store = presets_mod.PresetStore(str(tmp_path / "p.json"))
    payload = {str(i): {"n": "p"} for i in range(1, presets_mod.MAX_PRESETS + 5)}
    ignored, ok = store.merge(payload)
    assert ok is True
    numeric = [k for k in store.data if str(k).isdigit()]
    assert len(numeric) == presets_mod.MAX_PRESETS
    ignored2, _ = store.merge({"9": {"n": "x" * (presets_mod.MAX_NAME + 1)}})
    assert "9" in ignored2


def test_a_stored_bad_preset_does_not_break_load_or_json(tmp_path, monkeypatch, make_shim):
    s = make_shim(presets={"1": {"player_color": 5}, "2": {"seg": {}}})
    assert s.load_preset(1) is False
    assert s.load_preset(2) is False
    monkeypatch.setattr(m, "shim", s)
    c = TestClient(m.app)
    assert c.get("/json").status_code == 200
    r = c.post("/json/state", json={"ps": 1})
    assert r.status_code == 200
    with c.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_text(json.dumps({"ps": 1}))
        body = ws.receive_json()
        assert "seg" in body
