"""The 3-block session: warm-up, focus, match — three
distinct games that exist, built from the focus the practice tile already chose. No fatigue cue."""
from trainer.stats import practice as P
from trainer.stats.diagnosis import double_drill
from trainer.stats.store import StatsStore
from trainer.stats.tests.test_practice import NOW, DAY, _game


def _modes(plan):
    return [b["mode"] for b in plan]


def test_every_plan_has_three_distinct_blocks_with_the_drill_shape():
    for focus in (None, {"drill": None}, {"drill": double_drill("D12")},
                  {"drill": {"mode": "treble20", "label": "Practise treble 19", "config": {"target": 19}}},
                  {"drill": {"mode": "x01", "label": "Play 501", "config": {"start": 501}}},
                  {"drill": {"mode": "count_up", "label": "Play Count-Up", "config": {}}},
                  {"drill": {"mode": "finishing50", "label": "Finishing 50", "config": {}}},
                  {"drill": {"mode": "group_builder", "label": "Group Builder", "config": {}}}):
        plan = P.session_plan(focus)
        assert [b["key"] for b in plan] == ["warmup", "focus", "match"]
        assert [b["title"] for b in plan] == ["Warm-up", "Focus", "Match"]
        assert len(set(_modes(plan))) == 3, (focus, plan)
        for b in plan:
            assert set(b) == {"key", "title", "mode", "label", "config"} and b["label"]


def test_the_focus_is_the_tiles_drill_and_without_one_bobs_27():
    assert P.session_plan({"drill": double_drill("D12")})[1] == {
        "key": "focus", "title": "Focus", "mode": "checkout_routes", "label": "Practise D12",
        "config": {"routes": "D12,D12,D12", "rounds": 10}}
    assert P.session_plan(None)[1]["mode"] == "bobs_27"
    assert P.session_plan({"line": "x", "drill": None})[1]["label"] == "Bob's 27"


def test_finishing_work_is_matched_by_finishing_50_and_anything_else_by_501():
    assert _modes(P.session_plan({"drill": double_drill("D8")})) == ["group_builder", "checkout_routes", "finishing50"]
    assert _modes(P.session_plan({"drill": {"mode": "checkout", "label": "Checkout 121"}}))[2] == "finishing50"
    assert _modes(P.session_plan({"drill": {"mode": "finishing50", "label": "Finishing 50"}}))[2] == "x01"
    assert _modes(P.session_plan({"drill": {"mode": "x01", "label": "Play 501", "config": {"start": 501}}}))[2] == "finishing50"
    m = P.session_plan({"drill": {"mode": "bobs_27", "label": "Play Bob's 27"}})[2]
    assert m == {"key": "match", "title": "Match", "mode": "x01", "label": "501",
                 "config": {"start": 501, "double_out": True}}


def test_the_warm_up_is_group_builder_on_the_coachs_treble_or_count_up_when_the_focus_is_group_builder():
    t19 = {"drill": {"mode": "treble20", "label": "Practise treble 19", "config": {"target": 19}}}
    assert P.session_plan(t19)[0]["config"] == {"target": 19}
    assert P.session_plan({"drill": {"mode": "treble20", "label": "Practise treble 20", "config": {}}})[0]["config"] == {}
    gb = P.session_plan({"drill": {"mode": "group_builder", "label": "Group Builder", "config": {}}})
    assert gb[0]["mode"] == "count_up"
    gb19 = P.session_plan({"drill": {"mode": "group_builder", "label": "GB 19", "config": {"target": 19}}})
    assert gb19[0]["mode"] == "count_up"                     # the warm-up would be that very game


def test_the_practice_answer_carries_the_plan_from_its_own_focus(tmp_path):
    P._cache.clear()
    s = StatsStore(str(tmp_path))
    assert P.practice_block(s, "", now=NOW) is None             # the unnamed player: no tile, no plan
    _game(s, "g1", "count_up", NOW - DAY)
    blk = P.practice_block(s, "ann", now=NOW)
    assert blk is not None and blk["focus"]["drill"]["mode"] == "bobs_27"       # doubles untouched
    assert _modes(blk["session_plan"]) == ["group_builder", "bobs_27", "x01"]
