"""A second voice (Thorsten EN, online and offline, as a second open pack).
A voice is a folder under the voices root; the caller speaks with the chosen one, the tablet and
the Pi speaker load the clips of the voice the call names."""
import random

import pytest

from trainer.caller import voices
from trainer.caller.phrases import name_stem
from trainer.caller.player import clip_path
from trainer.caller.settings import CallerSettings


@pytest.fixture(autouse=True)
def _stand_in_players_in_the_pack(monkeypatch):
    """The v1 pack's only name clips are real players' names; these tests use stand-ins, so the
    manifest gains them here (the shipped pack_ljspeech.txt is unchanged)."""
    from trainer.caller import phrases
    monkeypatch.setattr(phrases, "STEMS", phrases.STEMS | {"ann", "cat", "owen", "nia"})


@pytest.fixture
def root(tmp_path, monkeypatch):
    """Both voices installed under one root, each with its own t20 and players.json."""
    monkeypatch.delenv("DT_VOICE_DIR", raising=False)
    monkeypatch.setenv("DT_VOICES_DIR", str(tmp_path / "voices"))
    for key in ("ljspeech", "thorsten"):
        d = tmp_path / "voices" / key
        d.mkdir(parents=True)
        (d / "0.wav").write_bytes(b"0")
        (d / "t20.wav").write_bytes(key.encode())
    (tmp_path / "voices" / "thorsten" / "players.json").write_text('{"ann": "bull.wav"}')
    return tmp_path / "voices"


def test_only_installed_voices_are_listed_and_a_missing_choice_falls_back(root):
    assert voices.installed() == ["ljspeech", "thorsten"]
    assert voices.effective("thorsten") == "thorsten"
    (root / "thorsten" / "0.wav").unlink()
    assert voices.installed() == ["ljspeech"]
    assert voices.effective("thorsten") == "ljspeech"      # its deb was removed after the choice
    (root / "ljspeech" / "0.wav").unlink()
    assert voices.effective("thorsten") is None            # nobody speaks


def test_the_old_one_folder_override_still_names_the_default_voice(tmp_path, monkeypatch):
    monkeypatch.setenv("DT_VOICE_DIR", str(tmp_path / "one"))
    assert voices.voice_dir() == str(tmp_path / "one")
    assert voices.voice_dir("ljspeech") == str(tmp_path / "one")
    assert voices.voice_dir("thorsten").endswith("/thorsten")
    assert voices.voice_dir("../etc") == str(tmp_path / "one")    # not a voice: the default


def test_the_setting_takes_a_known_voice_only(tmp_path):
    s = CallerSettings(str(tmp_path))
    assert s.get()["voice"] == "ljspeech"
    assert s.update({"voice": "thorsten"})["voice"] == "thorsten"
    assert CallerSettings(str(tmp_path)).get()["voice"] == "thorsten"
    with pytest.raises(ValueError):
        s.update({"voice": "../etc"})


def test_a_name_is_looked_up_in_the_speaking_voices_own_map(root):
    assert name_stem("ann", "thorsten") == "bull"
    assert name_stem("ann", "ljspeech") == "ann"           # no map there: the name itself


def test_the_call_names_its_voice_and_the_clip_route_serves_that_voice(root, mk_client):
    c = mk_client()
    view = c.get("/caller/settings").json()
    assert [v["key"] for v in view["voices"]] == ["ljspeech", "thorsten"]
    assert view["voice"] == "ljspeech"
    assert c.get("/caller/clips/t20.wav").content == b"ljspeech"
    assert c.post("/caller/settings", json={"voice": "thorsten"}).status_code == 200
    assert c.get("/caller/settings").json()["voice"] == "thorsten"
    assert c.get("/caller/clips/t20.wav").content == b"thorsten"
    # a call made before the switch still gets the voice it named
    assert c.get("/caller/clips/t20.wav?v=ljspeech").content == b"ljspeech"
    assert c.get("/caller/clips/t20.wav?v=../etc").status_code == 404


def test_a_voice_that_is_not_installed_cannot_be_chosen(root, mk_client):
    (root / "thorsten" / "0.wav").unlink()
    c = mk_client()
    r = c.post("/caller/settings", json={"voice": "thorsten"})
    assert r.status_code == 422 and "not installed" in r.json()["detail"]
    assert [v["key"] for v in c.get("/caller/settings").json()["voices"]] == ["ljspeech"]


def test_the_published_call_carries_the_voice(root, tmp_path):
    from trainer.caller.caller import Caller
    from trainer.games.x01 import X01
    s = CallerSettings(str(tmp_path / "s"))
    s.update({"mode": "tablet", "voice": "thorsten"})
    calls = []
    game = X01(start=40)
    c = Caller(s, calls.append, lambda: True, rng=random.Random(0), game=lambda: game,
               online=lambda: False, run_id=lambda: "r")
    c.on_game_start("x01", {}, "ann")
    assert calls and calls[-1]["voice"] == "thorsten"
    assert "bull" in calls[-1]["clips"]                      # the name from Thorsten's own map


def test_the_pi_speaker_plays_the_named_voice(root):
    assert clip_path("t20", "thorsten") == str(root / "thorsten" / "t20.wav")
    assert clip_path("t20", None) == str(root / "ljspeech" / "t20.wav")
    assert clip_path("t20", "../etc") == str(root / "ljspeech" / "t20.wav")
