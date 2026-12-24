"""The shim's HTTP/WebSocket API (ocd_wled.shim.api) with a fake pixel buffer."""
import json

from fastapi.testclient import TestClient

from ocd_wled.shim import api as m


def test_cfg_ota_uses_the_wled_aota_key(client):
    c, _ = client
    ota = c.get("/json/cfg").json()["ota"]
    assert "aota" in ota and "aession" not in ota


def test_cfg_zones_payload_shape(client, repo_presets):
    """Pins what ocd_wled.zones.layout_from_cfg reads from /json/cfg."""
    c, _ = client
    zones = c.get("/json/cfg").json()["zones"]
    status = {"index": 1, "color": [0, 0, 255], "effect": 0}
    # status zone under its new name AND the old one every released bridge reads
    assert zones == {"segments": 2, "player_segment": 0, "status_segment": status, "idle_segment": status}
    assert repo_presets["config"]["status_segment"] == status and "idle_segment" not in repo_presets["config"]


def test_cfg_zones_feed_the_bridge_layout(client):
    from ocd_wled.zones import Layout, layout_from_cfg
    c, _ = client
    assert layout_from_cfg(c.get("/json/cfg").json()) == Layout(segments=2, player=0, status=1)


def test_cfg_without_zone_config_has_empty_zones(tmp_path, monkeypatch, make_shim):
    monkeypatch.setattr(m, "shim", make_shim())
    body = TestClient(m.app).get("/json/cfg").json()
    assert body["zones"] == {} and body["hw"]["led"]["total"] == 158


def test_info_and_si_share_one_descriptor(client):
    c, s = client
    info = c.get("/json/info").json()
    si = c.get("/json/si").json()
    full = c.get("/json").json()
    for d in (info, si["info"], full["info"]):
        d.pop("uptime"), d.pop("time")
    assert info == si["info"] == full["info"]
    assert info["leds"]["count"] == info["leds"]["lc"] == 158
    assert info["leds"]["maxseg"] == m.MAX_SEGMENTS > 1
    assert info["palcount"] == len(c.get("/json/pal").json()) == 13
    assert info["fxcount"] == len(c.get("/json/eff").json()) == 102
    assert si["state"] == c.get("/json/state").json()
    assert info["live"] is False and info["liveseg"] == -1 and info["lip"] == ""


def test_post_state_and_json_variants(client):
    c, s = client
    assert c.post("/json/state", json={"bri": 33}).json() == {"success": True}
    assert s.bri == 33
    r = c.post("/json", json={"state": {"on": True}}).json()
    assert r["success"] is True and r["state"]["on"] is True
    r = c.put("/json", json={"bri": 44}).json()
    assert r["state"]["bri"] == 44


def test_presets_route_bulk_cannot_touch_config(client, repo_presets, tmp_path):
    c, s = client
    r = c.post("/presets.json", json={"config": {"segments": 7}, "30": {"n": "thirty"}, "x": {"n": "y"}})
    assert r.status_code == 200 and r.json() == {"success": True, "ignored": ["config", "x"]}
    assert s.presets["config"] == repo_presets["config"]
    assert s.presets["30"] == {"n": "thirty"} and "x" not in s.presets
    on_disk = json.loads(open(s.presets_file).read())
    assert on_disk["config"] == repo_presets["config"] and "30" in on_disk


def test_presets_route_psave_pdel(client):
    c, s = client
    c.post("/presets.json", json={"psave": 40, "n": "forty"})
    assert c.get("/presets.json").json()["40"]["n"] == "forty"
    c.post("/presets.json", json={"pdel": 40})
    assert "40" not in c.get("/presets.json").json()


def test_win_targets_main_segment_and_keeps_zones(client):
    c, s = client
    s.set_state({"ps": 1})                                   # two zones
    status_before = (s.segments[1].fx, s.segments[1].col, s.segments[1].start)
    r = c.get("/win", params={"FX": 9, "SX": 200, "R": 10, "G": 20, "B": 30})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/xml")
    assert len(s.segments) == 2
    assert (s.segments[1].fx, s.segments[1].col, s.segments[1].start) == status_before
    assert (s.segments[0].fx, s.segments[0].sx, s.segments[0].col[0][:3]) == (9, 200, [10, 20, 30])
    assert "<fx>9</fx><sx>200</sx>" in r.text and "<cl>10</cl><cl>20</cl><cl>30</cl>" in r.text


def test_win_toggle_and_brightness(client):
    c, s = client
    c.get("/win", params={"T": 1, "A": 999})
    assert s.on is True and s.bri == 255
    c.get("/win", params={"T": 2})
    assert s.on is False
    assert "<ac>255</ac>" in c.get("/win").text


def test_win_secondary_colour(client):
    c, s = client
    c.get("/win", params={"R2": 1, "G2": 2, "B2": 3})
    assert s.segments[0].col[1][:3] == [1, 2, 3]


def test_live_post_then_get(client):
    c, s = client
    assert c.post("/json/live", json={"leds": ["ff0000", [0, 255, 0], 5, "00ff"]}).json() == {"success": True}
    assert s.live is True and s.live_source == "HTTP"
    assert s.pixels.buf[:4] == [(255, 0, 0), (0, 255, 0), (0, 0, 0), (0, 0, 0)]
    body = c.get("/json/live").json()
    assert body["n"] == 158 and body["live"] is True and body["leds"][:2] == ["ff0000", "00ff00"]
    assert len(body["leds"]) == 158


def test_nodes_and_misc_routes(client):
    c, _ = client
    node = c.get("/json/nodes").json()["nodes"][0]
    assert (node["name"], node["lc"], node["palcount"], node["vid"]) == ("ocd-wled", 158, 13, 2312190)
    assert c.get("/json/palettes").json() == c.get("/json/pal").json()
    fx = c.get("/json/fxdata").json()
    assert len(fx) == 102 and fx[0] == "!;"
    assert set(c.get("/json/net").json()) == {"ip", "gw", "sub", "dns1", "hostname", "mac"}


def test_websocket_sends_state_and_applies(client):
    c, s = client
    with c.websocket_connect("/ws") as ws:
        assert "seg" in ws.receive_json()
        ws.send_text(json.dumps({"bri": 12}))
        assert ws.receive_json()["bri"] == 12
        ws.send_text("{bad")
        assert ws.receive_json() == {"error": "Invalid JSON"}


def test_lifespan_constructs_and_cleans_up(monkeypatch, tmp_path):
    made = []

    class Stub:
        led_count = 5

        def __init__(self):
            made.append(self)
            self.cleaned = False

        def cleanup(self):
            self.cleaned = True
    monkeypatch.setattr(m, "WLEDShimPi5", Stub)
    monkeypatch.setattr(m, "shim", None)
    with TestClient(m.app):
        assert m.shim is made[0]
    assert made[0].cleaned is True


def test_routes_say_clearly_when_the_shim_never_started(monkeypatch):
    import pytest
    monkeypatch.setattr(m, "shim", None)
    with pytest.raises(RuntimeError, match="not started"):
        TestClient(m.app).get("/json/state")


def test_fastapi_without_lifespan_kwarg_still_gets_the_lifespan(monkeypatch):
    """FastAPI < 0.93 (bookworm apt 0.92) has no lifespan kwarg and would swallow it."""
    real = m.FastAPI

    class OldFastAPI(real):
        def __init__(self, title: str = "ocd-wled"):  # signature without `lifespan`
            super().__init__(title=title)
    monkeypatch.setattr(m, "FastAPI", OldFastAPI)
    app = m._create_app()
    assert isinstance(app, OldFastAPI) and app.router.lifespan_context is m.lifespan


def test_fxdata_is_one_entry_per_effect():
    fx = TestClient(m.app).get("/json/fxdata").json()
    assert len(fx) == len(m.WLED_EFFECT_LIST)
    assert (fx[0], fx[1], fx[9], fx[45], fx[76], fx[3]) == (
        "!;", "!;!;", "!;!;!", "!;Cooling;Sparking;1", "!;!;Trail;1", m.FXDATA_DEFAULT)



def test_ws_non_object_json_gets_an_error_and_keeps_the_socket(client):
    c, s = client
    with c.websocket_connect("/ws") as ws:
        ws.receive_json()
        for payload in ("[1, 2]", "5", '"on"'):
            ws.send_text(payload)
            assert ws.receive_json() == {"error": "Expected a JSON object"}
        ws.send_text(json.dumps({"bri": 21}))
        assert ws.receive_json()["bri"] == 21


def test_live_post_bad_entries_are_skipped_not_500(client):
    c, s = client
    s.pixels.buf[0] = (7, 7, 7)
    r = c.post("/json/live", json={"leds": ["zzzzzz", [300, -2, 9], ["a", 2, 3], "00ff00"]})
    assert r.status_code == 200 and r.json() == {"success": True}
    assert s.pixels.buf[:4] == [(7, 7, 7), (255, 0, 9), (0, 0, 0), (0, 255, 0)]


def test_win_secondary_only_keeps_the_other_channels_and_third_colour(client):
    c, s = client
    s.set_state({"seg": [{"col": [[1, 2, 3, 0], [40, 50, 60, 0], [7, 8, 9, 0]]}]})
    r = c.get("/win", params={"R2": 255})
    assert s.segments[0].col == [[1, 2, 3, 0], [255, 50, 60, 0], [7, 8, 9, 0]]
    assert "<cs>255</cs><cs>50</cs><cs>60</cs>" in r.text


def test_routes_report_presets_that_were_not_written(client, monkeypatch):
    c, s = client
    monkeypatch.setattr(s._store, "save", lambda: False)
    assert c.post("/json/state", json={"psave": 41}).json() == {"success": False}
    assert c.post("/json", json={"psave": 41}).json()["success"] is False
    assert c.post("/presets.json", json={"psave": 41}).json() == {"success": False}
    assert c.post("/presets.json", json={"42": {"n": "x"}}).json() == {"success": False, "ignored": []}


def test_routes_refuse_psave_pdel_config(client, repo_presets):
    c, s = client
    for path in ("/json/state", "/json", "/presets.json"):
        assert c.post(path, json={"psave": "config"}).json()["success"] is False
        assert c.post(path, json={"pdel": "config"}).json()["success"] is False
    with c.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_text(json.dumps({"pdel": "config"}))
        ws.receive_json()
    assert s.presets["config"] == repo_presets["config"]



def test_win_toggle_parsing():
    assert [m._win_on(t, True) for t in (None, 0, 1, 2, 7)] == [None, False, True, False, None]
    assert m._win_on(2, False) is True


def test_main_says_it_stopped_on_ctrl_c(monkeypatch, capsys):
    import sys
    import types

    def run(app, host, port):
        assert (host, port) == ("127.0.0.1", 80)
        raise KeyboardInterrupt
    monkeypatch.setitem(sys.modules, "uvicorn", types.SimpleNamespace(run=run))
    m.main()
    assert "stopped (Ctrl-C)" in capsys.readouterr().out
