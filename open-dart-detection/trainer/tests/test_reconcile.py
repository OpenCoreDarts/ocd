"""The SHADOW reconcile measures, per visit, whether the settled-state chain could recover the darts
the live path missed — and whether it would over-count (phantom risk) — WITHOUT running the model on
the dirty final board (the bug-2 trap). It is pure board_change counting over clean consecutive states.
"""
import cv2
import numpy as np

from trainer.reconcile import shadow_outcome

H, W = 720, 1280


def _blank():
    return {c: np.zeros((H, W, 3), np.uint8) for c in (0, 1, 2)}


def _with_darts(n):
    """A board state with n dart-like blobs (each a bright rectangle at a distinct spot)."""
    f = _blank()
    spots = [(200, 300), (600, 300), (1000, 300)]
    for c in (0, 1, 2):
        for i in range(n):
            x, y = spots[i]
            cv2.rectangle(f[c], (x, y), (x + 40, y + 120), (255, 255, 255), -1)
    return f


def test_three_darts_three_transitions():
    empty = _blank()
    states = [_with_darts(1), _with_darts(2), _with_darts(3)]     # d1, d1+d2, d1+d2+d3
    out = shadow_outcome(states, empty, n_live=3, n_confirmed=3)
    assert out["n_transitions"] == 3                              # a new dart at each step
    assert out["n_recoverable"] == 0                             # live caught all 3
    assert out["phantom_risk"] == 0


def test_live_missed_one_reconcile_recovers_it():
    empty = _blank()
    states = [_with_darts(1), _with_darts(2), _with_darts(3)]     # the board really got 3 darts
    out = shadow_outcome(states, empty, n_live=2, n_confirmed=3)  # live only fired twice
    assert out["n_transitions"] == 3
    assert out["n_recoverable"] == 1                             # the chain shows the 3rd -> recoverable
    assert out["phantom_risk"] == 0


def test_phantom_risk_when_more_transitions_than_confirmed():
    empty = _blank()
    # 3 transitions in the chain, but the human confirmed only 2 real darts -> 1 is a phantom risk
    states = [_with_darts(1), _with_darts(2), _with_darts(3)]
    out = shadow_outcome(states, empty, n_live=2, n_confirmed=2)
    assert out["n_transitions"] == 3
    assert out["phantom_risk"] == 1


def test_no_states_is_empty_outcome():
    out = shadow_outcome([], _blank(), n_live=0, n_confirmed=0)
    assert out["n_transitions"] == 0 and out["n_recoverable"] == 0 and out["phantom_risk"] == 0
