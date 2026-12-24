package org.opendart.board.net

import org.junit.Assert.assertEquals
import org.junit.Test

class ProbeTest {
    @Test fun mode_switch_json_classifies_as_mode() {
        val r = classifyModeJson(
            """{"mode":"trainer","healthy":false,"starting":true,"detail":{"reason":"detector starting or not responding"}}""",
        )
        assertEquals(
            ProbeResult.Mode("trainer", false, true, "detector starting or not responding"),
            r,
        )
    }

    @Test fun a_missing_starting_key_reads_false() {
        assertEquals(
            ProbeResult.Mode("autodarts", true, false, null),
            classifyModeJson("""{"mode":"autodarts","healthy":true,"detail":{}}"""),
        )
    }

    @Test fun trainer_status_classifies_by_version_and_ignores_its_game_mode() {
        assertEquals(ProbeResult.Trainer("0.9.156"), classifyStatusJson("""{"version":"0.9.156","mode":"x01"}"""))
        assertEquals(ProbeResult.None, classifyStatusJson("""{"mode":"x01"}"""))
    }

    @Test fun page_title_is_read_and_garbage_is_none() {
        assertEquals(ProbeResult.Page("Dart Room"), titleOf("<html><head><title>Dart Room</title></head>"))
        assertEquals(ProbeResult.None, titleOf("not html"))
        assertEquals(ProbeResult.None, classifyModeJson("<html>"))
    }

    @Test fun the_cameras_state_of_a_trainer_is_read_from_detail() {
        val asleep = classifyModeJson("""{"mode":"trainer","healthy":true,"detail":{"camera_state":"asleep"}}""")
        assertEquals("asleep", (asleep as ProbeResult.Mode).cameras)
        val older = classifyModeJson("""{"mode":"trainer","healthy":true,"detail":{"fps":{}}}""")
        assertEquals(null, (older as ProbeResult.Mode).cameras)
    }
}
