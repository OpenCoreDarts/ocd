"""Segment auto-division and the client-number clamp (ocd_wled.shim.segments)."""




def test_root_level_legacy_segment_keys(tmp_path, make_shim):
    s = make_shim()
    s.set_state({"fx": 28, "ix": 7})
    assert (s.segments[0].fx, s.segments[0].ix) == (28, 7)


def test_segments_auto_divide_and_clamp_bri(tmp_path, make_shim):
    s = make_shim(led_count=158)
    s.set_state({"seg": [{"fx": 1, "bri": 999}, {"fx": 2, "bri": "x"}, {"fx": 3, "on": False}]})
    assert [(x.start, x.stop) for x in s.segments] == [(0, 52), (52, 104), (104, 158)]
    assert [x.bri for x in s.segments] == [255, 255, 255]
    assert s.segments[2].on is False
    s.set_state({"seg": [{"bri": -5}]})
    assert len(s.segments) == 1 and s.segments[0].bri == 0 and s.segments[0].stop == 158


def test_numbers_from_clients_clamp_one_way_everywhere():
    """Malformed LAN input used to clamp on some fields and 500 on others."""
    from ocd_wled.shim.segments import clamp_int
    assert clamp_int("300", 0, 255, 7) == 255
    assert clamp_int(-4, 0, 255, 7) == 0
    assert clamp_int("fast", 0, 255, 7) == 7
    assert clamp_int(None, 0, 255, 7) == 7


# ── parse_color: one rule for client colours ────────────────────────────────

def test_parse_color_lists_and_hex():
    from ocd_wled.shim.segments import parse_color
    cur = [1, 2, 3, 0]
    assert parse_color([300, -4, "7", 0], cur) == [255, 0, 7, 0]
    assert parse_color((10, 20, 30), cur) == [10, 20, 30]           # length kept
    assert parse_color("FF8000", cur) == [255, 128, 0]
    assert parse_color("#ff800010", cur) == [255, 128, 0, 16]
    for bad in ("zz0000", "FFF", [1, 2], [1, "x", 3], [True, 0, 0], None, 5, {"r": 1}):
        assert parse_color(bad, cur) is cur
