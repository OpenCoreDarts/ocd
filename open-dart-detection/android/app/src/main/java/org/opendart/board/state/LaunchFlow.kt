package org.opendart.board.state

import org.opendart.board.net.ProbeResult

sealed class Landing {
    object TrainerPage : Landing()
    data class ModeCard(val mode: ProbeResult.Mode?) : Landing()
    data class Unreachable(val host: String) : Landing()
    object NeedScan : Landing()
    object NotOnWifi : Landing()
}

/**
 * No POST happens here. Trainer page only when the board is already `trainer`, not starting,
 * and the trainer page answers. Every other answer is the mode card.
 */
fun decideLaunch(remembered: RememberedPi?, onWifi: Boolean, modeAnswer: ProbeResult?, trainerAnswers: Boolean): Landing {
    if (!onWifi) return Landing.NotOnWifi
    if (remembered == null) return Landing.NeedScan
    val mode = modeAnswer as? ProbeResult.Mode
        ?: return Landing.Unreachable(remembered.host)
    if (mode.mode == "trainer" && !mode.starting && trainerAnswers) return Landing.TrainerPage
    return Landing.ModeCard(mode)
}
