"""The phantom guard: a dart cannot land without moving.

_reconcile() was added to catch darts too quiet for the motion trigger (real complaint:
"darts get missed, I had to press Detect now"). It fires on any board DIFFERENCE — and then invented
darts nobody threw, because lighting drift, auto-exposure or a stale reference is difference enough.
The model always outputs SOME position, so a phantom is born, takes slot 1, and the player's real
first dart becomes dart 2. Reported the same day, from both rigs.

The discriminator is physical, not statistical:

    a dart cannot land without MOVING. It flies through the frame.
      real dart -> motion transient (48-99 px on the dev rig; 6262 on the second)
      drift -> ~0 frame-to-frame, while board_change vs an older reference creeps up

So: board changed + nothing ever moved => the board did not change, our PICTURE of it went stale.
Re-baseline. Do not invent a dart.

RECONCILE_MIN_PEAK (10) sits far below the motion TRIGGER (40), so a dart too quiet to trigger is
still reconciled — the guard only rejects the case where nothing moved AT ALL.
"""

from trainer.params import RECONCILE_MIN_PEAK, RECONCILE_QUIET_PX, _THROW_THRESH


def test_the_guard_sits_BELOW_the_motion_trigger():
    """If the guard were at or above the trigger, it would reject exactly the darts the reconcile net
    exists to catch — the quiet ones — and the net would be pointless."""
    assert RECONCILE_MIN_PEAK < RECONCILE_QUIET_PX, (
        "the phantom guard (%d) is not below the motion trigger (%d): a dart too quiet to trigger "
        "would now ALSO be rejected by the guard, which defeats the whole reconcile net"
        % (RECONCILE_MIN_PEAK, RECONCILE_QUIET_PX))
    assert RECONCILE_MIN_PEAK > 0, "a guard of 0 rejects nothing — drift would still invent darts"


def test_the_observed_numbers_fall_on_the_right_side_of_it():
    """Sanity-check the threshold against what both rigs actually produced, rather than a guess.

    Measured on both rigs:
      dev rig, real darts: motion peaks 48-99 px (barely over the 40 trigger — hence the net)
      2nd rig, real throw: peak 6262 px
      2nd rig, drift: motion 0, every one of 28 reconciles in 120s
    """
    real_dart_peaks = [48, 99, 6262]
    drift_peaks = [0, 0, 0]

    for p in real_dart_peaks:
        assert p >= RECONCILE_MIN_PEAK, "a REAL dart (peak %d) would be rejected as a phantom" % p
    for p in drift_peaks:
        assert p < RECONCILE_MIN_PEAK, "drift (peak %d) would still invent a phantom dart" % p


def test_a_quiet_dart_still_survives_the_guard():
    """The whole point of the reconcile net: a dart that never crosses the motion TRIGGER must still
    be caught. It moved (it is a dart), it just moved quietly."""
    quiet_dart_peak = 25            # under the 40 trigger -> the motion path never fires
    assert quiet_dart_peak < RECONCILE_QUIET_PX, "not actually a quiet dart for this test"
    assert quiet_dart_peak >= RECONCILE_MIN_PEAK, (
        "a quiet dart (peak %d) is rejected by the phantom guard — the reconcile net would be dead "
        "and we would be back to the missed darts it was written to fix" % quiet_dart_peak)


def test_board_change_threshold_is_unchanged():
    """The guard is an ADDITIONAL condition. It must not have loosened the board-change bar, or we
    would trade phantoms for false takeouts."""
    assert _THROW_THRESH == 35
