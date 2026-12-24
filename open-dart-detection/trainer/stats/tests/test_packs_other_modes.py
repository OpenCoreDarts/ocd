"""Cricket and Count-Up packs — the seam proving itself outside 501."""
from trainer.stats.packs.count_up import count_up_pack
from trainer.stats.packs.cricket import cricket_pack, marks_of
from trainer.stats.window import Slices, Unit


def _d(score, ring, sector, rnd=1):
    return {"score": score, "ring": ring, "sector": sector, "round_idx": rnd,
            "voided": False, "bounce": False, "context": {},
            "x_mm": 0.0, "y_mm": 103.0, "captured_ts": 1.0}


def _game(key, darts, mode, ts=1.0):
    return Unit(key=key, mode=mode, variant=None, throws=darts, ended_ts=ts, complete=True)


def _sl(cur, prev=()):
    prev = list(prev)
    return Slices(unit="games", n=max(1, len(cur)), current=cur, previous=prev,
                  career=prev + cur, trend_ok=len(cur) >= 3 and len(prev) >= 3,
                  excluded_incomplete=0)


def test_marks_of_scores_the_multipliers_and_both_bulls():
    assert marks_of(_d("T20", "triple", 20)) == 3
    assert marks_of(_d("D20", "double", 20)) == 2
    assert marks_of(_d("S20", "single", 20)) == 1
    assert marks_of(_d("BULL", "bull", None)) == 2
    assert marks_of(_d("25", "25", None)) == 1
    assert marks_of(_d("S3", "single", 3)) == 0        # not a cricket number


def test_cricket_mpr_is_marks_over_visits():
    darts = [_d("T20", "triple", 20, rnd=1), _d("S19", "single", 19, rnd=1),
             _d("S3", "single", 3, rnd=1),
             _d("T17", "triple", 17, rnd=2), _d("S3", "single", 3, rnd=2),
             _d("S3", "single", 3, rnd=2)]
    secs = cricket_pack(_sl([_game("g", darts, "cricket")]), {})
    mpr = next(i for s in secs if s["key"] == "summary"
               for b in s["blocks"] if b["kind"] == "tiles"
               for i in b["items"] if i["label"] == "MPR")
    assert mpr["value"] == 3.5                       # (3+1) + 3 marks over 2 visits


def test_cricket_per_number_table_is_ordered_20_down_to_15_then_bull():
    darts = [_d("T20", "triple", 20), _d("S15", "single", 15), _d("BULL", "bull", None)]
    tbl = next(b for s in cricket_pack(_sl([_game("g", darts, "cricket")]), {})
               for b in s["blocks"] if b["kind"] == "table")
    assert [r[0] for r in tbl["rows"]] == ["20", "19", "18", "17", "16", "15", "Bull"]
    assert tbl["rows"][0][1] == 3 and tbl["rows"][-1][1] == 2


def test_count_up_reports_the_mean_round_score():
    darts = [_d("T20", "triple", 20, rnd=1), _d("T20", "triple", 20, rnd=1),
             _d("T20", "triple", 20, rnd=1),
             _d("S20", "single", 20, rnd=2), _d("S20", "single", 20, rnd=2),
             _d("S20", "single", 20, rnd=2)]
    secs = count_up_pack(_sl([_game("g", darts, "count_up")]), {})
    per = next(i for s in secs if s["key"] == "summary"
               for b in s["blocks"] if b["kind"] == "tiles"
               for i in b["items"] if i["label"] == "Per round")
    assert per["value"] == 120.0                     # (180 + 60) / 2


def test_both_packs_survive_an_empty_window():
    for pack in (cricket_pack, count_up_pack):
        secs = pack(_sl([]), {})
        assert isinstance(secs, list) and secs


# --- Count-Up's treble tile reads the player's own scoring treble  -------

def _landed_group(n, number, seed, sigma=15):
    import random
    from calibration.board_model import score_at
    from trainer.stats.scoring_aim import treble_centre
    rnd = random.Random(seed)
    cx, cy = treble_centre(number)
    out = []
    for i in range(n):
        x, y = cx + rnd.gauss(0, sigma), cy + rnd.gauss(0, sigma)
        label = score_at(x, y)
        ring = {"T": "triple", "D": "double", "S": "single"}.get(label[0], "miss")
        sector = int(label[1:]) if ring != "miss" and label[1:].isdigit() else None
        out.append({**_d(label, ring, sector, rnd=1 + i // 3), "x_mm": x, "y_mm": y})
    return out


def _treble_tile(secs):
    return next(i for s in secs if s["key"] == "summary"
                for b in s["blocks"] if b["kind"] == "tiles"
                for i in b["items"] if i["label"].startswith("Treble"))


def test_count_up_names_the_treble_the_darts_were_thrown_at():
    secs = count_up_pack(_sl([_game("g", _landed_group(60, 19, seed=1), "count_up")]), {})
    t = _treble_tile(secs)
    assert t["label"] == "Treble 19" and t["value"] is not None


def test_count_up_says_when_the_aim_is_not_clear_and_shows_no_rate():
    secs = count_up_pack(_sl([_game("g", _landed_group(9, 20, seed=2), "count_up")]), {})
    t = _treble_tile(secs)
    assert t["label"] == "Treble" and t["value"] is None and "aim not clear" in t["sub"]


def test_count_up_never_trends_across_two_different_trebles():
    prev = [_game("p%d" % i, _landed_group(80, 20, seed=10 + i), "count_up", ts=float(i))
            for i in range(4)]
    cur = [_game("c%d" % i, _landed_group(40, 19, seed=20 + i), "count_up", ts=10.0 + i)
           for i in range(3)]
    t = _treble_tile(count_up_pack(_sl(cur, prev), {}))
    # the window before threw at T20 only: no T19 trend; the career reads T20 and T19, so the
    # T19 rate has a career figure of its own
    assert t["label"] == "Treble 19" and t["trend"] is None and t["career"] is not None


def test_count_up_gives_each_home_treble_its_own_tile():
    darts = _landed_group(40, 20, seed=30) + _landed_group(20, 19, seed=31)
    secs = count_up_pack(_sl([_game("g", darts, "count_up")]), {})
    labels = [i["label"] for s in secs if s["key"] == "summary"
              for b in s["blocks"] if b["kind"] == "tiles" for i in b["items"]]
    assert "Treble 20" in labels and "Treble 19" in labels
