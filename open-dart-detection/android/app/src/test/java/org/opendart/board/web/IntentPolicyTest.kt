package org.opendart.board.web

import android.content.Intent
import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28])
class IntentPolicyTest {
    // The exact link trainer/ui/src/panes/summary.ts::androidShareText builds.
    private val share = "intent:#Intent;action=android.intent.action.SEND;type=text/plain;" +
        "S.android.intent.extra.SUBJECT=OCD%20x01;S.android.intent.extra.TEXT=180%20!;end"

    @Test fun the_trainer_share_link_becomes_a_plain_text_share_sheet() {
        val chooser = IntentPolicy.safeIntent(share)!!
        assertEquals(Intent.ACTION_CHOOSER, chooser.action)
        @Suppress("DEPRECATION")
        val send = chooser.getParcelableExtra<Intent>(Intent.EXTRA_INTENT)!!
        assertEquals(Intent.ACTION_SEND, send.action)
        assertEquals("text/plain", send.type)
        assertEquals("OCD x01", send.getStringExtra(Intent.EXTRA_SUBJECT))
        assertEquals("180 !", send.getStringExtra(Intent.EXTRA_TEXT))
        assertNull(send.component)
        assertNull(send.`package`)
    }

    @Test fun a_page_cannot_pick_the_component_package_flags_or_stream() {
        val hostile = "intent:#Intent;action=android.intent.action.SEND;type=text/plain;" +
            "component=com.evil/.Grab;package=com.evil;launchFlags=0x3;" +
            "S.android.intent.extra.STREAM=content%3A%2F%2Fx;S.android.intent.extra.TEXT=hi;end"

        @Suppress("DEPRECATION")
        val send = IntentPolicy.safeIntent(hostile)!!.getParcelableExtra<Intent>(Intent.EXTRA_INTENT)!!
        assertNull(send.component)
        assertNull(send.`package`)
        assertEquals(0, send.flags and (Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION))
        assertNull(send.getStringExtra(Intent.EXTRA_STREAM))
        assertEquals("hi", send.getStringExtra(Intent.EXTRA_TEXT))
    }

    @Test fun other_intent_actions_and_schemes_are_dropped() {
        assertNull(IntentPolicy.safeIntent("intent:#Intent;action=android.intent.action.VIEW;component=a/.B;end"))
        assertNull(IntentPolicy.safeIntent("intent://share#Intent;end"))
        assertNull(IntentPolicy.safeIntent("tel:123"))
        assertNull(IntentPolicy.safeIntent("file:///sdcard/x"))
        assertNull(IntentPolicy.safeIntent("content://x/y"))
    }

    @Test fun https_off_the_lan_opens_a_browser() {
        val i = IntentPolicy.safeIntent("https://example.com/")!!
        assertEquals(Intent.ACTION_VIEW, i.action)
        assertTrue(i.hasCategory(Intent.CATEGORY_BROWSABLE))
        assertNull(i.component)
    }

    @Test fun only_the_policy_parses_intent_urls() {
        val main = File("src/main/java")
        val offenders = main.walkTopDown().filter { it.isFile && it.extension == "kt" }
            .filter { it.readText().contains("parseUri(") && it.name != "IntentPolicy.kt" }
            .map { it.name }.toList()
        assertEquals(emptyList<String>(), offenders)
    }
}
