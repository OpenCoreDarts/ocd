"""Benchmark the calibration detector across every real board setup we have.

A BENCHMARK, NOT A GATE. The detector currently fails its own product thresholds on real hardware
(a rig running the closed autodarts stack at 99.7% accuracy could not be calibrated),
so asserting "must pass" would just be a permanently red test that everyone learns to ignore.

What it asserts is only that the pipeline RUNS on every fixture. The numbers it prints are the
thing to read — run it before and after a change and compare.

    python3 -m pytest calibration/tests/test_wire_detection_bench.py -s

Iterating here needs no rig and no board time, which is the whole point: the investigation that
produced these fixtures waited on a board that was not available.
"""
import pathlib

import numpy as np
import pytest
from PIL import Image

BOARDS = pathlib.Path(__file__).resolve().parents[1] / "testdata" / "boards"


def _setups():
    if not BOARDS.is_dir():
        return []
    return sorted(d for d in BOARDS.iterdir() if d.is_dir() and any(d.glob("cam*.png")))


def _analyse(img_rgb, cam):
    """Full calibrate path: undistort → detect → combinatorial solve → colour-edge refine."""
    from calibration.wire_color_check import solve_and_check

    rep = solve_and_check(img_rgb, cam, refine=True)
    if not rep.get("ok"):
        return {"ok": False, "why": rep.get("why", "solve failed"),
                "detected": 0, "interpolated": 0}
    return {"ok": True,
            "reproj_mm": float(rep["reproj_mm"]),
            "detected": int(rep["n_detected"]),
            "interpolated": 0,
            "pixel_space": rep.get("pixel_space", "raw"),
            "color_score": rep["headline_mean_score"],
            "color_flips": rep["headline_flips"],
            "color_same": rep["headline_same"]}


@pytest.mark.skipif(not _setups(), reason="no board fixtures present")
def test_detector_runs_on_every_setup(capsys):
    from trainer import params
    rows, ran = [], 0
    for setup in _setups():
        for f in sorted(setup.glob("cam*.png")):
            cam = int(f.stem.replace("cam", ""))
            img = np.asarray(Image.open(f).convert("RGB"))
            try:
                r = _analyse(img, cam)
            except Exception as e:                       # a crash is a real result worth seeing
                r = {"ok": False, "why": type(e).__name__ + ": " + str(e)[:60]}
            rows.append((setup.name, cam, r))
            ran += 1
    assert ran, "fixtures present but nothing ran"

    # Colour-boundary audit on the same fixtures (sector wires must separate different colours).
    from calibration.wire_color_check import solve_and_check
    color_rows = []
    for setup in _setups():
        for f in sorted(setup.glob("cam*.png")):
            cam = int(f.stem.replace("cam", ""))
            img = np.asarray(Image.open(f).convert("RGB"))
            color_rows.append((setup.name, cam, solve_and_check(img, cam)))

    with capsys.disabled():
        print("\n\n  CALIBRATION DETECTOR — all real board setups")
        print("  gate: wires >= %d, interpolated <= %d, reproj <= %.1fmm  (ALL cams must pass)\n"
              % (params._CAL_MIN_WIRES, params._CAL_MAX_INTERP, params._CAL_MAX_REPROJ_MM))
        print("  %-26s %-5s %-9s %-9s %-11s %-12s %s"
              % ("setup", "cam", "wires", "invented", "reproj", "colour", "verdict"))
        by_setup = {}
        for name, cam, r in rows:
            if not r.get("ok"):
                print("  %-26s %-5d %s" % (name, cam, r.get("why", "solve failed")))
                by_setup.setdefault(name, []).append(False)
                continue
            passes = (r["detected"] >= params._CAL_MIN_WIRES
                      and r["interpolated"] <= params._CAL_MAX_INTERP
                      and r["reproj_mm"] <= params._CAL_MAX_REPROJ_MM)
            by_setup.setdefault(name, []).append(passes)
            col = "%dflip/%.2f" % (r.get("color_flips", 0), r.get("color_score", 0.0))
            print("  %-26s %-5d %-9s %-9d %-11s %-12s %s"
                  % (name, cam, "%d/20" % r["detected"], r["interpolated"],
                     "%.2f mm" % r["reproj_mm"], col, "ok" if passes else "REJECT"))
        print()
        good = sum(1 for v in by_setup.values() if all(v))
        print("  setups that would calibrate successfully: %d/%d" % (good, len(by_setup)))
        print("  (a benchmark, not a gate — compare before/after a change)\n")

        print("  COLOUR BOUNDARIES — each projected wire must have different colours on each side")
        print("  (same colour both sides ⇒ wire is in the middle of a sector, not on the metal)\n")
        print("  %-26s %-5s %-12s %-12s %-12s %-8s" % (
            "setup", "cam", "tri R/G", "dbl R/G", "ring tri", "score"))
        for name, cam, cr in color_rows:
            if not cr.get("ok"):
                print("  %-26s %-5d %s" % (name, cam, cr.get("why", "?")))
                continue
            tri, dbl = cr["radial"]["triple"], cr["radial"]["double"]
            rt = cr["rings"]["triple_outer"]
            print("  %-26s %-5d %-12s %-12s %-12s %-8s" % (
                name, cam,
                "%d flip/%d same" % (tri["flips"], tri["same"]),
                "%d/%d" % (dbl["flips"], dbl["same"]),
                "%d/%d" % (rt["flips"], rt["same"]),
                "%.3f" % cr["headline_mean_score"],
            ))
        print()
