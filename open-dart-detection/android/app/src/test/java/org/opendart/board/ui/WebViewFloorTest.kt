package org.opendart.board.ui

import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class WebViewFloorTest {
    @Test fun webview_floor_message_names_installed_and_required_versions() {
        assertNull(WebViewFloor.check("com.google.android.webview", "${WebViewFloor.MIN_MAJOR}.0.1"))
        val msg = WebViewFloor.check("com.google.android.webview", "83.0.4103.106")
        assertTrue(msg!!.contains("83.0.4103.106") && msg.contains("${WebViewFloor.MIN_MAJOR}"))
        assertNull(WebViewFloor.check(null, null))
    }
}
