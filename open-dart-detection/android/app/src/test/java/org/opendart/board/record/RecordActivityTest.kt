package org.opendart.board.record

import android.Manifest
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.net.http.SslCertificate
import android.net.http.SslError
import android.webkit.PermissionRequest
import android.webkit.SslErrorHandler
import androidx.test.core.app.ApplicationProvider
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.android.controller.ActivityController
import org.robolectric.annotation.Config
import org.robolectric.shadow.api.Shadow

private const val PAGE = "https://192.168.0.10:8789/?k=abc#Ann"
private const val AUDIO = PermissionRequest.RESOURCE_AUDIO_CAPTURE
private const val VIDEO = PermissionRequest.RESOURCE_VIDEO_CAPTURE

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [30])
class RecordActivityTest {
    private val app = ApplicationProvider.getApplicationContext<android.app.Application>()

    private fun open(): ActivityController<RecordActivity> = Robolectric.buildActivity(
        RecordActivity::class.java,
        Intent(app as Context, RecordActivity::class.java).putExtra(RecordActivity.EXTRA_URL, PAGE),
    ).setup()

    private class Asked(private val from: String, private vararg val wants: String) : PermissionRequest() {
        val granted = mutableListOf<String>()
        var denied = 0
        override fun getOrigin(): Uri = Uri.parse(from)
        override fun getResources() = arrayOf(*wants)
        override fun grant(resources: Array<out String>) {
            granted += resources
        }
        override fun deny() {
            denied++
        }
    }

    private fun RecordActivity.ask(asked: Asked) = shadowOf(web).webChromeClient!!.onPermissionRequest(asked)

    @Test fun it_loads_the_recorder_and_says_which_app_it_is() {
        val a = open().get()
        assertEquals(PAGE, shadowOf(a.web).lastLoadedUrl)
        assertTrue(a.web.settings.userAgentString.contains("OCDBoard/"))
    }

    @Test fun the_recorder_gets_the_microphone_and_nothing_more() {
        shadowOf(app).grantPermissions(Manifest.permission.RECORD_AUDIO)
        val asked = Asked("https://192.168.0.10:8789/", AUDIO, VIDEO)
        open().get().ask(asked)
        assertEquals(listOf(AUDIO), asked.granted)
        assertEquals(0, asked.denied)
    }

    @Test fun no_other_page_and_no_other_wish_gets_anything() {
        shadowOf(app).grantPermissions(Manifest.permission.RECORD_AUDIO)
        for (asked in listOf(
            Asked("https://192.168.0.11:8789/", AUDIO),
            Asked("http://192.168.0.10:8788/", AUDIO),
            Asked("https://192.168.0.10:8789/", VIDEO),
        )) {
            open().get().ask(asked)
            assertEquals(1, asked.denied)
            assertEquals(emptyList<String>(), asked.granted)
        }
    }

    @Test fun without_the_permission_android_asks_first() {
        val asked = Asked("https://192.168.0.10:8789/", AUDIO)
        val a = open().get()
        a.ask(asked)
        assertEquals(emptyList<String>(), asked.granted)
        val question = shadowOf(a).lastRequestedPermission
        assertEquals(listOf(Manifest.permission.RECORD_AUDIO), question.requestedPermissions.toList())
        a.onRequestPermissionsResult(question.requestCode, question.requestedPermissions, intArrayOf(-1))
        assertEquals(1, asked.denied)
    }

    @Test fun the_boards_own_certificate_is_taken_and_no_other() {
        val a = open().get()
        val certificate = Shadow.newInstanceOf(SslCertificate::class.java)
        fun answer(url: String): SslErrorHandler = Shadow.newInstanceOf(SslErrorHandler::class.java).also {
            shadowOf(a.web).webViewClient.onReceivedSslError(a.web, it, SslError(SslError.SSL_UNTRUSTED, certificate, url))
        }
        assertTrue(shadowOf(answer("https://192.168.0.10:8789/?k=abc")).wasProceedCalled())
        for (other in listOf("https://192.168.0.10/", "https://192.168.0.11:8789/", "https://example.com/")) {
            assertFalse(other, shadowOf(answer(other)).wasProceedCalled())
            assertTrue(other, shadowOf(answer(other)).wasCancelCalled())
        }
    }

    @Test fun it_leaves_the_page_for_nothing() {
        val a = open().get()
        val client = shadowOf(a.web).webViewClient
        for (url in listOf("http://192.168.0.10:8788/", "https://example.com/", "intent://x#Intent;end")) {
            assertTrue(url, client.shouldOverrideUrlLoading(a.web, url))
        }
    }

    @Test fun it_closes_when_the_page_is_done() {
        val a = open().get()
        assertFalse(a.isFinishing)
        shadowOf(a.web).webChromeClient!!.onCloseWindow(a.web)
        assertTrue(a.isFinishing)
    }

    @Test fun it_does_not_stay_behind_another_app() {
        val c = open()
        c.pause()
        assertFalse(c.get().isFinishing)
        c.stop()
        assertTrue(c.get().isFinishing)
    }
}
