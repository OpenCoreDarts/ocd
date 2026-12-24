#!/usr/bin/env python3
"""Write ocd_sfx/levels.json from the vendored kit.

    python3 ocd-sfx/scripts/level_cues.py
    python3 ocd-sfx/scripts/level_cues.py --check

Loudness is the loudest 150 ms, K-weighted, in LUFS — the kit's own matching
scale. True peak comes from ffmpeg ebur128. One kit gain shifts the median
file to the typical target; a cue whose peak would pass the ceiling is capped
and records how far it sits below its tier. --check exits 1 when the file is
stale against the WAVs. Needs ffmpeg, numpy and scipy. The package tests do
not run this script.
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import subprocess
import sys
from pathlib import Path

import numpy as np
from scipy.signal import lfilter

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
KIT = PKG / "ocd_sfx" / "vendor" / "sfx-kit"
MANIFEST = KIT / "manifest.json"
LEVELS = PKG / "ocd_sfx" / "levels.json"

# Typical cue sits 3 LU under the caller voice as played.
TARGET_TYPICAL_LUFS = -21.5
# Caller voice as played on the tablet.
VOICE_REFERENCE_LUFS = -18.5
# Leave headroom so a boosted cue does not clip.
PEAK_CEILING_DBTP = -1.0
# The kit matches sounds on the loudest 150 ms, K-weighted.
WINDOW_S = 0.150
# Clips shorter than a 400 ms block are padded so the window has a defined neighbourhood.
SHORT_CLIP_S = 0.400
# Decode rate of the ITU-R BS.1770 K-weighting coefficients below.
SR = 48000

# ITU-R BS.1770 K-weighting at 48 kHz.
B1 = [1.53512485958697, -2.69169618940638, 1.19839281085285]
A1 = [1.0, -1.69065929318241, 0.73248077421585]
B2 = [1.0, -2.0, 1.0]
A2 = [1.0, -1.99004745483398, 0.99007225036621]

LOUDNESS_TOL = 0.05
PEAK_TOL = 0.15
GAIN_TOL = 1e-4


def db(gain: float) -> float:
    return 20.0 * math.log10(gain)


def pcm(path: Path) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-ac", "2", "-ar", str(SR), "-f", "f32le", "-"],
        capture_output=True,
        check=False,
    )
    if raw.returncode != 0 or not raw.stdout:
        raise RuntimeError("ffmpeg decode failed for %s" % path.name)
    return np.frombuffer(raw.stdout, dtype=np.float32).reshape(-1, 2)


def loudest_150ms(samples: np.ndarray) -> float:
    if len(samples) == 0:
        return float("-inf")
    weighted = lfilter(B2, A2, lfilter(B1, A1, samples, axis=0), axis=0)
    ms = (weighted ** 2).sum(axis=1)
    width = int(SR * WINDOW_S)
    if len(ms) < width:
        ms = np.concatenate([ms, np.zeros(width - len(ms))])
    cum = np.concatenate([[0.0], np.cumsum(ms)])
    means = (cum[width:] - cum[:-width]) / width
    return -0.691 + 10.0 * math.log10(max(float(means.max()), 1e-12))


def measure_loudness(path: Path) -> tuple[float, str]:
    samples = pcm(path)
    duration = len(samples) / float(SR)
    notes = ""
    if duration < SHORT_CLIP_S:
        pad = int(round(SHORT_CLIP_S * SR)) - len(samples)
        if pad > 0:
            samples = np.concatenate([samples, np.zeros((pad, 2), dtype=np.float32)])
        notes = "clip shorter than 400 ms; measured with silence pad to 400 ms"
    return loudest_150ms(samples), notes


def true_peak_dbtp(path: Path) -> float:
    proc = subprocess.run(
        ["ffmpeg", "-i", str(path), "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True,
        text=True,
        check=False,
    )
    text = (proc.stderr or "") + (proc.stdout or "")
    peaks: list[float] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("Peak:"):
            parts = stripped.split()
            if len(parts) >= 2:
                try:
                    peaks.append(float(parts[1]))
                except ValueError:
                    continue
    if not peaks:
        raise RuntimeError("ffmpeg ebur128 reported no true peak for %s" % path.name)
    return max(peaks)


def load_manifest() -> dict[str, dict]:
    raw = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise RuntimeError("manifest.json is not an object")
    return raw


def measure_kit() -> dict:
    manifest = load_manifest()
    rows: dict[str, dict] = {}
    loudnesses: list[float] = []
    for sid, entry in manifest.items():
        rel = entry.get("file")
        if not isinstance(rel, str):
            raise RuntimeError("%s has no file" % sid)
        path = KIT / rel
        if not path.is_file():
            raise RuntimeError("missing %s" % rel)
        loud, notes = measure_loudness(path)
        peak = true_peak_dbtp(path)
        loud_r = round(loud, 3)
        peak_r = round(peak, 2)
        loudnesses.append(loud_r)
        rows[sid] = {
            "file": rel,
            "loudness_lufs": loud_r,
            "true_peak_dbtp": peak_r,
            "notes": notes,
        }
    median = statistics.median(loudnesses)
    kit_gain_db = TARGET_TYPICAL_LUFS - median
    kit_gain = 10 ** (kit_gain_db / 20.0)
    sounds: dict[str, dict] = {}
    for sid, row in rows.items():
        max_gain_db = PEAK_CEILING_DBTP - row["true_peak_dbtp"]
        gain_db = min(kit_gain_db, max_gain_db)
        capped = gain_db < kit_gain_db - 1e-9
        gain = 10 ** (gain_db / 20.0)
        out = {
            "file": row["file"],
            "loudness_lufs": row["loudness_lufs"],
            "true_peak_dbtp": row["true_peak_dbtp"],
            "gain": gain,
            "capped": capped,
            "notes": row["notes"],
        }
        if capped:
            out["below_tier_lu"] = round(kit_gain_db - gain_db, 3)
        sounds[sid] = out
    return {
        "kit_gain": kit_gain,
        "median_loudness_lufs": round(median, 3),
        "peak_ceiling_dbtp": PEAK_CEILING_DBTP,
        "sounds": sounds,
        "target_typical_lufs": TARGET_TYPICAL_LUFS,
        "voice_reference_lufs": VOICE_REFERENCE_LUFS,
        "window_s": WINDOW_S,
    }


def write_levels(data: dict) -> None:
    LEVELS.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def close(a: float, b: float, tol: float) -> bool:
    return abs(a - b) <= tol


def check() -> int:
    if not LEVELS.is_file():
        print("no levels.json: run scripts/level_cues.py", file=sys.stderr)
        return 1
    stored = json.loads(LEVELS.read_text(encoding="utf-8"))
    if not isinstance(stored, dict):
        print("levels.json is not an object", file=sys.stderr)
        return 1
    fresh = measure_kit()
    bad: list[str] = []
    for key in (
        "target_typical_lufs",
        "voice_reference_lufs",
        "peak_ceiling_dbtp",
        "window_s",
        "kit_gain",
        "median_loudness_lufs",
    ):
        if key not in stored:
            bad.append("missing %s" % key)
            continue
        tol = GAIN_TOL if key == "kit_gain" else LOUDNESS_TOL
        if not isinstance(stored[key], (int, float)) or not close(float(stored[key]), float(fresh[key]), tol):
            bad.append("%s stale" % key)
    stored_sounds = stored.get("sounds")
    if not isinstance(stored_sounds, dict):
        print("levels.json has no sounds", file=sys.stderr)
        return 1
    if set(stored_sounds) != set(fresh["sounds"]):
        bad.append("sound ids differ from the kit")
    for sid, want in fresh["sounds"].items():
        got = stored_sounds.get(sid)
        if not isinstance(got, dict):
            bad.append("%s missing" % sid)
            continue
        if got.get("file") != want["file"]:
            bad.append("%s file" % sid)
        if not isinstance(got.get("loudness_lufs"), (int, float)) or not close(
            float(got["loudness_lufs"]), float(want["loudness_lufs"]), LOUDNESS_TOL
        ):
            bad.append("%s loudness" % sid)
        if not isinstance(got.get("true_peak_dbtp"), (int, float)) or not close(
            float(got["true_peak_dbtp"]), float(want["true_peak_dbtp"]), PEAK_TOL
        ):
            bad.append("%s true peak" % sid)
        if not isinstance(got.get("gain"), (int, float)) or not close(
            float(got["gain"]), float(want["gain"]), GAIN_TOL
        ):
            bad.append("%s gain" % sid)
        if bool(got.get("capped")) != bool(want.get("capped")):
            bad.append("%s capped" % sid)
        if (got.get("notes") or "") != (want.get("notes") or ""):
            bad.append("%s notes" % sid)
        if want.get("capped"):
            if not isinstance(got.get("below_tier_lu"), (int, float)) or not close(
                float(got["below_tier_lu"]), float(want["below_tier_lu"]), LOUDNESS_TOL
            ):
                bad.append("%s below_tier_lu" % sid)
    for line in bad:
        print(line, file=sys.stderr)
    return 1 if bad else 0


def print_table(data: dict) -> None:
    print("sound                           LUFS    peak    gain   played  cap")
    for sid, row in data["sounds"].items():
        played = row["loudness_lufs"] + db(row["gain"])
        cap = ""
        if row.get("capped"):
            cap = "capped %.3f LU under tier" % row["below_tier_lu"]
        print(
            "%-30s %6.2f  %6.2f  %6.3f  %6.2f  %s"
            % (sid, row["loudness_lufs"], row["true_peak_dbtp"], row["gain"], played, cap)
        )
    print(
        "median file %.3f LUFS; kit gain %.6f; typical target %.1f LUFS"
        % (data["median_loudness_lufs"], data["kit_gain"], data["target_typical_lufs"])
    )
    capped = [sid for sid, row in data["sounds"].items() if row.get("capped")]
    if capped:
        print("capped: %s" % ", ".join(capped))
    else:
        print("capped: none")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="exit 1 when levels.json is stale")
    args = ap.parse_args(argv)
    try:
        if args.check:
            return check()
        data = measure_kit()
    except (RuntimeError, OSError, json.JSONDecodeError) as err:
        print(str(err), file=sys.stderr)
        return 1
    write_levels(data)
    print_table(data)
    return 0


if __name__ == "__main__":
    sys.exit(main())
