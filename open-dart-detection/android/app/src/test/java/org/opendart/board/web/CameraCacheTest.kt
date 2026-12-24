package org.opendart.board.web

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/** Identity: a photo taken to scan a code (it may show the 12 words) must not stay
 *  on the tablet — but the photo the page is still reading must not vanish under it. */
class CameraCacheTest {
    @get:Rule val tmp = TemporaryFolder()

    private fun dir() = File(tmp.root, "camera")

    @Test fun `purge deletes every photo`() {
        val d = dir().apply { mkdirs() }
        repeat(3) { File(d, "$it.jpg").writeText("x") }
        assertEquals(3, purgeCameraCache(d))
        assertEquals(0, d.listFiles()!!.size)
    }

    @Test fun `purge keeps the file still being read`() {
        val d = dir().apply { mkdirs() }
        val keep = File(d, "keep.jpg").apply { writeText("x") }
        File(d, "old.jpg").writeText("x")
        assertEquals(1, purgeCameraCache(d, keep))
        assertTrue(keep.exists())
    }

    @Test fun `purge of a missing folder is zero`() {
        assertEquals(0, purgeCameraCache(File(tmp.root, "nope")))
    }

    @Test fun `a second scan keeps the photo the page is still reading`() {
        val cache = CameraFiles(dir())
        val first = cache.newCapture()
        first.writeText("photo")
        cache.delivered(first)
        val stale = File(dir(), "stale.jpg").apply { writeText("x") }
        val second = cache.newCapture()
        assertTrue(first.exists())
        assertFalse(stale.exists())
        assertTrue(second.exists())
    }

    @Test fun `a cancelled capture leaves no file`() {
        val cache = CameraFiles(dir())
        val f = cache.newCapture()
        cache.discard(f)
        assertFalse(f.exists())
    }

    // The gallery case is tested through the shim itself (RecapShareShimTest::a_gallery_pick_…).
    @Test fun `an expired photo is deleted unless a newer capture replaced it`() {
        val cache = CameraFiles(dir())
        val f = cache.newCapture().apply { writeText("x") }
        cache.delivered(f)
        cache.expire(f)
        assertFalse(f.exists())
    }

    @Test fun `leaving the app purges everything`() {
        val cache = CameraFiles(dir())
        val f = cache.newCapture().apply { writeText("x") }
        cache.delivered(f)
        assertEquals(1, cache.purgeAll())
        assertFalse(f.exists())
    }
}
