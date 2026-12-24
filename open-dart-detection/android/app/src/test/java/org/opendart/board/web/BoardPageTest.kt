package org.opendart.board.web

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class BoardPageTest {
    @Test fun a_board_page_is_http_to_a_private_address() {
        listOf(
            "http://192.168.0.10:8788/",
            "http://10.0.0.5:8788/",
            "http://172.16.4.4:8788/",
            "http://169.254.1.1:8788/",
            "http://100.64.1.2:8788/",
        ).forEach { assertTrue(it, isBoardPage(it)) }
        listOf(
            "https://192.168.0.10:8788/",
            "https://example.com/",
            "http://8.8.8.8/",
            "http://192.0.2.10/",
            "http://example.com/",
            "http://172.32.0.1/",
            "",
            "javascript:alert(1)",
        ).forEach { assertFalse(it, isBoardPage(it)) }
    }
}
