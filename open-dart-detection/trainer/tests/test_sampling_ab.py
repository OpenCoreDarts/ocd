"""Opt-in rig-local A/B over the motion SAMPLING CADENCE (15 Hz effective vs every frame).

Endpoint is deliberately narrow: **did the player have to press
"+ add dart" or "Detect now"**. Not accuracy, not score — strictly missed darts. Nothing else this
A/B produces is a claim.

Arms swap at GAME boundaries, not inside a visit. Two reasons, and the second is the technical one:
a visit is the unit the failure mode lives in (a dart landing beside its neighbour), and when the
sampling period changes the next motion reading diffs against a frame captured at the OLD interval
— one transitional sample belonging to neither arm. At a game boundary that lands on an idle board;
mid-visit it could land on a dart.

Blocks are PERMUTED, not alternated. Strict alternation ties the arm to slot
position, which invites confounds and voids the permutation verdict (exact only if arm labels are
exchangeable). Arms are balanced within every consecutive PAIR of blocks; the order inside a pair
is drawn from a seeded hash.
"""
import json

from trainer.sampling_ab import SamplingAB


def _ab(tmp_path, **kw):
    kw.setdefault("enabled", True)
    return SamplingAB(str(tmp_path), games_per_block=kw.pop("games_per_block", 10), **kw)


def test_arm_is_stable_within_a_block(tmp_path):
    ab = _ab(tmp_path)
    arms = [ab.on_game_start()["arm"] for _ in range(10)]
    assert len(set(arms)) == 1, "the arm must not change inside a block of games"


def test_block_flips_after_games_per_block(tmp_path):
    ab = _ab(tmp_path, games_per_block=3)
    first = [ab.on_game_start()["arm"] for _ in range(3)]
    second = [ab.on_game_start()["arm"] for _ in range(3)]
    assert first[0] != second[0], "consecutive blocks in a pair must differ"


def test_arms_are_balanced_within_every_pair_of_blocks(tmp_path):
    # The whole point of pairing: no matter how the seed falls, each pair contributes exactly one
    # block per arm, so a window cut at any pair boundary is balanced by construction.
    ab = _ab(tmp_path, games_per_block=2)
    seen = []
    for _ in range(40):
        seen.append(ab.on_game_start()["arm"])
    blocks = [seen[i] for i in range(0, len(seen), 2)]        # one label per block
    for i in range(0, len(blocks), 2):
        assert set(blocks[i:i + 2]) == {"a", "b"}, "each PAIR must hold one of each arm"


def test_not_strict_alternation(tmp_path):
    # If the order within pairs were fixed, block index alone would predict the arm — the exact
    # thing block permutation forbids. Across many pairs both orderings must appear.
    ab = _ab(tmp_path, games_per_block=1, seed="rig-under-test")
    blocks = [ab.on_game_start()["arm"] for _ in range(60)]
    pairs = {tuple(blocks[i:i + 2]) for i in range(0, len(blocks) - 1, 2)}
    assert pairs == {("a", "b"), ("b", "a")}, "both within-pair orders must occur"


def test_state_survives_a_restart(tmp_path):
    # A months-long window spans many restarts; the block counter must not reset to 0 each time or
    # the rig re-runs block 0 forever and the arms stop being balanced.
    ab = _ab(tmp_path, games_per_block=3)
    ab.on_game_start()
    ab.on_game_start()
    reborn = _ab(tmp_path, games_per_block=3)
    assert reborn.on_game_start()["block"] == 0, "still inside block 0 after a restart"
    assert reborn.on_game_start()["block"] == 1, "and the counter carries on"


def test_applies_the_period_to_the_monitor(tmp_path):
    class M:
        motion_period = 1.0 / 20.0
        motion_sample_period = 1.0 / 20.0
    m = M()
    ab = _ab(tmp_path, games_per_block=1, monitor=m)
    seen = set()
    for _ in range(6):
        info = ab.on_game_start()
        seen.add(m.motion_sample_period)
        # arm "b" is every-frame (0.0); arm "a" is the shipped gate
        assert m.motion_sample_period == (0.0 if info["arm"] == "b" else m.motion_period)
    assert seen == {0.0, 1.0 / 20.0}, "both arms must actually reach the monitor"


def test_disabled_by_default_touches_nothing(tmp_path):
    class M:
        motion_period = 1.0 / 20.0
        motion_sample_period = 1.0 / 20.0
    m = M()
    ab = SamplingAB(str(tmp_path), games_per_block=10, monitor=m)
    assert ab.on_game_start() is None
    assert m.motion_sample_period == 1.0 / 20.0


def test_records_what_it_did(tmp_path):
    ab = _ab(tmp_path, games_per_block=2)
    info = ab.on_game_start()
    assert set(info) >= {"arm", "block", "sample_hz", "games_per_block", "seed"}
    # the state file is the audit trail for a window that outlives many debs
    state = json.load(open(tmp_path / "sampling_ab.json"))
    assert state["games"] == 1


def test_evidence_dual_write_and_harvest_survive_restart(tmp_path):
    """Verdict lines must land on SD, not only /dev/shm — a reboot clears the ramdisk."""
    ab = _ab(tmp_path)
    ab.append_evidence({"ts": 1.0, "type": "sampling_ab_arm", "arm": "a", "block": 0})
    ab.append_evidence({"ts": 2.0, "type": "commit", "score": "T20"})
    ab.append_evidence({"ts": 3.0, "type": "noise", "x": 1})   # not a verdict type
    path = tmp_path / "sampling_ab" / "events.jsonl"
    rows = [json.loads(l) for l in path.read_text().splitlines()]
    assert [r["type"] for r in rows] == ["sampling_ab_arm", "commit"]

    # harvest from a "ramdisk" session log, dedup already-present lines
    ram = tmp_path / "shm"
    ram.mkdir()
    (ram / "events-session-x.jsonl").write_text(
        json.dumps({"ts": 1.0, "type": "sampling_ab_arm", "arm": "a", "block": 0}) + "\n"
        + json.dumps({"ts": 4.0, "type": "detect_forced"}) + "\n"
        + json.dumps({"ts": 5.0, "type": "review_add"}) + "\n"
    )
    n = ab.harvest(str(ram))
    assert n == 2
    assert ab.harvest(str(ram)) == 0, "second harvest must be a no-op"
    types = [json.loads(l)["type"] for l in path.read_text().splitlines()]
    assert types == ["sampling_ab_arm", "commit", "detect_forced", "review_add"]


def test_disabled_skips_evidence_writes(tmp_path):
    ab = SamplingAB(str(tmp_path), enabled=False)
    ab.append_evidence({"ts": 1.0, "type": "commit"})
    assert not (tmp_path / "sampling_ab" / "events.jsonl").exists()
