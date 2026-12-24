package org.opendart.board.update

import java.io.File
import java.util.concurrent.Executor
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class UpdateControllerTest {
    @get:Rule
    val tmp = TemporaryFolder()

    private val direct = Executor { it.run() }

    private class FakePlatform(override val installedCode: Long, override val updateDir: File) : UpdatePlatform {
        var nowMs = 1_000_000L
        var signerOk = true
        var installAllowed = true
        var askedPermission = 0
        var installedApk: File? = null

        override fun now(): Long = nowMs
        override fun sameSigner(apk: File): Boolean = signerOk
        override fun canInstall(): Boolean = installAllowed
        override fun askInstallPermission() {
            askedPermission += 1
        }

        override fun install(apk: File) {
            installedApk = apk
        }
    }

    private class FakeDownloader(
        override val enabled: Boolean = true,
        var manifest: UpdateManifest? = null,
        var downloadError: UpdateError? = null,
    ) : UpdateDownloader("") {
        var fetchCount = 0
        var downloadCount = 0

        override fun fetchManifest(): UpdateManifest? {
            fetchCount += 1
            return manifest
        }

        override fun download(m: UpdateManifest, dir: File, progress: (Long, Long) -> Unit): File {
            downloadCount += 1
            downloadError?.let { throw it }
            dir.mkdirs()
            val f = File(dir, "ocd-board-${m.versionCode}.apk")
            f.writeText("apk")
            progress(m.size, m.size)
            return f
        }
    }

    private val newer = UpdateManifest(17, "0.1.16", 1024, "a".repeat(64), "/app/ocd-board.apk")

    @Test fun disabled_updater_does_nothing() {
        val plat = FakePlatform(16, tmp.newFolder("u1"))
        val dl = FakeDownloader(enabled = false, manifest = newer)
        val ctrl = UpdateController(plat, dl, direct) { it() }
        assertFalse(ctrl.enabled)
        ctrl.checkNow()
        assertEquals(0, dl.fetchCount)
        assertEquals(UpdateState.None, ctrl.state)
    }

    @Test fun check_throttles_for_six_hours_unless_forced() {
        val plat = FakePlatform(16, tmp.newFolder("u2"))
        val dl = FakeDownloader(manifest = newer)
        val ctrl = UpdateController(plat, dl, direct) { it() }
        ctrl.check()
        assertEquals(1, dl.fetchCount)
        assertEquals(UpdateState.Available(newer), ctrl.state)

        plat.nowMs += 60_000L
        ctrl.check()
        assertEquals(1, dl.fetchCount)

        ctrl.checkNow()
        assertEquals(2, dl.fetchCount)
        assertEquals(CheckNote.AVAILABLE, ctrl.note)
    }

    @Test fun asks_permission_before_downloading() {
        val plat = FakePlatform(16, tmp.newFolder("u3")).apply { installAllowed = false }
        val dl = FakeDownloader(manifest = newer)
        val ctrl = UpdateController(plat, dl, direct) { it() }
        ctrl.check()
        ctrl.start()
        assertEquals(1, plat.askedPermission)
        assertEquals(0, dl.downloadCount)
        assertEquals(UpdateState.Available(newer), ctrl.state)
    }

    @Test fun refuses_and_deletes_apk_with_wrong_signer() {
        val dir = tmp.newFolder("u4")
        val plat = FakePlatform(16, dir).apply { signerOk = false }
        val dl = FakeDownloader(manifest = newer)
        val ctrl = UpdateController(plat, dl, direct) { it() }
        ctrl.check()
        ctrl.start()
        assertTrue(ctrl.state is UpdateState.Failed)
        assertEquals(null, plat.installedApk)
        assertTrue(dir.listFiles().orEmpty().isEmpty())
    }

    @Test fun downloads_verifies_signer_and_hands_to_installer() {
        val dir = tmp.newFolder("u5")
        val plat = FakePlatform(16, dir)
        val dl = FakeDownloader(manifest = newer)
        val ctrl = UpdateController(plat, dl, direct) { it() }
        ctrl.check()
        ctrl.start()
        assertTrue(ctrl.state is UpdateState.Ready)
        assertEquals(File(dir, "ocd-board-17.apk"), plat.installedApk)
    }
}
