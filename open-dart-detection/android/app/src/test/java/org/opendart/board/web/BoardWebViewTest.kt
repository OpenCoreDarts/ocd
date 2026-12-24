package org.opendart.board.web

import android.net.Uri
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import androidx.test.core.app.ApplicationProvider
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28])
class BoardWebViewTest {
    @Test fun an_intent_url_is_handed_off_and_a_public_http_url_is_refused() {
        var handed: String? = null
        val wv = BoardWebView.create(
            ApplicationProvider.getApplicationContext(),
            { _, _ -> },
            {},
            { false },
            {
                handed = it
                true
            },
        )
        val client = shadowOf(wv).webViewClient
        assertTrue(client.shouldOverrideUrlLoading(wv, req("intent://share#Intent;end")))
        assertEquals("intent://share#Intent;end", handed)
        assertTrue(client.shouldOverrideUrlLoading(wv, req("http://8.8.8.8/")))
        assertFalse(client.shouldOverrideUrlLoading(wv, req("http://192.168.0.10:8788/")))
    }

    @Test fun https_main_frame_is_handed_out_and_not_loaded() {
        var handed: String? = null
        val wv = BoardWebView.create(
            ApplicationProvider.getApplicationContext(),
            { _, _ -> },
            {},
            { false },
            {
                handed = it
                true
            },
        )
        val client = shadowOf(wv).webViewClient
        assertTrue(client.shouldOverrideUrlLoading(wv, req("https://example.com/")))
        assertEquals("https://example.com/", handed)
        assertTrue(client.shouldOverrideUrlLoading(wv, req("https://192.168.0.10/")))
        assertEquals("https://192.168.0.10/", handed)
    }

    @Test fun http_to_a_private_address_stays_in_the_main_frame() {
        val wv = BoardWebView.create(
            ApplicationProvider.getApplicationContext(),
            { _, _ -> },
            {},
            { false },
            { true },
        )
        val client = shadowOf(wv).webViewClient
        assertFalse(client.shouldOverrideUrlLoading(wv, req("http://192.168.0.10:8788/")))
        assertFalse(client.shouldOverrideUrlLoading(wv, req("http://100.64.1.2:8788/")))
        assertFalse(client.shouldOverrideUrlLoading(wv, req("http://10.0.0.5:8788/")))
    }

    @Test fun https_sub_frame_is_allowed() {
        var handed: String? = null
        val wv = BoardWebView.create(
            ApplicationProvider.getApplicationContext(),
            { _, _ -> },
            {},
            { false },
            {
                handed = it
                true
            },
        )
        val client = shadowOf(wv).webViewClient
        assertFalse(client.shouldOverrideUrlLoading(wv, req("https://example.com/", mainFrame = false)))
        assertEquals(null, handed)
        assertTrue(client.shouldOverrideUrlLoading(wv, req("http://8.8.8.8/", mainFrame = false)))
        assertEquals("http://8.8.8.8/", handed)
    }

    @Test fun the_deprecated_url_override_treats_https_as_a_main_frame_navigation() {
        var handed: String? = null
        val wv = BoardWebView.create(
            ApplicationProvider.getApplicationContext(),
            { _, _ -> },
            {},
            { false },
            {
                handed = it
                true
            },
        )
        val client = shadowOf(wv).webViewClient
        @Suppress("DEPRECATION")
        assertTrue(client.shouldOverrideUrlLoading(wv, "https://example.com/scores"))
        assertEquals("https://example.com/scores", handed)
        @Suppress("DEPRECATION")
        assertFalse(client.shouldOverrideUrlLoading(wv, "http://192.168.0.10:8788/"))
    }

    @Test fun the_chooser_on_a_non_board_page_gets_null() {
        var opened = 0
        val wv = BoardWebView.create(
            ApplicationProvider.getApplicationContext(),
            { _, _ -> },
            {},
            {
                opened++
                true
            },
            { true },
        )
        wv.loadUrl("https://example.com/")
        var got: Array<Uri>? = arrayOf(Uri.parse("content://keep"))
        var answered = false
        val chrome = shadowOf(wv).webChromeClient!!
        val handled = chrome.onShowFileChooser(
            wv,
            ValueCallback {
                got = it
                answered = true
            },
            stubChooserParams(),
        )
        assertTrue(handled)
        assertTrue(answered)
        assertNull(got)
        assertEquals(0, opened)
    }

    @Test fun the_chooser_on_a_board_page_still_opens() {
        var opened = 0
        val wv = BoardWebView.create(
            ApplicationProvider.getApplicationContext(),
            { _, _ -> },
            {},
            {
                opened++
                true
            },
            { true },
        )
        wv.loadUrl("http://192.168.0.10:8788/")
        val chrome = shadowOf(wv).webChromeClient!!
        assertTrue(
            chrome.onShowFileChooser(
                wv,
                ValueCallback { },
                stubChooserParams(),
            ),
        )
        assertEquals(1, opened)
    }

    @Test fun a_main_frame_page_that_is_not_the_board_is_stopped_and_the_board_returns() {
        val wv = BoardWebView.create(
            ApplicationProvider.getApplicationContext(),
            { _, _ -> },
            {},
            { false },
            { true },
        )
        val board = "http://192.168.0.10:8788/"
        wv.loadUrl(board)
        val client = shadowOf(wv).webViewClient
        client.onPageStarted(wv, board, null)
        wv.loadUrl("https://example.com/")
        client.onPageStarted(wv, "https://example.com/", null)
        assertEquals(board, shadowOf(wv).lastLoadedUrl)
    }

    @Test fun a_non_board_page_before_any_board_url_reports_a_main_frame_error() {
        var errUrl: String? = null
        var errCode: Int? = null
        val wv = BoardWebView.create(
            ApplicationProvider.getApplicationContext(),
            { u, c ->
                errUrl = u
                errCode = c
            },
            {},
            { false },
            { true },
        )
        val client = shadowOf(wv).webViewClient
        wv.loadUrl("https://example.com/")
        client.onPageStarted(wv, "https://example.com/", null)
        assertEquals("https://example.com/", errUrl)
        assertEquals(android.webkit.WebViewClient.ERROR_UNKNOWN, errCode)
    }

    @Test fun the_recap_shim_is_not_installed_on_a_non_board_page() {
        val wv = BoardWebView.create(
            ApplicationProvider.getApplicationContext(),
            { _, _ -> },
            {},
            { false },
            { true },
        )
        assertFalse(BoardWebView.installRecapShim(wv, "https://example.com/"))
        assertNull(shadowOf(wv).downloadListener)
        BoardWebView.installRecapShim(wv, "http://192.168.0.10:8788/")
        assertTrue(shadowOf(wv).downloadListener != null)
    }

    @Test fun settings_are_js_dom_storage_no_zoom() {
        val wv = BoardWebView.create(
            ApplicationProvider.getApplicationContext(),
            { _, _ -> },
            {},
            { false },
            { true },
        )
        assertTrue(wv.settings.javaScriptEnabled)
        assertTrue(wv.settings.domStorageEnabled)
        assertFalse(wv.settings.supportZoom())
    }

    @Test fun the_user_agent_names_the_app_once() {
        val own = "OCDBoard/" + org.opendart.board.BuildConfig.VERSION_NAME
        assertEquals("Mozilla/5.0 (Linux; Android 9) Chrome/100 $own", BoardWebView.userAgent("Mozilla/5.0 (Linux; Android 9) Chrome/100"))
        assertEquals("Mozilla/5.0 Chrome/100 $own", BoardWebView.userAgent("Mozilla/5.0 OCDBoard/0.0.1 Chrome/100"))
        assertEquals(own, BoardWebView.userAgent(null))
        val wv = BoardWebView.create(ApplicationProvider.getApplicationContext(), { _, _ -> }, {}, { false }, { true })
        assertTrue(wv.settings.userAgentString.endsWith(" $own") || wv.settings.userAgentString == own)
    }

    // The trainer page decides on this token (trainer/ui/index.html). Renaming it on one side only
    // brings the Fullscreen button back in the app.
    @Test fun the_trainer_page_looks_for_the_same_token() {
        val index = java.io.File("../../trainer/ui/index.html")
        org.junit.Assume.assumeTrue("trainer source not in this checkout", index.isFile)
        // The page checks both apps in one pattern:
        // /\b(OCDBoard|DartRoomApp)\//.test(navigator.userAgent ...
        val src = index.readText()
        val m = Regex("""/\\b\(([^)]*)\)\\//\.test\(navigator\.userAgent""").find(src)
        assertTrue("no in-app user-agent check in the trainer page", m != null)
        assertTrue(m!!.groupValues[1].split('|').contains(BoardWebView.UA_TOKEN))
    }

    @Test fun every_page_permission_request_is_denied() {
        // The board's page never gets the camera or the microphone through this app.
        val wv = BoardWebView.create(ApplicationProvider.getApplicationContext(), { _, _ -> }, {}, { false }, { false })
        val chrome = shadowOf(wv).webChromeClient!!
        for (res in listOf(
            arrayOf(android.webkit.PermissionRequest.RESOURCE_VIDEO_CAPTURE),
            arrayOf(android.webkit.PermissionRequest.RESOURCE_AUDIO_CAPTURE),
        )) {
            var denied = 0
            var granted = 0
            chrome.onPermissionRequest(object : android.webkit.PermissionRequest() {
                override fun getOrigin(): Uri = Uri.parse("http://192.168.0.10:8788")
                override fun getResources() = res
                override fun grant(resources: Array<out String>?) {
                    granted++
                }
                override fun deny() {
                    denied++
                }
            })
            assertEquals(1, denied)
            assertEquals(0, granted)
        }
    }
}

private fun req(url: String, mainFrame: Boolean = true): WebResourceRequest = object : WebResourceRequest {
    override fun getUrl(): Uri = Uri.parse(url)
    override fun isForMainFrame() = mainFrame
    override fun isRedirect() = false
    override fun hasGesture() = true
    override fun getMethod() = "GET"
    override fun getRequestHeaders(): Map<String, String> = emptyMap()
}

private fun stubChooserParams(): WebChromeClient.FileChooserParams = object : WebChromeClient.FileChooserParams() {
    override fun getMode() = MODE_OPEN
    override fun getAcceptTypes(): Array<String> = arrayOf("image/*")
    override fun isCaptureEnabled() = false
    override fun getTitle(): CharSequence? = null
    override fun getFilenameHint(): String? = null
    override fun createIntent() = android.content.Intent()
}
