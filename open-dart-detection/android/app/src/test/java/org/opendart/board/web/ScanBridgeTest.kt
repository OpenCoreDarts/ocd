package org.opendart.board.web

import java.io.File
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.mozilla.javascript.Context as RhinoContext
import org.mozilla.javascript.Scriptable

/**
 * The live QR scanner's bridge.
 *
 * One method on the board's own page only — `window.OCDBoard.scanQr(requestId)` — carried by a
 * WebMessageListener whose origin rule is the board's origin, so the platform never exposes it to
 * any other page or frame. Still no `@JavascriptInterface`.
 */
class ScanBridgeTest {
    private val board = "http://192.168.0.10:8788"

    @Test fun the_bridge_is_offered_to_the_boards_own_origin_only() {
        assertEquals(board, ScanBridge.boardOrigin("http://192.168.0.10:8788/"))
        assertEquals(board, ScanBridge.boardOrigin("http://192.168.0.10:8788/#play"))
        assertNull(ScanBridge.boardOrigin("http://203.0.113.9:8788/")) // a public host: never
        assertNull(ScanBridge.boardOrigin("https://example.com/"))
        assertNull(ScanBridge.boardOrigin("https://192.168.0.10:8788/"))
        assertNull(ScanBridge.boardOrigin("javascript:alert(1)"))
        assertNull(ScanBridge.boardOrigin(""))
    }

    @Test fun a_message_counts_only_from_the_boards_main_frame() {
        assertTrue(ScanBridge.allowed(board, isMainFrame = true, boardOrigin = board))
        assertFalse(ScanBridge.allowed(board, isMainFrame = false, boardOrigin = board)) // an iframe
        assertFalse(ScanBridge.allowed("http://192.168.0.10:8080", isMainFrame = true, boardOrigin = board))
        assertFalse(ScanBridge.allowed("http://192.168.1.50:8788", isMainFrame = true, boardOrigin = board))
        assertFalse(ScanBridge.allowed(null, isMainFrame = true, boardOrigin = board))
        assertFalse(ScanBridge.allowed(board, isMainFrame = true, boardOrigin = null))
    }

    @Test fun only_the_one_request_shape_is_read() {
        assertEquals("a1b2c3d4e5f6a7b8c9d0e1f2", ScanBridge.requestId("""{"scanQr":"a1b2c3d4e5f6a7b8c9d0e1f2"}"""))
        assertNull(ScanBridge.requestId("""{"scanQr":"a b"}"""))
        assertNull(ScanBridge.requestId("""{"scanQr":"x","also":"y"}"""))
        assertNull(ScanBridge.requestId("""{"other":"x"}"""))
        assertNull(ScanBridge.requestId("""{"scanQr":"${"a".repeat(65)}"}"""))
        assertNull(ScanBridge.requestId("""{"scanQr":7}"""))
        assertNull(ScanBridge.requestId("scanQr"))
        assertNull(ScanBridge.requestId(null))
    }

    @Test fun the_result_is_json_the_page_reads_whatever_the_code_holds() {
        val nasty = "\"}</script><script>alert(1)</script> \\"
        val msg = JSONObject(ScanBridge.resultMessage("r1", ScanBridge.Outcome.Text(nasty)))
        assertEquals("r1", msg.getString("id"))
        assertTrue(msg.getJSONObject("result").getBoolean("ok"))
        assertEquals(nasty, msg.getJSONObject("result").getString("text"))
        for ((o, reason) in listOf(
            ScanBridge.Outcome.Cancel to "cancel",
            ScanBridge.Outcome.Denied to "denied",
            ScanBridge.Outcome.Error to "error",
        )) {
            val r = JSONObject(ScanBridge.resultMessage("r2", o)).getJSONObject("result")
            assertFalse(r.getBoolean("ok"))
            assertEquals(reason, r.getString("reason"))
        }
    }

    @Test fun a_result_goes_once_to_the_request_that_asked() {
        val got = mutableListOf<String>()
        val scans = ScanRequests()
        scans.start("r1") { got += it }
        scans.finish(ScanBridge.Outcome.Text("hello"))
        scans.finish(ScanBridge.Outcome.Text("again")) // nothing left to answer
        assertEquals(1, got.size)
        assertEquals("hello", JSONObject(got[0]).getJSONObject("result").getString("text"))
    }

    @Test fun a_second_request_cancels_the_first() {
        val first = mutableListOf<String>()
        val second = mutableListOf<String>()
        val scans = ScanRequests()
        scans.start("r1") { first += it }
        scans.start("r2") { second += it }
        assertEquals("cancel", JSONObject(first.single()).getJSONObject("result").getString("reason"))
        scans.finish(ScanBridge.Outcome.Cancel)
        assertEquals("r2", JSONObject(second.single()).getString("id"))
    }

    @Test fun the_page_script_adds_exactly_one_method_and_routes_the_answer() {
        val cx = RhinoContext.enter()
        cx.optimizationLevel = -1
        try {
            val scope = cx.initStandardObjects()
            cx.evaluateString(
                scope,
                """
                var window = this;
                var posted = [];
                var answered = [];
                window.${ScanBridge.CHANNEL} = { postMessage: function (m) { posted.push(m) } };
                window.${ScanBridge.RESULT_HOOK} = function (id, r) { answered.push(id + ':' + JSON.stringify(r)) };
                """.trimIndent(),
                "harness",
                1,
                null,
            )
            cx.evaluateString(scope, ScanBridge.JS, "bridge", 1, null)
            val keys = cx.evaluateString(scope, "Object.keys(window.OCDBoard).join(',')", "k", 1, null)
            assertEquals("scanQr", RhinoContext.toString(keys))
            cx.evaluateString(scope, "window.OCDBoard.scanQr('r9')", "call", 1, null)
            assertEquals("""{"scanQr":"r9"}""", RhinoContext.toString(cx.evaluateString(scope, "posted[0]", "p", 1, null)))
            cx.evaluateString(
                scope,
                "window.${ScanBridge.CHANNEL}.onmessage({data: '" + ScanBridge.resultMessage("r9", ScanBridge.Outcome.Text("hi")) + "'})",
                "answer",
                1,
                null,
            )
            val answered = RhinoContext.toString(cx.evaluateString(scope, "answered[0]", "a", 1, null))
            assertTrue(answered.startsWith("r9:"))
            val r = JSONObject(answered.removePrefix("r9:"))
            assertTrue(r.getBoolean("ok"))
            assertEquals("hi", r.getString("text"))
        } finally {
            RhinoContext.exit()
        }
    }

    @Test fun without_the_channel_the_page_script_adds_nothing() {
        val cx = RhinoContext.enter()
        cx.optimizationLevel = -1
        try {
            val scope: Scriptable = cx.initStandardObjects()
            cx.evaluateString(scope, "var window = this;", "h", 1, null)
            cx.evaluateString(scope, ScanBridge.JS, "bridge", 1, null)
            assertEquals("undefined", RhinoContext.toString(cx.evaluateString(scope, "typeof window.OCDBoard", "t", 1, null)))
        } finally {
            RhinoContext.exit()
        }
    }

    @Test fun the_camera_is_asked_for_only_by_the_scanner() {
        val hits = File("src/main").walkTopDown()
            .filter { it.isFile && it.extension == "kt" && it.readText().contains("askCamera.launch") }
            .map { it.name }
            .toList()
        assertEquals(listOf("ScanActivity.kt"), hits)
        val chooser = File("src/main/java/org/opendart/board/web/RecapShareShim.kt").readText()
        assertTrue(chooser.contains("checkSelfPermission"))
        assertFalse(chooser.contains("askCamera"))
        assertFalse(chooser.contains("requestPermissions"))
        val manifest = File("src/main/AndroidManifest.xml").readText()
        assertTrue(manifest.contains("android.permission.CAMERA"))
        assertTrue(manifest.contains("android:required=\"false\"")) // a tablet without one still installs
        assertTrue(Regex("""android:name="\.scan\.ScanActivity"[^>]*android:exported="false"""").containsMatchIn(manifest))
    }

    @Test fun the_page_and_the_app_agree_on_the_names() {
        val page = File("../../trainer/ui/src/lib/live_scan.ts").readText()
        assertTrue(page.contains("RESULT_HOOK = '${ScanBridge.RESULT_HOOK}'"))
        assertTrue(page.contains("OCDBoard.scanQr"))
    }
}
