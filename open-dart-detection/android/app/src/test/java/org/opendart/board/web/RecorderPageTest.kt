package org.opendart.board.web

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class RecorderPageTest {
    private val board = "http://192.168.0.10:8788/"

    @Test fun the_boards_own_recorder_is_known() {
        assertTrue(isRecorderPage("https://192.168.0.10:8789/?k=a-b_c#Ann%20B", board))
        assertTrue(isRecorderPage("https://192.168.0.10:9001/?k=a", board))
    }

    @Test fun nothing_else_is() {
        for (url in listOf(
            "https://192.168.0.11:8789/?k=a",
            "https://example.com/?k=a",
            "https://192.168.0.10@example.com/?k=a",
            "https://x@192.168.0.10:8789/?k=a",
            "http://192.168.0.10:8789/?k=a",
            "https://192.168.0.10:8789/",
            "https://192.168.0.10:8789/?k=",
            "https://192.168.0.10:8789/other?k=a",
            "intent://192.168.0.10/?k=a",
            "not a url",
        )) {
            assertFalse(url, isRecorderPage(url, board))
        }
        assertFalse(isRecorderPage("https://192.168.0.10:8789/?k=a", null))
        assertFalse(isRecorderPage("https://example.com/?k=a", "https://example.com/"))
    }
}
