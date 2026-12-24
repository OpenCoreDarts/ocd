"""Board-side caller settings (<out_dir>/caller.json)."""
import json

import pytest

from trainer.caller.settings import CallerSettings

_DEFAULTS = {
    "mode": "off",
    "volume": 0.8,
    "each_dart": False,
    "online": False,
    "pi_user": "",
    "voice": "ljspeech",
}


def test_default_is_off_and_has_no_sinks(tmp_path):
    s = CallerSettings(str(tmp_path))
    assert s.sinks(False) == []
    got = s.get()
    assert got["mode"] == "off"
    assert got["volume"] == 0.8
    assert got["each_dart"] is False
    assert got["online"] is False
    assert got["pi_user"] == ""


def test_both_persists_across_a_new_instance(tmp_path):
    s = CallerSettings(str(tmp_path))
    stored = s.update({"mode": "both"})
    assert stored["mode"] == "both"
    assert stored["volume"] == 0.8
    again = CallerSettings(str(tmp_path))
    assert again.get()["mode"] == "both"
    assert again.sinks(False) == ["tablet", "pi"]


def test_tablet_and_pi_name_their_own_sink(tmp_path):
    s = CallerSettings(str(tmp_path))
    s.update({"mode": "tablet"})
    assert s.sinks(False) == ["tablet"]
    s.update({"mode": "pi"})
    assert s.sinks(False) == ["pi"]


def test_an_online_match_is_silent_unless_the_flag_is_on_and_never_when_off(tmp_path):
    s = CallerSettings(str(tmp_path))
    s.update({"mode": "both", "online": False})
    assert s.sinks(True) == []
    s.update({"mode": "tablet", "online": True})
    assert s.sinks(True) == ["pi"]
    s.update({"mode": "off", "online": True})
    assert s.sinks(True) == []


def test_a_bad_mode_raises_and_does_not_change_the_stored_mode(tmp_path):
    s = CallerSettings(str(tmp_path))
    s.update({"mode": "tablet"})
    with pytest.raises(ValueError):
        s.update({"mode": "loud"})
    assert s.get()["mode"] == "tablet"
    assert CallerSettings(str(tmp_path)).get()["mode"] == "tablet"


def test_an_unknown_key_raises_and_does_not_change_the_stored_settings(tmp_path):
    s = CallerSettings(str(tmp_path))
    s.update({"mode": "tablet"})
    before = s.get()
    with pytest.raises(ValueError):
        s.update({"nope": 1})
    assert s.get() == before
    assert CallerSettings(str(tmp_path)).get()["mode"] == "tablet"


def test_a_non_bool_flag_raises_and_does_not_change_the_stored_settings(tmp_path):
    s = CallerSettings(str(tmp_path))
    s.update({"mode": "tablet"})
    before = s.get()
    with pytest.raises(ValueError):
        s.update({"each_dart": "yes"})
    with pytest.raises(ValueError):
        s.update({"online": 1})
    assert s.get() == before
    assert CallerSettings(str(tmp_path)).get()["mode"] == "tablet"


def test_a_non_str_pi_user_raises_and_does_not_change_the_stored_settings(tmp_path):
    s = CallerSettings(str(tmp_path))
    s.update({"mode": "tablet"})
    before = s.get()
    with pytest.raises(ValueError):
        s.update({"pi_user": 7})
    assert s.get() == before
    assert CallerSettings(str(tmp_path)).get()["mode"] == "tablet"


def test_a_corrupt_caller_json_reads_as_defaults(tmp_path):
    path = tmp_path / "caller.json"
    path.write_text("{not json", encoding="utf-8")
    assert CallerSettings(str(tmp_path)).get() == _DEFAULTS
    path.write_text(json.dumps(["nope"]), encoding="utf-8")
    assert CallerSettings(str(tmp_path)).get() == _DEFAULTS
    path.write_text(json.dumps({"mode": "loud", "volume": 1.5, "each_dart": "yes"}),
                    encoding="utf-8")
    got = CallerSettings(str(tmp_path)).get()
    assert got["mode"] == "off"
    assert got["volume"] == 0.8
    assert got["each_dart"] is False


def test_volume_must_be_a_number_from_zero_to_one(tmp_path):
    s = CallerSettings(str(tmp_path))
    with pytest.raises(ValueError):
        s.update({"volume": 1.5})
    with pytest.raises(ValueError):
        s.update({"volume": True})
    assert s.get()["volume"] == 0.8
    assert s.update({"volume": 0})["volume"] == 0
    assert s.update({"volume": 1})["volume"] == 1
    assert CallerSettings(str(tmp_path)).get()["volume"] == 1
