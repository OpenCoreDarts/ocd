"""The arithmetic of the space report. The browser half is exercised by running the script;
these pin the parts a layout decision rests on."""
from design.space_report import budget, legibility, rows_from_blocks


def _b(label, x, y, w, h, need):
    return {"id": label, "label": label, "kind": "small", "x": x, "y": y, "w": w, "h": h, "need": need}


def test_side_by_side_blocks_are_one_row_and_share_the_largest_need():
    rows = rows_from_blocks([_b("slots", 0, 0, 300, 200, 90), _b("status", 310, 0, 300, 200, 120),
                             _b("confirm", 0, 210, 610, 100, 92)])
    assert [r["label"] for r in rows] == ["slots · status", "confirm"]
    assert rows[0]["has"] == 200 and rows[0]["need"] == 120 and rows[0]["slack"] == 80
    assert rows[1]["slack"] == 8


def test_stacked_blocks_stay_separate_rows():
    rows = rows_from_blocks([_b("a", 0, 0, 100, 50, 46), _b("b", 0, 58, 100, 50, 46)])
    assert len(rows) == 2


def test_budget_keeps_cut_off_content_apart_as_debt():
    rows = rows_from_blocks([_b("status", 0, 0, 100, 60, 100), _b("slots", 0, 70, 100, 170, 90)])
    assert budget(rows) == {"free": 80, "debt": 40, "net": 40}


def test_legibility_bands_from_the_oche():
    # 2370 mm: comfortable from 11.85 mm capital height, readable from 5.9 mm
    assert legibility(100, 5.88)["from_oche"] == "comfortable"     # 11.9 mm
    assert legibility(56, 5.88)["from_oche"] == "readable"         # 6.7 mm
    assert legibility(20, 5.88)["from_oche"] == "too small"        # 2.4 mm
