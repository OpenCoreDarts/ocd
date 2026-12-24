"""WLEDShimPi5 state handling (ocd_wled.shim.shim)."""


def test_set_state_on_bri_seg(tmp_path, make_shim):
    s = make_shim()
    s.set_state({"on": True, "bri": 51, "seg": {"fx": 9, "sx": 200, "col": [[1, 2, 3]]}})
    assert s.on is True and s.bri == 51 and s.pixels.brightness == 51 / 255.0
    seg = s.segments[0]
    assert (seg.fx, seg.sx, seg.col, seg.start, seg.stop) == (9, 200, [[1, 2, 3]], 0, 158)
    s.set_state({"on": "off"})
    assert s.on is False


def test_get_state_shape(tmp_path, make_shim):
    st = make_shim().get_state(verbose=True)
    assert {"on", "bri", "transition", "ps", "pl", "nl", "udpn", "lor", "mainseg", "seg", "ccnf"} <= set(st)
    assert st["seg"][0]["len"] == 158 and st["seg"][0]["sel"] is True


def test_segment_count_is_capped_no_zero_length_segments(make_shim):
    from ocd_wled.shim.segments import MAX_SEGMENTS
    s = make_shim(led_count=3)
    s.set_state({"seg": [{"fx": 3}] * 4})
    assert [(x.start, x.stop) for x in s.segments] == [(0, 1), (1, 2), (2, 3)]
    big = make_shim(led_count=158)
    big.set_state({"seg": [{}] * 200})
    assert len(big.segments) == MAX_SEGMENTS and all(x.length > 0 for x in big.segments)


# ── client input reaching the effect loop ───────────────────────────────────

def test_segment_col_is_validated_per_entry(make_shim):
    s = make_shim()
    s.set_state({"seg": [{"col": ["FF0000", [999, -1, 5], "nonsense"]}]})
    assert s.segments[0].col == [[255, 0, 0], [255, 0, 5], [0, 0, 0, 0]]
    assert s.segments[0].rgb(0) == (255, 0, 0)
    s.set_state({"seg": [{"col": "FF0000"}]})                # not a list: ignored
    assert s.segments[0].col[0] == [255, 0, 0]


def test_hex_colour_no_longer_freezes_the_effect_loop(make_shim, monkeypatch, capsys):
    """col ["FF0000"] used to store the string; rgb() gave ('F','F','0') and every frame
    of a scaling effect raised, printing 'Effect loop error' with the strip frozen."""
    from ocd_wled.shim import shim as shim_mod
    s = make_shim()
    s.set_state({"on": True, "seg": [{"fx": 2, "col": ["FF0000"]}]})   # breathe scales r*x
    sleeps = []

    def sleep(d):
        sleeps.append(d)
        if len(sleeps) >= 5:
            s.running = False
    monkeypatch.setattr(shim_mod.time, "sleep", sleep)
    s._effect_loop()
    assert "Effect loop error" not in capsys.readouterr().out and s.pixels.show_count >= 5


def test_load_preset_clamps_bri_and_normalises_on(make_shim):
    s = make_shim(presets={"7": {"on": "off", "bri": 999}, "8": {"bri": "x", "on": 1}})
    s.set_state({"ps": 7})
    assert s.on is False and s.bri == 255 and s.pixels.brightness == 1.0
    s.set_state({"ps": 8})
    assert s.bri == 255 and s.on is True


def test_psave_pdel_cannot_touch_reserved_config(make_shim, repo_presets):
    s = make_shim(presets=repo_presets)
    assert s.set_state({"psave": "config"}) is False
    assert s.set_state({"pdel": "config"}) is False
    assert s.set_state({"psave": "x1", "bri": 9}) is False and s.bri == 9   # rest still applies
    assert s.presets["config"] == repo_presets["config"]
    s2 = make_shim()
    assert s2.presets["config"] == repo_presets["config"]                   # on disk too


def test_set_state_reports_unsaved_preset(make_shim, monkeypatch):
    s = make_shim(presets={})
    monkeypatch.setattr(s._store, "save", lambda: False)
    assert s.set_state({"psave": 4}) is False
    assert s.set_state({"bri": 3}) is True


def test_frame_and_state_changes_take_one_lock(make_shim):
    """A zone change cannot interleave with a rendered frame."""
    import threading
    s = make_shim()
    seen = []
    real = s._apply_segments
    s._apply_segments = lambda segs: (seen.append(s._lock._is_owned()), real(segs))
    s.set_state({"seg": [{}, {}]})
    t = threading.Thread(target=s.set_state, args=({"seg": [{}]},))
    with s._lock:
        t.start()
        t.join(0.2)
        assert t.is_alive() and len(s.segments) == 2          # blocked while we hold it
    t.join(2)
    assert not t.is_alive() and len(s.segments) == 1 and seen == [True, True]


def test_cleanup_wins_over_a_pending_frame(make_shim):
    s = make_shim()
    s.set_state({"on": True, "seg": [{"fx": 0, "col": [[9, 9, 9]]}]})
    s.cleanup()
    s._effect_loop()                    # returns at once: running is False, no repaint
    assert s.pixels.buf == [(0, 0, 0)] * 158


def test_non_object_segment_entries_keep_their_slot(make_shim):
    """{"seg": [5, {...}]} used to raise TypeError out of set_state (a 500 / a dropped
    socket); a non-object entry now keeps the layout slot and changes nothing."""
    s = make_shim()
    s.set_state({"seg": [{"fx": 9}, {"fx": 3}]})
    assert s.set_state({"seg": [5, {"fx": 28}]}) is True
    assert [(x.fx, x.start, x.stop) for x in s.segments] == [(9, 0, 79), (28, 79, 158)]
