package org.opendart.board.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.opendart.board.net.ProbeResult

/** Camera standby on the mode card. */
class ModeCardTest {
    private fun trainer(cameras: String?) = ProbeResult.Mode("trainer", true, false, null, cameras)

    @Test fun the_cameras_button_names_what_a_tap_does_and_shows_only_in_trainer_mode() {
        assertEquals("Cameras: off", ModeCard.camerasButton(trainer("on")))
        assertEquals("Cameras: on", ModeCard.camerasButton(trainer("asleep")))
        assertEquals("Cameras: on", ModeCard.camerasButton(trainer("failed")))
        assertNull("an older trainer gets no button", ModeCard.camerasButton(trainer(null)))
        assertNull(ModeCard.camerasButton(ProbeResult.Mode("autodarts", true, false, null, "on")))
        assertNull(ModeCard.camerasButton(null))
        assertEquals("asleep", ModeCard.camerasTarget(trainer("on")))
        assertEquals("on", ModeCard.camerasTarget(trainer("asleep")))
    }

    @Test fun the_card_says_cameras_off_or_starting_calmly() {
        assertTrue(ModeCard.text(trainer("asleep"), false).contains("cameras off"))
        assertTrue(ModeCard.text(trainer("waking"), false).contains("cameras starting"))
        assertEquals("Board mode: Trainer", ModeCard.text(trainer("on"), false))
    }
}
