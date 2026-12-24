package org.opendart.board

import androidx.test.core.app.ApplicationProvider
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28])
class LicenceAssetTest {
    @Test
    fun apache_licence_and_notices_are_packaged() {
        val assets = ApplicationProvider.getApplicationContext<android.app.Application>().assets
        val apache = assets.open("LICENSE-APACHE").bufferedReader().use { it.readText() }
        val notice = assets.open("NOTICE").bufferedReader().use { it.readText() }
        assertTrue(apache.contains("Apache License"))
        assertTrue(apache.contains("Version 2.0"))
        assertTrue(notice.contains("ZXing"))
        assertTrue(notice.contains("Apache-2.0"))
    }

    /** The app is offered under either licence, so every text its notice names is in the package. */
    @Test
    fun every_licence_text_the_notice_names_is_packaged() {
        val assets = ApplicationProvider.getApplicationContext<android.app.Application>().assets
        val notice = assets.open("NOTICE").bufferedReader().use { it.readText() }
        val named = Regex("LICENSE-[A-Z]+").findAll(notice).map { it.value }.toSet()
        assertEquals(setOf("LICENSE-MIT", "LICENSE-APACHE"), named)
        val packaged = assets.list("")!!.toSet()
        assertTrue(packaged.containsAll(named))
        val mit = assets.open("LICENSE-MIT").bufferedReader().use { it.readText() }
        assertTrue(mit.contains("MIT License"))
        assertTrue(mit.contains("Permission is hereby granted"))
    }
}
