package org.opendart.board.state

import org.opendart.board.net.ModePost
import org.opendart.board.net.PiApi
import org.opendart.board.net.PowerWords
import org.opendart.board.net.ProbeResult

sealed class SwitchState {
    object Idle : SwitchState()
    data class Posting(val target: String) : SwitchState()
    data class Waiting(val target: String, val since: Long, val reason: String?) : SwitchState()
    data class Ready(val target: String) : SwitchState()
    data class Failed(val reason: String) : SwitchState()

    /** The board asked for an admin PIN (or said the last one was wrong). [message] is the sentence to show. */
    data class NeedsPin(val target: String, val message: String) : SwitchState()
}

/**
 * One POST per press. Ready for trainer is `mode == "trainer" && !starting` — a slow camera
 * (`healthy == false`) still counts. `observe` never posts.
 */
class ModeSwitch(private val api: PiApi, private val host: String, private val clock: () -> Long, private val graceMs: Long = 90_000) {
    var state: SwitchState = SwitchState.Idle
        private set

    /** True once this card has posted, until the switch settles. Observe-waiting does not set it. */
    private var posted = false

    fun observe(): SwitchState {
        val mode = api.mode(host) as? ProbeResult.Mode
        state = when {
            mode == null -> SwitchState.Idle
            mode.starting || mode.mode == "switching" -> SwitchState.Waiting(mode.mode, clock(), mode.reason)
            else -> SwitchState.Idle
        }
        posted = false
        return state
    }

    fun press(target: String, pin: String? = null): SwitchState {
        if (posted && (state is SwitchState.Posting || state is SwitchState.Waiting)) return state
        state = SwitchState.Posting(target)
        posted = true
        state = when (val post = api.postMode(host, target, pin = pin)) {
            is ModePost.Busy -> SwitchState.Waiting(target, clock(), post.mode.reason)
            is ModePost.Failed -> {
                posted = false
                SwitchState.Failed(post.detail)
            }
            is ModePost.Ok -> reduce(target, post.mode)
            is ModePost.NeedsAdmin -> {
                posted = false
                SwitchState.NeedsPin(target, PowerWords.SWITCH)
            }
            is ModePost.WrongPin -> {
                posted = false
                SwitchState.NeedsPin(target, PowerWords.WRONG)
            }
            is ModePost.Wait -> {
                posted = false
                SwitchState.Failed(post.detail)
            }
        }
        return state
    }

    fun poll(): SwitchState {
        val waiting = state as? SwitchState.Waiting ?: return state
        val mode = api.mode(host) as? ProbeResult.Mode
        if (mode != null && isReady(waiting.target, mode)) {
            posted = false
            state = SwitchState.Ready(waiting.target)
            return state
        }
        val elapsed = clock() - waiting.since
        if (elapsed >= graceMs) {
            posted = false
            state = SwitchState.Failed(mode?.reason ?: waiting.reason ?: GRACE)
            return state
        }
        if (mode != null) {
            state = SwitchState.Waiting(waiting.target, waiting.since, mode.reason ?: waiting.reason)
        }
        return state
    }

    private fun reduce(target: String, mode: ProbeResult.Mode): SwitchState {
        if (isReady(target, mode)) {
            posted = false
            return SwitchState.Ready(target)
        }
        return SwitchState.Waiting(target, clock(), mode.reason)
    }

    private fun isReady(target: String, mode: ProbeResult.Mode): Boolean = if (target == "trainer") {
        mode.mode == "trainer" && !mode.starting
    } else {
        mode.mode == target
    }

    private companion object {
        const val GRACE = "the board did not come up in 90 s"
    }
}
