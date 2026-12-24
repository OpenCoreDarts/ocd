"""Layout discovery: shim /json/cfg zones echo -> env keys -> None.
fetch_layout never raises — a dead/foreign WLED must not kill the bridge."""
from ocd_wled.config import Config
from ocd_wled.zones import (
    PLAYER_BRIGHTNESS_PCT, PLAYER_SEG_BRI, Layout, fetch_layout, hex_to_rgb,
    layout_from_cfg,
)

SHIM_CFG = {"zones": {"segments": 2, "player_segment": 0,
                      "idle_segment": {"index": 1, "color": [0, 0, 255], "effect": 0}}}


def test_player_zone_is_hard_20_percent():
    """Player arc is a 20% segment bri cap (was 33% RGB scale)."""
    assert PLAYER_BRIGHTNESS_PCT == 20
    assert PLAYER_SEG_BRI == 51


def test_hex_to_rgb():
    assert hex_to_rgb("#ff5200") == [255, 82, 0]
    assert hex_to_rgb("#FF5200") == [255, 82, 0]
    assert hex_to_rgb("ff5200") is None
    assert hex_to_rgb("#ff520") is None
    assert hex_to_rgb(None) is None


def test_layout_from_shim_cfg():
    assert layout_from_cfg(SHIM_CFG) == Layout(segments=2, player=0, status=1)


def test_layout_rejects_nonsense():
    assert layout_from_cfg({}) is None                                    # real WLED
    assert layout_from_cfg({"zones": {"segments": 1, "player_segment": 0,
                                      "idle_segment": {"index": 0}}}) is None   # <2 segs
    assert layout_from_cfg({"zones": {"segments": 2, "player_segment": 1,
                                      "idle_segment": {"index": 1}}}) is None   # same index


def test_fetch_prefers_shim_over_env():
    cfg = Config(segments=4, player_segment=2, status_segment=3)
    assert fetch_layout(cfg, get_fn=lambda url: SHIM_CFG) == Layout(2, 0, 1)


def test_fetch_falls_back_to_env_then_none():
    def boom(url):
        raise OSError("connection refused")
    cfg = Config(segments=2, player_segment=0, status_segment=1)
    assert fetch_layout(cfg, get_fn=boom) == Layout(2, 0, 1)
    assert fetch_layout(Config(), get_fn=boom) is None


def test_layout_reads_status_segment_and_still_accepts_an_older_shim():
    from ocd_wled.zones import Layout, layout_from_cfg
    new = {"zones": {"segments": 2, "player_segment": 0, "status_segment": {"index": 1}}}
    old = {"zones": {"segments": 2, "player_segment": 0, "idle_segment": {"index": 1}}}
    assert layout_from_cfg(new) == layout_from_cfg(old) == Layout(2, 0, 1)
