"""Phrase rules for the LJSpeech caller. One phrase per moment."""
import random

import pytest

from trainer.caller.phrases import (STEMS, dart_stem, game_start_phrase, name_stem,
                                    need_phrase, variant, visit_phrase)


@pytest.fixture(autouse=True)
def _stand_in_players_in_the_pack(monkeypatch):
    """The v1 pack's only name clips are real players' names; these tests use stand-ins, so the
    manifest gains them here (the shipped pack_ljspeech.txt is unchanged)."""
    from trainer.caller import phrases
    monkeypatch.setattr(phrases, "STEMS", phrases.STEMS | {"ann", "cat", "owen", "nia"})


def _family(key: str) -> set[str]:
    """`key` plus pack stems of the form `{key}+{integer}`. Numbered leg shots are not siblings."""
    prefix = key + "+"
    n = len(prefix)
    return {key} | {s for s in STEMS if s.startswith(prefix) and s[n:].isdigit()}


def test_every_stem_the_module_can_emit_is_in_the_pack():
    rng = random.Random(0)
    out = set()
    for n in range(0, 181):
        out |= set(visit_phrase(busted=False, over=False, match=False, legs_won=0,
                                solo=False, total=n, rng=rng))
    for leg in range(1, 25):
        out |= set(visit_phrase(busted=False, over=True, match=False, legs_won=leg,
                                solo=False, total=None, rng=rng))
    for r in range(0, 200):
        out |= set(need_phrase("ann", r, True, rng)) | set(need_phrase("ann", r, False, rng))
    for s in ("S20", "D20", "T20", "BULL", "25", "MISS"):
        out.add(dart_stem(s))
    for ring in "SDT":
        for n in range(1, 21):
            stem = dart_stem(f"{ring}{n}")
            if stem is not None:
                out.add(stem)
    assert {"5", "d16", "t19"} <= out
    from trainer.caller import phrases
    assert out <= phrases.STEMS            # the manifest as the fixture extends it


def test_a_plain_501_start_is_game_on_never_the_bull_off_phrase():
    assert game_start_phrase("x01", {}, "ann", random.Random(1))[0].startswith("gameon")


def test_a_resumed_game_says_nothing():
    assert game_start_phrase("x01", {"resumed": True}, "ann", random.Random(1)) == []


def test_the_bull_off_start_and_its_handover():
    assert game_start_phrase("bulloff", {"pending_mode": "match501"}, None,
                             random.Random(1))[0].startswith("bulling_start")
    p = game_start_phrase("match501", {"after_bulloff": True}, "ann", random.Random(1))
    assert p[0] == "ann" and p[1].startswith("bulling_end") and p[2].startswith("gameon")


def test_names_that_are_not_stems_give_no_clip():
    for n in ("Dr. Bob", "tüna", "", None, "Steve"):
        assert name_stem(n) is None
    assert name_stem(" Cat ") == "cat"


def test_need_phrase_respects_bogeys_and_straight_out():
    assert need_phrase(None, 169, True, random.Random(0)) == []
    assert need_phrase(None, 169, False, random.Random(0))[-1] == "c_169"
    assert need_phrase(None, 1, False, random.Random(0)) == []


def test_won_legs_name_their_number_and_a_match_is_match_shot():
    assert visit_phrase(busted=False, over=True, match=False, legs_won=2, solo=False,
                        total=None, rng=random.Random(0)) == ["gameshot_l2_n"]
    assert visit_phrase(busted=False, over=True, match=False, legs_won=21, solo=False,
                        total=None, rng=random.Random(0))[0].startswith("gameshot")
    assert visit_phrase(busted=False, over=True, match=True, legs_won=3, solo=False,
                        total=None, rng=random.Random(0))[0].startswith("matchshot")
    assert visit_phrase(busted=True, over=False, match=False, legs_won=0, solo=False,
                        total=60, rng=random.Random(0))[0].startswith("busted")


def test_three_darts_totaling_180_is_the_bare_number():
    assert visit_phrase(busted=False, over=False, match=False, legs_won=0, solo=False,
                        total=180, rng=random.Random(0)) == ["180"]


def test_an_unfinished_visit_says_nothing():
    assert visit_phrase(busted=False, over=False, match=False, legs_won=0, solo=False,
                        total=None, rng=random.Random(0)) == []


def test_a_solo_win_is_a_gameshot_not_a_numbered_leg():
    p = visit_phrase(busted=False, over=True, match=False, legs_won=2, solo=True,
                     total=None, rng=random.Random(0))
    assert len(p) == 1
    assert p[0] in _family("gameshot")
    assert not p[0].startswith("gameshot_l")


def test_a_named_double_out_finish_of_40():
    p = need_phrase("ann", 40, True, random.Random(0))
    assert len(p) == 3
    assert p[0] == "ann"
    assert p[1] in _family("you_require")
    assert p[2] == "c_40"


def test_a_plain_start_names_the_opener_after_game_on():
    p = game_start_phrase("x01", {}, "ann", random.Random(1))
    assert len(p) == 2
    assert p[0].startswith("gameon")
    assert p[1] == "ann"


def test_each_bed_maps_to_its_pack_stem():
    assert dart_stem("S5") == "5"
    assert dart_stem("D16") == "d16"
    assert dart_stem("T19") == "t19"
    assert dart_stem("S20") == "20"
    assert dart_stem("BULL") == "bullseye"
    assert dart_stem("25") == "bull"
    assert dart_stem("MISS") == "0"
    for bad in ("S25", "D25", "OUTER", ""):
        assert dart_stem(bad) is None


def test_variant_returns_only_the_key_or_a_real_sibling():
    rng = random.Random(0)
    got = variant("gameon", rng)
    assert got in _family("gameon")
    assert got in STEMS
    seen = {variant("gameshot", rng) for _ in range(30)}
    assert seen <= _family("gameshot")
    assert seen <= STEMS
    assert not any(s.startswith("gameshot_l") for s in seen)


# --- players.json: the pack maps a player's name to its spoken clip (pack v2) ---

def _pack(tmp_path, monkeypatch, text):
    d = tmp_path / "voice"
    d.mkdir()
    if text is not None:
        (d / "players.json").write_text(text, encoding="utf-8")
    monkeypatch.setenv("DT_VOICE_DIR", str(d))
    return d


def test_a_mapped_name_plays_its_spoken_clip(tmp_path, monkeypatch):
    _pack(tmp_path, monkeypatch, '{"ann": "bull.wav", "nia": "gameon.wav", "nie": "gameon.wav"}')
    assert name_stem(" ANN ") == "bull"
    assert name_stem("nia") == "gameon"
    assert name_stem("nie") == "gameon"   # two names, one clip
    assert need_phrase("ann", 40, True, random.Random(0))[0] == "bull"


def test_without_a_map_the_name_is_its_own_clip(tmp_path, monkeypatch):
    """Voice deb 1.0.x has no players.json: names keep working the old way."""
    _pack(tmp_path, monkeypatch, None)
    assert name_stem("ann") == "ann"


def test_an_unmapped_name_falls_back_to_its_own_clip(tmp_path, monkeypatch):
    _pack(tmp_path, monkeypatch, '{"ann": "bull.wav"}')
    assert name_stem("cat") == "cat"


def test_a_broken_map_is_ignored(tmp_path, monkeypatch):
    for i, text in enumerate(("{not json", "[1, 2]", '{"ann": 5}')):
        sub = tmp_path / ("b%d" % i)
        sub.mkdir()
        (sub / "players.json").write_text(text, encoding="utf-8")
        monkeypatch.setenv("DT_VOICE_DIR", str(sub))
        assert name_stem("ann") == "ann"


def test_a_map_cannot_name_a_path_or_an_unknown_clip(tmp_path, monkeypatch):
    _pack(tmp_path, monkeypatch, '{"ann": "../../etc/passwd", "cat": "nobody.wav"}')
    assert name_stem("ann") == "ann"
    assert name_stem("cat") == "cat"


def test_a_name_with_no_clip_and_no_map_entry_is_not_called(tmp_path, monkeypatch):
    _pack(tmp_path, monkeypatch, '{"ann": "bull.wav"}')
    assert name_stem("Steve") is None


def test_the_map_is_reread_when_the_pack_changes(tmp_path, monkeypatch):
    import os
    d = _pack(tmp_path, monkeypatch, '{"ann": "bull.wav"}')
    assert name_stem("ann") == "bull"
    p = d / "players.json"
    p.write_text("{}", encoding="utf-8")
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    assert name_stem("ann") == "ann"
