package org.opendart.board.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.opendart.board.net.ModePost
import org.opendart.board.net.PiApi
import org.opendart.board.net.PowerWords
import org.opendart.board.net.ProbeResult

class ModeSwitchTest {
    @Test fun press_posts_once_then_waits_until_the_trainer_is_up() {
        val api = FakeApi()
        var now = 1_000L
        val sw = ModeSwitch(api, "192.168.0.10", { now })
        val seen = mutableListOf<SwitchState>()
        api.postResult = ModePost.Ok(ProbeResult.Mode("trainer", false, true, "detector starting or not responding"))
        api.onPost = { seen += sw.state }
        seen += sw.press("trainer")
        api.modeResult = ProbeResult.Mode("trainer", false, true, "detector starting or not responding")
        seen += sw.poll()
        api.modeResult = ProbeResult.Mode("trainer", true, false, null)
        seen += sw.poll()
        assertTrue(seen[0] is SwitchState.Posting)
        assertTrue(seen[1] is SwitchState.Waiting)
        assertTrue(seen[2] is SwitchState.Waiting)
        assertEquals(SwitchState.Ready("trainer"), seen[3])
        assertEquals(1, api.posts)
    }

    @Test fun mode_card_with_starting_shows_waiting_and_posts_nothing() {
        val api = FakeApi()
        val sw = ModeSwitch(api, "192.168.0.10", { 0L })
        api.modeResult = ProbeResult.Mode("trainer", false, true, "detector starting or not responding")
        assertTrue(sw.observe() is SwitchState.Waiting)
        assertEquals(0, api.posts)
    }

    @Test fun observe_on_a_settled_board_is_idle_and_a_slow_camera_still_counts_as_ready() {
        val api = FakeApi()
        val sw = ModeSwitch(api, "192.168.0.10", { 0L })
        api.modeResult = ProbeResult.Mode("autodarts", true, false, null)
        assertEquals(SwitchState.Idle, sw.observe())
        api.modeResult = ProbeResult.Mode("off", true, false, "board is off")
        assertEquals(SwitchState.Idle, sw.observe())
        api.modeResult = ProbeResult.Mode("switching", false, false, null)
        assertTrue(sw.observe() is SwitchState.Waiting)
        api.postResult = ModePost.Ok(ProbeResult.Mode("trainer", false, true, null))
        sw.press("trainer")
        api.modeResult = ProbeResult.Mode("trainer", healthy = false, starting = false, reason = null)
        assertEquals(SwitchState.Ready("trainer"), sw.poll())
        assertEquals(1, api.posts)
    }

    @Test fun a_409_busy_answer_is_waiting_not_a_second_post() {
        val api = FakeApi()
        val sw = ModeSwitch(api, "192.168.0.10", { 0L })
        api.postResult = ModePost.Busy(ProbeResult.Mode("switching", false, false, null))
        assertTrue(sw.press("trainer") is SwitchState.Waiting)
        assertTrue(sw.press("trainer") is SwitchState.Waiting)
        assertEquals(1, api.posts)
    }

    @Test fun ninety_seconds_without_ready_fails_with_the_mode_switchs_reason() {
        val api = FakeApi()
        var now = 0L
        val sw = ModeSwitch(api, "192.168.0.10", { now })
        api.postResult = ModePost.Ok(
            ProbeResult.Mode("trainer", false, true, "detector starting or not responding"),
        )
        sw.press("trainer")
        now += 91_000
        api.modeResult = ProbeResult.Mode("trainer", false, true, "detector starting or not responding")
        assertEquals(SwitchState.Failed("detector starting or not responding"), sw.poll())
    }

    @Test fun a_press_during_waiting_is_ignored() {
        val api = FakeApi()
        val sw = ModeSwitch(api, "192.168.0.10", { 0L })
        api.postResult = ModePost.Ok(ProbeResult.Mode("trainer", false, true, null))
        sw.press("trainer")
        sw.press("off")
        assertEquals(1, api.posts)
    }

    @Test fun an_open_board_mode_switch_posts_with_no_pin() {
        val api = FakeApi()
        val sw = ModeSwitch(api, "192.168.0.10", { 0L })
        api.postResult = ModePost.Ok(ProbeResult.Mode("trainer", false, true, null))
        assertTrue(sw.press("trainer") is SwitchState.Waiting)
        assertEquals(1, api.posts)
        assertEquals(listOf<String?>(null), api.pins)
    }

    @Test fun a_pin_board_asks_for_the_pin_and_retries_with_the_entered_pin() {
        val api = FakeApi()
        val sw = ModeSwitch(api, "192.168.0.10", { 0L })
        api.postResult = ModePost.NeedsAdmin("An admin approves this: enter your PIN.")
        assertEquals(SwitchState.NeedsPin("trainer", PowerWords.SWITCH), sw.press("trainer"))
        assertEquals(1, api.posts)
        assertEquals(listOf<String?>(null), api.pins)

        api.postResult = ModePost.Ok(ProbeResult.Mode("trainer", false, true, null))
        assertTrue(sw.press("trainer", "2580") is SwitchState.Waiting)
        assertEquals(2, api.posts)
        assertEquals(listOf<String?>(null, "2580"), api.pins)
    }

    @Test fun a_wrong_pin_or_a_wait_surfaces_the_message_cleanly() {
        val api = FakeApi()
        val sw = ModeSwitch(api, "192.168.0.10", { 0L })
        api.postResult = ModePost.WrongPin(PowerWords.WRONG)
        assertEquals(SwitchState.NeedsPin("off", PowerWords.WRONG), sw.press("off", "1357"))
        assertEquals(listOf<String?>("1357"), api.pins)

        api.postResult = ModePost.Wait("Wrong PIN. Try again in 45 seconds.", 45)
        assertEquals(SwitchState.Failed("Wrong PIN. Try again in 45 seconds."), sw.press("off", "2580"))
        assertEquals(listOf<String?>("1357", "2580"), api.pins)
    }
}

private class FakeApi : PiApi {
    var modeResult: ProbeResult = ProbeResult.None
    var posts = 0
    var postResult: ModePost = ModePost.Failed("unset")
    var onPost: () -> Unit = {}
    val pins = ArrayList<String?>()

    override fun mode(host: String, port: Int) = modeResult
    override fun status(host: String, port: Int) = ProbeResult.None
    override fun page(host: String, port: Int) = ProbeResult.None
    override fun postMode(host: String, target: String, port: Int, adminToken: String?, pin: String?): ModePost {
        onPost()
        posts++
        pins += pin
        return postResult
    }
}
