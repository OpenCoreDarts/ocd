"""Playback levels sit in levels.json. Tests read that file; they do not decode audio."""
import json
import math
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
LEVELS_PATH = PKG / "ocd_sfx" / "levels.json"
MANIFEST_PATH = PKG / "ocd_sfx" / "vendor" / "sfx-kit" / "manifest.json"

TARGET_TYPICAL_LUFS = -21.5
VOICE_REFERENCE_LUFS = -18.5
PEAK_CEILING_DBTP = -1.0
WINDOW_S = 0.150
SHORT_CLIP_S = 0.400


def _db(gain: float) -> float:
    return 20.0 * math.log10(gain)


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2:
        return ordered[mid]
    return 0.5 * (ordered[mid - 1] + ordered[mid])


def _load() -> tuple[dict, dict]:
    levels = json.loads(LEVELS_PATH.read_text(encoding="utf-8"))
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert isinstance(levels, dict) and isinstance(manifest, dict)
    return levels, manifest


def test_every_manifest_sound_has_a_levels_entry():
    levels, manifest = _load()
    sounds = levels["sounds"]
    assert set(sounds) == set(manifest)
    for sid, entry in manifest.items():
        row = sounds[sid]
        assert row["file"] == entry["file"]
        assert isinstance(row["loudness_lufs"], (int, float))
        assert isinstance(row["true_peak_dbtp"], (int, float))
        assert isinstance(row["gain"], (int, float)) and row["gain"] > 0
        assert isinstance(row.get("notes", ""), str)


def test_recorded_constants_match_the_playback_targets():
    levels, _manifest = _load()
    assert levels["target_typical_lufs"] == TARGET_TYPICAL_LUFS
    assert levels["voice_reference_lufs"] == VOICE_REFERENCE_LUFS
    assert levels["peak_ceiling_dbtp"] == PEAK_CEILING_DBTP
    assert levels["window_s"] == WINDOW_S
    assert abs(TARGET_TYPICAL_LUFS - (VOICE_REFERENCE_LUFS - 3.0)) < 1e-9


def test_kit_gain_shifts_the_median_file_to_the_typical_target():
    levels, _manifest = _load()
    loud = [row["loudness_lufs"] for row in levels["sounds"].values()]
    median = _median(loud)
    want = 10 ** ((TARGET_TYPICAL_LUFS - median) / 20.0)
    assert abs(levels["median_loudness_lufs"] - median) < 0.05
    assert abs(levels["kit_gain"] - want) < 1e-6


def test_every_cue_carries_the_one_kit_gain_unless_its_peak_cap_is_recorded():
    levels, _manifest = _load()
    kit = levels["kit_gain"]
    capped = 0
    for sid, row in levels["sounds"].items():
        if row.get("capped"):
            capped += 1
            assert row["gain"] < kit, sid
            assert isinstance(row.get("below_tier_lu"), (int, float)), sid
            assert row["below_tier_lu"] > 0, sid
            played_tier = row["loudness_lufs"] + _db(kit)
            played = row["loudness_lufs"] + _db(row["gain"])
            assert abs(row["below_tier_lu"] - (played_tier - played)) < 0.05, sid
        else:
            assert abs(row["gain"] - kit) < 1e-9, sid
            assert not row.get("below_tier_lu"), sid
    assert capped >= 0


def test_the_typical_median_cue_plays_at_the_target_within_a_tenth_of_a_lu():
    levels, _manifest = _load()
    played = [row["loudness_lufs"] + _db(row["gain"]) for row in levels["sounds"].values()]
    assert abs(_median(played) - TARGET_TYPICAL_LUFS) < 0.1


def test_uncapped_cues_keep_the_kit_relative_tiers():
    levels, _manifest = _load()
    uncapped = [(sid, row) for sid, row in levels["sounds"].items() if not row.get("capped")]
    assert len(uncapped) >= 2
    for i, (_a, ra) in enumerate(uncapped):
        for _b, rb in uncapped[i + 1:]:
            file_delta = ra["loudness_lufs"] - rb["loudness_lufs"]
            played_a = ra["loudness_lufs"] + _db(ra["gain"])
            played_b = rb["loudness_lufs"] + _db(rb["gain"])
            assert abs(file_delta - (played_a - played_b)) < 0.05


def test_no_gain_pushes_true_peak_above_the_ceiling():
    levels, _manifest = _load()
    ceiling = levels["peak_ceiling_dbtp"]
    for sid, row in levels["sounds"].items():
        after = row["true_peak_dbtp"] + _db(row["gain"])
        assert after <= ceiling + 1e-6, "%s peak after gain %.3f" % (sid, after)


def test_short_clips_say_they_were_measured_with_a_silence_pad():
    levels, manifest = _load()
    for sid, entry in manifest.items():
        notes = levels["sounds"][sid].get("notes") or ""
        if entry["duration"] < SHORT_CLIP_S:
            assert "400" in notes, sid
            assert "silence" in notes.lower(), sid
        else:
            assert "400" not in notes, sid
