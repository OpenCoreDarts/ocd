package org.opendart.board.state

import org.opendart.board.net.ProbeResult

sealed class CardStep {
    /** The trainer the card was standing in for is up: show it. */
    object OpenTrainer : CardStep()

    /** Repaint the card. `mode == null` with `answering == false`: the board did not answer. */
    data class Show(val mode: ProbeResult.Mode?, val answering: Boolean) : CardStep()
}

/**
 * What a look at the board means for a card that is on screen. Never a POST.
 *
 * `standsIn`: the card is up INSTEAD of the trainer page (launch, a trainer that went away) and
 * not because someone asked for it. Only then does a trainer that answers take the screen back —
 * a card opened from the menu, or after choosing Autodarts or Off, stays put.
 */
fun watchCard(answer: ProbeResult, trainerAnswers: Boolean, standsIn: Boolean): CardStep {
    val mode = answer as? ProbeResult.Mode ?: return CardStep.Show(null, answering = false)
    if (standsIn && mode.mode == "trainer" && !mode.starting && trainerAnswers) return CardStep.OpenTrainer
    return CardStep.Show(mode, answering = true)
}
