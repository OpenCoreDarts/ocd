"""Layout discovery: shim /json/cfg zones echo -> env keys -> None.
fetch_layout never raises — a dead/foreign WLED must not kill the bridge."""
import urllib.error

import pytest

from ocd_wled.config import Config
from ocd_wled.zones import (
    LAYOUT_RETRY_S, LAYOUT_TRIES, PLAYER_BRIGHTNESS_PCT, PLAYER_SEG_BRI, Layout, fetch_layout,
    hex_to_rgb, layout_from_cfg,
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


def test_a_strip_program_that_is_just_starting_is_asked_again():
    """An update starts both programs in the same second. Without a second look the strip kept the
    whole-strip layout until the board started again."""
    refused = [urllib.error.URLError(ConnectionRefusedError(111, "refused"))] * 2
    answers = [*refused, SHIM_CFG]
    slept = []

    def get(url):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a
    assert fetch_layout(Config(), get_fn=get, sleep=slept.append) == Layout(2, 0, 1)
    assert slept == [LAYOUT_RETRY_S] * 2 and not answers


def test_a_strip_that_never_answers_holds_the_lights_up_for_seconds_only():
    slept, asked = [], []

    def get(url):
        asked.append(url)
        raise urllib.error.URLError(ConnectionRefusedError(111, "refused"))
    assert fetch_layout(Config(), get_fn=get, sleep=slept.append) is None
    assert len(asked) == LAYOUT_TRIES and sum(slept) <= 5


@pytest.mark.parametrize("problem", [urllib.error.URLError(OSError(113, "no route")), TimeoutError(), ValueError()])
def test_any_other_problem_is_not_asked_again(problem):
    """A wrong address or a strip that is switched off does not start answering by itself."""
    asked = []

    def get(url):
        asked.append(url)
        raise problem
    assert fetch_layout(Config(), get_fn=get, sleep=lambda s: pytest.fail("waited")) is None
    assert len(asked) == 1


def test_layout_reads_status_segment_and_still_accepts_an_older_shim():
    from ocd_wled.zones import Layout, layout_from_cfg
    new = {"zones": {"segments": 2, "player_segment": 0, "status_segment": {"index": 1}}}
    old = {"zones": {"segments": 2, "player_segment": 0, "idle_segment": {"index": 1}}}
    assert layout_from_cfg(new) == layout_from_cfg(old) == Layout(2, 0, 1)
