"""Shadow reconcile — measure, per visit, what a visit-end whole-board pass WOULD recover, without
touching what the live pipeline does and without running the model on a dirty board.

Purely counts new-dart transitions in the retained settled-state chain via board_change (MAX over
cams), and reconciles those counts against the live-emitted count and the human-confirmed board:

  n_transitions   how many times a new dart appeared between consecutive settled states
  n_recoverable   transitions the live path did NOT emit  -> misses the reconcile could recover
  phantom_risk    transitions BEYOND the human-confirmed dart count -> would-be invented darts

The bug-2 guard is structural: there is no propose() here, and every board_change compares two CLEAN
consecutive states (single-dart deltas), never the dirty multi-dart final board.
"""
from trainer.monitor import board_change


def shadow_outcome(states, empty_ref, n_live, n_confirmed, throw_thresh=35):
    # Walk empty_ref -> state0 -> state1 -> ...; a transition is a step whose board_change clears the
    # "a dart landed" threshold (same _THROW_THRESH scale the live gate uses).
    prev = empty_ref
    n_transitions = 0
    for s in states:
        if board_change(s, prev) >= throw_thresh:
            n_transitions += 1
        prev = s
    n_recoverable = max(0, n_transitions - int(n_live))
    phantom_risk = max(0, n_transitions - int(n_confirmed))
    return {"n_live": int(n_live), "n_confirmed": int(n_confirmed),
            "n_transitions": n_transitions, "n_recoverable": n_recoverable,
            "phantom_risk": phantom_risk}
