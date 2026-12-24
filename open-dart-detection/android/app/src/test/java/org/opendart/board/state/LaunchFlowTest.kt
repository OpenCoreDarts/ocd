package org.opendart.board.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.opendart.board.net.ProbeResult

class LaunchFlowTest {
    private val pi = RememberedPi("192.168.0.10", 0, true, true, "Dart Room")

    @Test fun trainer_mode_with_a_live_trainer_lands_on_the_trainer_page() = assertEquals(
        Landing.TrainerPage,
        decideLaunch(pi, true, ProbeResult.Mode("trainer", true, false, null), true),
    )

    @Test fun any_other_mode_lands_on_the_mode_card_and_never_posts() {
        assertTrue(decideLaunch(pi, true, ProbeResult.Mode("autodarts", true, false, null), false) is Landing.ModeCard)
        assertTrue(
            decideLaunch(
                pi,
                true,
                ProbeResult.Mode("trainer", false, true, "detector starting or not responding"),
                false,
            ) is Landing.ModeCard,
        )
        assertTrue(decideLaunch(pi, true, ProbeResult.Mode("switching", false, false, null), false) is Landing.ModeCard)
    }

    @Test fun no_answer_from_the_remembered_pi_is_unreachable_not_a_rescan() =
        assertEquals(Landing.Unreachable("192.168.0.10"), decideLaunch(pi, true, ProbeResult.None, false))

    @Test fun nothing_remembered_needs_a_scan_and_no_wifi_says_so() {
        assertEquals(Landing.NeedScan, decideLaunch(null, true, ProbeResult.None, false))
        assertEquals(Landing.NotOnWifi, decideLaunch(pi, false, ProbeResult.None, false))
    }
}
