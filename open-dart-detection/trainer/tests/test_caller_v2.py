"""Soundpack v2 (pack.json,
MP3 clips, players/ names, hyphenated voice keys, the new OCD moments — and a v1 pack that hears
exactly what it heard before."""
import json
import random
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from trainer.caller import phrases, voices
from trainer.server import create_app
from trainer.tests.test_caller import _caller, _preview, _scores

V2 = "vd-british-mc-1"
V2_STEMS = ["0", "20", "t20", "d20", "bull", "bullseye", "gameon", "gameon+1", "180", "180+1",
            "busted", "gameshot", "matchshot", "you_require", "c_40", "closed", "opened", "opened+1",
            "life_lost",
            "eliminated", "hole_in_one", "birdie", "deciding_leg", "hat_trick", "three_in_a_bed",
            "white_horse", "pressure", "target_met", "forfeit", "well_played"]


@pytest.fixture(autouse=True)
def _stand_in_players_in_the_pack(monkeypatch):
    """The v1 pack's only name clips are real players' names; these tests use stand-ins, so the
    manifest gains them here (the shipped pack_ljspeech.txt is unchanged)."""
    from trainer.caller import phrases
    monkeypatch.setattr(phrases, "STEMS", phrases.STEMS | {"ann", "cat", "owen", "nia"})


@pytest.fixture
def root(tmp_path, monkeypatch):
    """A voices root with a v1 pack (WAV, root players.json) and a v2 pack (MP3, players/)."""
    r = tmp_path / "voices"
    v1 = r / "ljspeech"
    v1.mkdir(parents=True)
    for s in ("0", "20", "t20", "180", "gameon", "bull"):
        (v1 / (s + ".wav")).write_bytes(b"wav-" + s.encode())
    (v1 / "players.json").write_text(json.dumps({"ann": "bull.wav"}))
    v2 = r / V2
    (v2 / "players").mkdir(parents=True)
    for s in V2_STEMS:
        (v2 / (s + ".mp3")).write_bytes(b"mp3-" + s.encode())
    (v2 / "players" / "sam.mp3").write_bytes(b"mp3-sam")
    (v2 / "players" / "bull.mp3").write_bytes(b"mp3-player-bull")
    (v2 / "players" / "players.json").write_text(json.dumps({"cat": "sam.mp3", "Bull": "bull.mp3"}))
    (v2 / "pack.json").write_text(json.dumps({
        "format": 2, "display_name": "British MC 1", "ai_generated": True,
        "ai_label": "AI voice (synthetic, invented with Qwen3-TTS, Apache-2.0)",
        "ext": "mp3", "stems": V2_STEMS + ["../../etc/passwd", "a/b"]}))
    (r / "Bad.Key").mkdir()
    monkeypatch.delenv("DT_VOICE_DIR", raising=False)
    monkeypatch.setenv("DT_VOICES_DIR", str(r))
    return r


# ── voices ──────────────────────────────────────────────────────────────────────────────────

def test_a_v2_pack_is_found_by_its_folder_and_a_bad_key_never(root):
    assert voices.installed() == ["ljspeech", V2]
    assert voices.valid_key(V2) and not voices.valid_key("Bad.Key")
    for bad in ("../ljspeech", "a/b", "-x", "", "x" * 49, "Bad.Key"):
        assert not voices.valid_key(bad)
        assert not voices.is_installed(bad)
    assert not voices.valid_key(None)


def test_a_synthetic_voice_says_so_by_name_and_with_its_line(root):
    assert voices.label("ljspeech") == "LJSpeech" and voices.ai_label("ljspeech") is None
    assert voices.label(V2) == "British MC 1 (AI)"
    assert voices.ai_label(V2) == "AI voice (synthetic, invented with Qwen3-TTS, Apache-2.0)"
    # already suffixed: not twice; no ai_label of its own: a plain one
    meta = json.loads((root / V2 / "pack.json").read_text())
    meta.update(display_name="Robo (AI)", ai_label=None)
    (root / V2 / "pack.json").write_text(json.dumps(meta))
    voices._meta_cache.clear()
    assert voices.label(V2) == "Robo (AI)"
    assert voices.ai_label(V2) == "AI voice (synthetic)"


def test_pack_stems_drop_anything_that_is_not_a_plain_name(root):
    have = phrases.stems(V2)
    assert "closed" in have and "../../etc/passwd" not in have and "a/b" not in have
    assert phrases.stems("ljspeech") is phrases.STEMS


# ── phrases ─────────────────────────────────────────────────────────────────────────────────

def test_a_v2_player_name_comes_from_players_and_never_from_a_base_clip(root):
    assert phrases.name_stem("cat", V2) == "players/sam"
    # "Bull" is the player's own clip, not the outer bull
    assert phrases.name_stem("Bull", V2) == "players/bull"
    # a name with no clip in players/ says nothing, even when a base clip has that name
    assert phrases.name_stem("gameon", V2) is None
    # v1 unchanged: root players.json, a bare stem
    assert phrases.name_stem("ann", "ljspeech") == "bull"


def test_a_v1_pack_hears_no_new_moment_and_its_rng_is_untouched(root):
    rng, ref = random.Random(7), random.Random(7)
    for key in ("closed", "life_lost", "deciding_leg", "hat_trick", "well_played", "pressure"):
        assert phrases.moment(key, rng, "ljspeech") == []
    assert phrases.visit_phrase(busted=False, over=False, match=False, legs_won=0, solo=False,
                                total=180, rng=rng, voice="ljspeech") == ["180"]
    assert rng.random() == ref.random()


def test_a_v2_total_may_take_its_flair(root):
    seen = {tuple(phrases.visit_phrase(busted=False, over=False, match=False, legs_won=0, solo=False,
                                       total=180, rng=random.Random(i), voice=V2)) for i in range(20)}
    assert seen == {("180",), ("180+1",)}


def test_visit_shapes(root):
    rng = random.Random(0)
    assert phrases.visit_pattern_phrase(["BULL", "25", "BULL"], "x01", rng, V2) == ["hat_trick"]
    assert phrases.visit_pattern_phrase(["T20", "T20", "T20"], "x01", rng, V2) == ["three_in_a_bed"]
    assert phrases.visit_pattern_phrase(["S20", "S20", "S20"], "x01", rng, V2) == []
    assert phrases.visit_pattern_phrase(["T20", "T19", "T18"], "cricket", rng, V2) == ["white_horse"]
    assert phrases.visit_pattern_phrase(["T20", "T19", "T18"], "x01", rng, V2) == []
    assert phrases.visit_pattern_phrase(["T20", "T20", "T20"], "x01", rng, "ljspeech") == []


def test_state_moments_read_structured_fields(root):
    rng = random.Random(0)
    m = phrases.state_moment_phrase
    a = {"game": "cricket", "per_player": [{"closed": [False] * 7}]}
    b = {"game": "cricket", "per_player": [{"closed": [True] + [False] * 6}]}
    assert m("cricket", a, b, None, rng, V2) == ["closed"]
    assert m("cricket", b, b, None, rng, V2) == []
    # two players: the first to three marks OPENS the number ("Open!", soundpack 2.1.0); the
    # second closes it
    def cr(*rows):
        return {"game": "cricket", "per_player": [{"closed": list(r)} for r in rows]}
    f7, t20 = [False] * 7, [True] + [False] * 6
    two0, opened, dead = cr(f7, f7), cr(t20, f7), cr(t20, t20)
    assert m("cricket", two0, opened, None, rng, V2) in (["opened"], ["opened+1"]), "opening 20"
    assert m("cricket", opened, dead, None, rng, V2) == ["closed"]
    assert m("cricket", opened, opened, None, rng, V2) == []
    # three players: the second to three marks says nothing — 20 was open already and is not dead
    assert m("cricket", cr(t20, f7, f7), cr(t20, t20, f7), None, rng, V2) == []
    assert m("cricket", cr(t20, t20, f7), cr(t20, t20, t20), None, rng, V2) == ["closed"]
    # one visit that kills one number and opens another: the dead number is the bigger news
    t19 = [False, True] + [False] * 5
    both = [True, True] + [False] * 5
    assert m("cricket", cr(t20, f7), cr(both, t20), None, rng, V2) == ["closed"]
    assert m("cricket", cr(f7, f7), cr(t19, f7), None, rng, V2)[0].startswith("opened")
    k1 = {"game": "killer", "lives": [3, 3, 3], "alive": [True] * 3, "is_killer": [False] * 3}
    k2 = dict(k1, lives=[2, 3, 3])
    k3 = dict(k1, lives=[0, 3, 3], alive=[False, True, True])
    assert m("killer", k1, k2, None, rng, V2) == ["life_lost"]
    assert m("killer", k2, k3, None, rng, V2) == ["eliminated"]
    g1 = {"game": "golf", "hole_scores": [3]}
    assert m("golf", g1, dict(g1, hole_scores=[3, 1]), None, rng, V2) == ["hole_in_one"]
    assert m("golf", g1, dict(g1, hole_scores=[3, 2]), None, rng, V2) == ["birdie"]
    assert m("golf", g1, dict(g1, hole_scores=[3, 3]), None, rng, V2) == []
    assert m("cricket", a, b, None, rng, "ljspeech") == []
    assert m("cricket", two0, opened, None, rng, "ljspeech") == [], "a pack without the clip is silent"
    assert m("cricket", None, b, None, rng, V2) == []


def test_a_pressure_drill_says_met_or_forfeit(root):
    rng = random.Random(0)
    ok = {"pressure": True, "restarts": 0, "checkouts": 3}
    bad = {"pressure": True, "restarts": 2, "checkouts": 3}
    assert phrases.game_over_extras("checkout", ok, False, rng, V2) == ["target_met"]
    assert phrases.game_over_extras("checkout", bad, False, rng, V2) == ["forfeit"]
    assert phrases.game_over_extras("checkout", {"restarts": 0}, False, rng, V2) == []
    assert phrases.game_over_extras("gotcha", {}, True, rng, V2) == ["well_played"]
    assert phrases.game_over_extras("checkout", ok, True, rng, "ljspeech") == []


def test_game_on_under_pressure(root):
    clips = phrases.game_start_phrase("checkout", {}, None, random.Random(0), V2, pressure=True)
    assert clips[0] in ("gameon", "gameon+1") and clips[-1] == "pressure"
    v1 = phrases.game_start_phrase("checkout", {}, None, random.Random(0), "ljspeech", pressure=True)
    assert len(v1) == 1 and "pressure" not in v1


# ── the caller ──────────────────────────────────────────────────────────────────────────────

def test_the_caller_speaks_a_v2_moment_once_per_visit(tmp_path, root):
    from trainer.games.registry import make_game
    game = make_game("cricket", {"players": ["a"]})
    caller, calls, settings = _caller(tmp_path, game=lambda: game)
    settings.update({"voice": V2})
    caller.on_game_start("cricket", {"resumed": True}, "a")
    pv = _preview(game, ["T20"], player="a")
    caller.on_visit(pv, _scores(pv))
    caller.on_visit(pv, _scores(pv))     # a re-preview of the same dart
    moments = [c for c in calls if c["reason"] == "moment"]
    assert [c["clips"] for c in moments] == [["closed"]]
    assert moments[0]["voice"] == V2


def test_a_v1_caller_publishes_no_moment(tmp_path, root, monkeypatch):
    from trainer.games.registry import make_game
    game = make_game("cricket", {"players": ["a"]})
    caller, calls, settings = _caller(tmp_path, game=lambda: game)
    settings.update({"voice": "ljspeech"})
    caller.on_game_start("cricket", {"resumed": True}, "a")
    pv = _preview(game, ["T20", "T20", "T20"], player="a")
    caller.on_visit(pv, _scores(pv))
    assert [c for c in calls if c["reason"] == "moment"] == []


def test_deciding_leg_is_said_once_and_not_on_resume(tmp_path, root):
    game = SimpleNamespace(legs=[1, 1], legs_to_win=2, is_over=False, players=["a", "b"],
                           state=lambda: {"game": "x01"})
    caller, calls, settings = _caller(tmp_path, game=lambda: game)
    settings.update({"voice": V2})
    caller.on_game_start("match501", {}, "a")
    caller._begin_visit("a")
    caller._begin_visit("b")
    assert [c["clips"] for c in calls if c["reason"] == "deciding_leg"] == [["deciding_leg"]]
    calls.clear()
    caller.on_game_start("match501", {"resumed": True}, "a")
    caller._begin_visit("a")
    assert [c for c in calls if c["reason"] == "deciding_leg"] == []
    # a first-to-1 game has no deciding leg
    game.legs, game.legs_to_win = [0, 0], 1
    caller.on_game_start("match501", {}, "a")
    caller._begin_visit("a")
    assert [c for c in calls if c["reason"] == "deciding_leg"] == []


# ── routes ──────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def client(tmp_path, root):
    return TestClient(create_app(str(tmp_path / "data"), capture_fn=lambda: {}, ts_fn=lambda: "1"))


def test_a_v2_clip_is_served_with_its_real_content_type(client):
    r = client.get("/caller/clips/t20", params={"v": V2})
    assert r.status_code == 200 and r.content == b"mp3-t20"
    assert r.headers["content-type"].split(";")[0] == "audio/mpeg"
    r = client.get("/caller/clips/players/sam", params={"v": V2})
    assert r.status_code == 200 and r.content == b"mp3-sam"
    # the old URL answers WAV only, as it always did
    assert client.get("/caller/clips/t20.wav", params={"v": V2}).status_code == 404
    r = client.get("/caller/clips/t20.wav", params={"v": "ljspeech"})
    assert r.status_code == 200 and r.headers["content-type"].split(";")[0] == "audio/wav"
    r = client.get("/caller/clips/t20", params={"v": "ljspeech"})
    assert r.status_code == 200 and r.content == b"wav-t20"


def test_clip_routes_refuse_every_way_out(client):
    for path, v in (("/caller/clips/players/..%2Fpack.json", V2), ("/caller/clips/players/.hidden", V2),
                    ("/caller/clips/t20", "../ljspeech"), ("/caller/clips/t20", "Bad.Key"),
                    ("/caller/clips/..%2F..%2Fetc%2Fpasswd", V2), ("/caller/clips/not-listed", V2),
                    ("/caller/clips/players/gameon", V2)):
        assert client.get(path, params={"v": v}).status_code == 404, (path, v)


def test_settings_list_the_v2_voice_and_accept_its_key(client):
    body = client.get("/caller/settings").json()
    assert {"key": V2, "label": "British MC 1 (AI)",
            "ai_label": "AI voice (synthetic, invented with Qwen3-TTS, Apache-2.0)"} in body["voices"]
    r = client.post("/caller/settings", json={"voice": V2})
    assert r.status_code == 200 and r.json()["voice"] == V2
    assert client.post("/caller/settings", json={"voice": "../x"}).status_code == 422


def test_a_number_the_voice_lacks_is_not_half_said(root):
    """Soundpack v2 has no c_159…c_169 (bogeys; only straight-out asks for them)."""
    rng = random.Random(0)
    assert "c_159" not in phrases.stems(V2)
    assert phrases.need_phrase(None, 159, False, rng, V2) == []
    assert phrases.need_phrase(None, 40, False, rng, V2)[-1] == "c_40"
    assert phrases.need_phrase(None, 159, False, rng, "ljspeech")[-1] == "c_159"
