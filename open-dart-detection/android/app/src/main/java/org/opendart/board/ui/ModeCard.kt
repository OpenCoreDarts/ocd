package org.opendart.board.ui

import org.opendart.board.net.ProbeResult

/**
 * The card's words. The title says which mode the BOARD is in (it used to be the bare mode
 * string, "trainer", right above a button reading "Trainer"); the detail says what is going on,
 * with the mode switch's own reason verbatim; the button of the current mode is marked.
 */
object ModeCard {
    private val NAMES = mapOf("trainer" to "Trainer", "autodarts" to "Autodarts", "off" to "Off")

    fun name(mode: String): String = NAMES[mode] ?: mode

    fun lines(mode: ProbeResult.Mode?, notAnswering: Boolean, failed: String? = null, boardAnswers: Boolean = true): Pair<String, String> {
        val title = when {
            mode == null -> "Board"
            mode.mode == "switching" -> "Board is switching…"
            else -> "Board mode: " + name(mode.mode)
        }
        val detail = listOfNotNull(
            if (!boardAnswers) "the board is not answering" else null,
            if (boardAnswers && mode?.starting == true) "starting…" else null,
            if (boardAnswers && notAnswering) "not answering" else null,
            if (boardAnswers && mode?.mode == "trainer") CAMERA_WORDS[mode.cameras] else null,
            mode?.reason?.takeIf { boardAnswers && it.isNotBlank() },
            failed?.takeIf { it.isNotBlank() && it != mode?.reason },
        ).joinToString(" — ")
        return title to detail
    }

    fun text(mode: ProbeResult.Mode?, notAnswering: Boolean, failed: String? = null, boardAnswers: Boolean = true): String {
        val (title, detail) = lines(mode, notAnswering, failed, boardAnswers)
        return listOf(title, detail).filter { it.isNotBlank() }.joinToString(" ")
    }

    private val CAMERA_WORDS = mapOf("asleep" to "cameras off", "waking" to "cameras starting…")

    /**
     * The cameras button: null (hidden) unless the board is in trainer mode with a trainer that
     * knows camera standby. Names what a tap does; "Cameras: on" also retries a failed start.
     */
    fun camerasButton(mode: ProbeResult.Mode?): String? = when {
        mode?.mode != "trainer" || mode.cameras == null -> null
        mode.cameras == "on" -> "Cameras: off"
        else -> "Cameras: on"
    }

    /** What the cameras button asks for. */
    fun camerasTarget(mode: ProbeResult.Mode?): String = if (mode?.cameras == "on") "asleep" else "on"

    /** "Trainer" / "Trainer (current)". */
    fun button(target: String, mode: ProbeResult.Mode?): String = if (mode?.mode == target) name(target) + " (current)" else name(target)
}
