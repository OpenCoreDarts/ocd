"""The pack seam: five block kinds, one registry, every mode covered."""
import pytest

from trainer.games.registry import modes
from trainer.stats import packs as P
from trainer.stats.packs.blocks import trend_of
from trainer.stats.window import Slices, Unit


def _unit(key, metric_throws=1, ts=1.0):
    return Unit(key=key, mode="count_up", variant=None,
                throws=[{"score": "T20", "ring": "triple", "sector": 20,
                         "round_idx": 1, "voided": False, "context": {},
                         "x_mm": 0.0, "y_mm": 103.0, "captured_ts": ts}] * metric_throws,
                ended_ts=ts, complete=True, metric=60.0)


def _slices(n_cur, n_prev, unit="games"):
    cur = [_unit("c%d" % i, ts=100.0 + i) for i in range(n_cur)]
    prev = [_unit("p%d" % i, ts=1.0 + i) for i in range(n_prev)]
    return Slices(unit=unit, n=max(1, n_cur), current=cur, previous=prev,
                  career=prev + cur,
                  trend_ok=n_cur >= 3 and n_prev >= 3, excluded_incomplete=0)


def test_every_registered_mode_has_a_pack():
    missing = [m for m in modes() if m not in P.PACKS]
    assert missing == [], "modes with no stat pack: %s" % missing


def test_trend_dir_means_better_not_bigger():
    up = trend_of(58.4, 55.3, better="higher")
    assert up is not None
    assert up["dir"] == "up" and up["magnitude"] == pytest.approx(3.1)
    # darts per leg: falling is an improvement
    down = trend_of(25.7, 26.9, better="lower")
    assert down is not None
    assert down["delta"] == pytest.approx(-1.2)
    assert down["dir"] == "up" and down["magnitude"] == pytest.approx(1.2)
    flat = trend_of(10.0, 10.0)
    assert flat is not None
    assert flat["dir"] == "flat"


def test_trend_is_none_when_either_side_is_missing():
    assert trend_of(None, 5.0) is None
    assert trend_of(5.0, None) is None


def test_generic_pack_emits_only_known_block_kinds():
    secs = P.generic_pack(_slices(4, 4), {"metric_kind": "higher_better"})
    kinds = {b["kind"] for s in secs for b in s["blocks"]}
    assert kinds <= P.BLOCK_KINDS


def test_every_pack_survives_an_empty_window():
    for mode, pack in P.PACKS.items():
        secs = pack(_slices(0, 0), {"metric_kind": "higher_better", "mode": mode})
        assert isinstance(secs, list), mode
        for s in secs:
            for b in s["blocks"]:
                assert b["kind"] in P.BLOCK_KINDS, (mode, b["kind"])


def test_every_pack_survives_a_single_unit_window():
    for mode, pack in P.PACKS.items():
        secs = pack(_slices(1, 0), {"metric_kind": "higher_better", "mode": mode})
        for s in secs:
            for b in s["blocks"]:
                assert b["kind"] in P.BLOCK_KINDS, (mode, b["kind"])
                if b["kind"] == "tiles":
                    # a one-unit window is below the trend floor: no arrows
                    assert all(i.get("trend") is None for i in b["items"]), mode
