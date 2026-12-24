"""Optional zone-layout env keys (fallback when the shim has no zones echo). Unset -> None."""
import pytest

from ocd_wled.config import from_env


def test_defaults_none():
    cfg = from_env({})
    assert (cfg.segments, cfg.player_segment, cfg.status_segment) == (None, None, None)


def test_parsed_when_set():
    cfg = from_env({"SEGMENTS": "2", "PLAYER_SEGMENT": "0", "STATUS_SEGMENT": "1"})
    assert (cfg.segments, cfg.player_segment, cfg.status_segment) == (2, 0, 1)


def test_garbage_exits():
    with pytest.raises(SystemExit):
        from_env({"SEGMENTS": "two"})


def test_led_timings_come_from_the_shared_dt_env():
    """The trainer reads the same DT_LED_* variables to guard its own windows; the bridge
    used to read them at import time, outside this loader."""
    cfg = from_env({"DT_LED_FLASH_S": "0.8", "DT_LED_CELEBRATE_S": ""})
    assert cfg.flash_s == 0.8 and cfg.celebrate_s == 2.5


def test_a_bad_led_timing_is_a_clear_error():
    import pytest
    with pytest.raises(SystemExit, match="DT_LED_FLASH_S"):
        from_env({"DT_LED_FLASH_S": "fast"})


def test_urls_must_be_http():
    cfg = from_env({"TRAINER_URL": "https://pi.local:8788/", "WLED_URL": "http://192.0.2.10"})
    assert (cfg.trainer_url, cfg.wled_url) == ("https://pi.local:8788", "http://192.0.2.10")
    for key in ("TRAINER_URL", "WLED_URL"):
        for bad in ("file:///etc/passwd", "localhost:8788", "ftp://x", "http://"):
            with pytest.raises(SystemExit, match=key):
                from_env({key: bad})
