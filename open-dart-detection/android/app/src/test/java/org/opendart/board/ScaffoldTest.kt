package org.opendart.board

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ScaffoldTest {
    @Test fun build_config_carries_the_frozen_identity() {
        // Source / DIY builds default to org.opendart.board (matching the code namespace) so they
        // never collide with official signed releases (com.ocdarts.board, passed via
        // -PocdBoardApplicationId by CI). Debug builds install beside release as ".dev".
        val gradle = java.io.File("build.gradle.kts").readText()
        assertTrue(gradle.contains(".orElse(\"org.opendart.board\")"))
        assertTrue(gradle.contains("applicationId = boardAppId"))
        assertTrue(gradle.contains("namespace = \"org.opendart.board\""))
        val expectedBase = System.getProperty("ocdBoardApplicationId")?.trim()?.ifEmpty { null }
            ?: "org.opendart.board"
        assertEquals(expectedBase + (if (BuildConfig.DEBUG) ".dev" else ""), BuildConfig.APPLICATION_ID)
        val expectedUpdateUrl = System.getProperty("ocdBoardUpdateBaseUrl")?.trim()?.trimEnd('/') ?: ""
        assertEquals(expectedUpdateUrl, BuildConfig.UPDATE_BASE_URL)
        assertEquals("0.1.25", BuildConfig.VERSION_NAME)
        assertEquals(26, BuildConfig.VERSION_CODE)
    }

    // Release shrinking stays on. An unshrunk sideload is what Play Protect rejects.
    @Test fun the_release_build_is_shrunk() {
        val gradle = java.io.File("build.gradle.kts").readText()
        val release = gradle.substringAfter("buildTypes {").substringAfter("release {").substringBefore("compileOptions")
        assertTrue(release.contains("isMinifyEnabled = true"))
        assertTrue(release.contains("isShrinkResources = true"))
    }
}
