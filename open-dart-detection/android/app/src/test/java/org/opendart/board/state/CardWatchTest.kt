package org.opendart.board.state

import org.junit.Assert.assertEquals
import org.junit.Test
import org.opendart.board.net.ProbeResult

class CardWatchTest {
    private val ready = ProbeResult.Mode("trainer", true, false, null)
    private val notUp = ProbeResult.Mode("trainer", false, false, "detector starting or not responding")

    @Test fun a_trainer_that_came_up_opens_the_trainer_page_when_the_card_stands_in_for_it() =
        assertEquals(CardStep.OpenTrainer, watchCard(ready, trainerAnswers = true, standsIn = true))

    @Test fun a_card_the_user_asked_for_stays_a_card_even_with_a_healthy_trainer() =
        assertEquals(CardStep.Show(ready, answering = true), watchCard(ready, trainerAnswers = true, standsIn = false))

    @Test fun a_trainer_that_is_not_answering_yet_is_shown_as_such() {
        assertEquals(CardStep.Show(notUp, answering = true), watchCard(notUp, trainerAnswers = false, standsIn = true))
        // the mode switch says trainer and not starting, but the page itself does not answer: still the card
        assertEquals(CardStep.Show(ready, answering = true), watchCard(ready, trainerAnswers = false, standsIn = true))
        val starting = ProbeResult.Mode("trainer", false, true, "detector starting or not responding")
        assertEquals(CardStep.Show(starting, answering = true), watchCard(starting, trainerAnswers = true, standsIn = true))
    }

    @Test fun other_modes_are_shown_and_never_open_anything() {
        for (m in listOf("autodarts", "off", "switching")) {
            val mode = ProbeResult.Mode(m, m != "switching", false, null)
            assertEquals(CardStep.Show(mode, answering = true), watchCard(mode, trainerAnswers = false, standsIn = true))
        }
    }

    @Test fun a_board_that_does_not_answer_keeps_the_card_and_says_so() =
        assertEquals(CardStep.Show(null, answering = false), watchCard(ProbeResult.None, trainerAnswers = false, standsIn = true))
}
