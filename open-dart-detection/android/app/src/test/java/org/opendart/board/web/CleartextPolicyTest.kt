package org.opendart.board.web

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CleartextPolicyTest {
    @Test fun private_ranges_are_allowed_public_hosts_are_not() {
        listOf(
            "http://192.168.0.10:8788/",
            "http://10.0.0.5:8090/api/mode",
            "http://172.16.4.4/",
            "http://169.254.1.1/",
            "http://100.64.1.2:8080/",
        ).forEach { assertTrue(it, cleartextAllowed(it)) }
        listOf(
            "http://8.8.8.8/",
            "http://192.0.2.10/",
            "http://example.com/",
            "http://172.32.0.1/",
        ).forEach { assertFalse(it, cleartextAllowed(it)) }
        assertTrue(cleartextAllowed("https://example.com/"))
    }
}
