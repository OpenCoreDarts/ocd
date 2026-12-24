"""Colour-boundary check: correct H flips sector colours; half-sector-wrong H does not."""
import math
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from calibration.board_model import TRIPLE_INNER_MM, TRIPLE_OUTER_MM
from calibration.wire_color_check import (
    check_homography_colors,
    solve_and_check,
)

BOARDS = Path(__file__).resolve().parents[1] / "testdata" / "boards"
_R_TRIPLE = 0.5 * (TRIPLE_INNER_MM + TRIPLE_OUTER_MM)


def _setups():
    if not BOARDS.is_dir():
        return []
    return sorted(d for d in BOARDS.iterdir() if d.is_dir() and not d.name.startswith("_")
                  and any(d.glob("cam*.png")))


@pytest.mark.skipif(not _setups(), reason="no board fixtures")
def test_solved_H_beats_half_sector_wrong_phase():
    """The metric must prefer the real solve over a deliberately 9°-rotated H.

    9° is half a sector — wires land in sector centres, so both sides are the same colour.
    If this fails, the colour check is not discriminating and cannot gate a bad phase.
    """
    setup = next(s for s in _setups() if "ann" in s.name) if any(
        "ann" in s.name for s in _setups()) else _setups()[0]
    img = np.asarray(Image.open(setup / "cam0.png").convert("RGB"))
    rep = solve_and_check(img, cam=0)
    assert rep.get("ok"), rep.get("why")
    H = rep["H"]
    # Half-sector rotation in board space — ring crossings collapse when wires
    # leave the metal (headline wire score alone is a weak phase instrument after
    # the blueprint cutover).
    a = math.radians(9.0)
    R = np.array([[math.cos(a), -math.sin(a), 0],
                  [math.sin(a), math.cos(a), 0],
                  [0, 0, 1.0]])
    bad = check_homography_colors(rep["work_image"], R @ H)
    good_ring = float(rep["rings"]["triple_outer"]["mean_score"])
    bad_ring = float(bad["rings"]["triple_outer"]["mean_score"])
    assert good_ring > bad_ring + 0.15, (
        f"good_ring={good_ring:.3f} bad_ring={bad_ring:.3f} — ring metric cannot see a 9° phase error"
    )
    good_flips = int(rep["rings"]["triple_outer"]["flips"])
    bad_flips = int(bad["rings"]["triple_outer"]["flips"])
    assert good_flips >= bad_flips + 5, (
        f"good flips={good_flips} bad flips={bad_flips}"
    )
    # Rings on metal: ring-crossing flips are the product instrument.
    rc = rep.get("ring_crossings") or {}
    for name in ("triple_outer", "double_outer"):
        flips = rc.get(name, {}).get("flips", 0)
        assert flips >= 16, f"{name} ring crossings only {flips}/20"
    assert rep["reproj_mm"] <= 8.0, rep["reproj_mm"]
    assert rep.get("double_source") == "junctions", rep.get("double_source")


@pytest.mark.skipif(not _setups(), reason="no board fixtures")
def test_color_check_runs_on_every_fixture(capsys):
    """Benchmark-style printout: flips / same / score per cam. Not a hard gate on 20/20."""
    rows = []
    for setup in _setups():
        for f in sorted(setup.glob("cam*.png")):
            cam = int(f.stem.replace("cam", ""))
            img = np.asarray(Image.open(f).convert("RGB"))
            rep = solve_and_check(img, cam)
            rows.append((setup.name, cam, rep))

    with capsys.disabled():
        print("\n\n  BLUEPRINT COLOUR GATE — ring crossings are the product instrument")
        print("  (wire headline alone is biased; rings must flip across metal)\n")
        print("  %-26s %-4s %-9s %-14s %-14s %-8s %-10s" % (
            "setup", "cam", "reproj", "ring tri", "ring dbl", "jn", "src"))
        for name, cam, rep in rows:
            if not rep.get("ok"):
                print("  %-26s %-4d %s" % (name, cam, rep.get("why")))
                continue
            rc = rep.get("ring_crossings") or {}
            rt = rc.get("triple_outer") or {}
            rd = rc.get("double_outer") or {}
            print("  %-26s %-4d %-9s %-14s %-14s %-8s %-10s" % (
                name, cam, "%.2fmm" % rep["reproj_mm"],
                "%d/20 same=%d" % (rt.get("flips", 0), rt.get("same", 0)),
                "%d/20 same=%d" % (rd.get("flips", 0), rd.get("same", 0)),
                str(rep.get("n_junctions", "?")),
                str(rep.get("double_source", "?")),
            ))
        print()
        ok = [r for _, _, r in rows if r.get("ok")]
        assert ok, "no cameras solved"
        reprojs = [r["reproj_mm"] for r in ok]
        assert max(reprojs) <= 8.0, f"max reproj {max(reprojs):.2f}"
        for r in ok:
            rc = r.get("ring_crossings") or {}
            for name in ("triple_outer", "double_outer"):
                flips = rc.get(name, {}).get("flips", 0)
                assert flips >= 16, (
                    f"{name} ring crossings {flips}/20 (need ≥16) "
                    f"src={r.get('double_source')}"
                )
            assert r.get("double_source") == "junctions", r.get("double_source")
