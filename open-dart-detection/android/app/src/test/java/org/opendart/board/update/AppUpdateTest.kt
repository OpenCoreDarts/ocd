package org.opendart.board.update

import java.io.BufferedReader
import java.io.File
import java.io.InputStreamReader
import java.net.InetAddress
import java.net.ServerSocket
import java.security.MessageDigest
import java.util.concurrent.atomic.AtomicBoolean
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class AppUpdateTest {
    @get:Rule
    val tmp = TemporaryFolder()

    private fun sha256(bytes: ByteArray): String = MessageDigest.getInstance("SHA-256")
        .digest(bytes)
        .joinToString("") { "%02x".format(it) }

    @Test fun parse_accepts_a_valid_manifest_and_normalizes_sha() {
        val sha = "A".repeat(64)
        val raw = """{"versionCode":17,"versionName":"0.1.16","size":1234,"sha256":"$sha","path":"/app/ocd-board.apk"}"""
        val m = UpdateManifests.parse(raw)
        assertNotNull(m)
        assertEquals(17L, m!!.versionCode)
        assertEquals("0.1.16", m.versionName)
        assertEquals(1234L, m.size)
        assertEquals("a".repeat(64), m.sha256)
        assertEquals("/app/ocd-board.apk", m.path)
    }

    @Test fun parse_ignores_unknown_fields() {
        val sha = "a".repeat(64)
        val raw =
            """{"versionCode":17,"versionName":"0.1.16","size":1234,"sha256":"$sha",""" +
                """"path":"/app/ocd-board.apk","commit":"0123456789abcdef0123456789abcdef01234567"}"""
        val m = UpdateManifests.parse(raw)
        assertNotNull(m)
        assertEquals(17L, m!!.versionCode)
        assertEquals("/app/ocd-board.apk", m.path)
    }

    @Test fun parse_rejects_bad_paths_and_malformed_fields() {
        val goodSha = "a".repeat(64)
        val bads = listOf(
            "{}",
            "not json",
            """{"versionCode":0,"versionName":"0.1.16","size":10,"sha256":"$goodSha","path":"/app/ocd-board.apk"}""",
            """{"versionCode":17,"versionName":" ","size":10,"sha256":"$goodSha","path":"/app/ocd-board.apk"}""",
            """{"versionCode":17,"versionName":"0.1.16","size":0,"sha256":"$goodSha","path":"/app/ocd-board.apk"}""",
            """{"versionCode":17,"versionName":"0.1.16","size":10,"sha256":"short","path":"/app/ocd-board.apk"}""",
            """{"versionCode":17,"versionName":"0.1.16","size":10,"sha256":"$goodSha","path":"/evil/ocd-board.apk"}""",
            """{"versionCode":17,"versionName":"0.1.16","size":10,"sha256":"$goodSha","path":"/app/../ocd-board.apk"}""",
            """{"versionCode":17,"versionName":"0.1.16","size":10,"sha256":"$goodSha","path":"/app/ocd-board.txt"}""",
            """{"versionCode":17,"versionName":"0.1.16","size":10,"sha256":"$goodSha","path":"https://evil.test/app/a.apk"}""",
        )
        for (raw in bads) {
            assertNull("should reject $raw", UpdateManifests.parse(raw))
        }
    }

    @Test fun isNewer_compares_version_codes_strictly() {
        val m = UpdateManifest(17, "0.1.16", 100, "a".repeat(64), "/app/ocd-board.apk")
        assertTrue(UpdateManifests.isNewer(m, 16))
        assertFalse(UpdateManifests.isNewer(m, 17))
        assertFalse(UpdateManifests.isNewer(m, 18))
        assertFalse(UpdateManifests.isNewer(null, 16))
    }

    @Test fun signers_require_non_empty_identical_key_sets() {
        val a = Signers.fingerprints(listOf("cert-a".toByteArray()))
        val a2 = Signers.fingerprints(listOf("cert-a".toByteArray()))
        val b = Signers.fingerprints(listOf("cert-b".toByteArray()))
        assertTrue(Signers.same(a, a2))
        assertFalse(Signers.same(a, b))
        assertFalse(Signers.same(emptySet(), emptySet()))
    }

    @Test fun blank_base_url_disables_all_network_calls() {
        val d = UpdateDownloader("")
        assertFalse(d.enabled)
        assertNull(d.fetchManifest())
        val m = UpdateManifest(17, "0.1.16", 4, sha256("test".toByteArray()), "/app/ocd-board.apk")
        try {
            d.download(m, tmp.newFolder("upd"))
            fail("expected UpdateError")
        } catch (_: UpdateError) {
            // expected
        }
    }

    @Test fun cleartext_http_base_url_is_refused_outside_test_loopback() {
        val d = UpdateDownloader("http://ocdarts.com")
        assertFalse(d.enabled)
        assertNull(d.fetchManifest())
        val m = UpdateManifest(17, "0.1.16", 4, sha256("test".toByteArray()), "/app/ocd-board.apk")
        try {
            d.download(m, tmp.newFolder("http-refused"))
            fail("expected UpdateError")
        } catch (_: UpdateError) {
            // expected
        }
    }

    @Test fun downloader_fetches_manifest_verifies_sha_and_reuses_cache() {
        val apkBytes = "fake-apk-payload-0.1.16".toByteArray()
        val sha = sha256(apkBytes)
        var apkHits = 0
        val manifestJson =
            """{"versionCode":17,"versionName":"0.1.16","size":${apkBytes.size},"sha256":"$sha","path":"/app/ocd-board.apk"}"""
        val manifestBody = manifestJson.toByteArray()
        val srv = fakeHttp { path ->
            when (path) {
                UpdateManifests.PATH -> 200 to manifestBody
                "/app/ocd-board.apk" -> {
                    apkHits += 1
                    200 to apkBytes
                }
                else -> 404 to ByteArray(0)
            }
        }
        try {
            val base = "http://127.0.0.1:${srv.port}"
            val dl = UpdateDownloader(base, allowCleartextLoopbackForTests = true)
            assertTrue(dl.enabled)
            val m = dl.fetchManifest()
            assertNotNull(m)
            val dir = tmp.newFolder("cache")
            val stale = File(dir, "ocd-board-15.apk").apply { writeText("old") }
            val first = dl.download(m!!, dir)
            assertTrue(first.isFile)
            assertFalse(stale.exists())
            assertEquals(1, apkHits)

            // Second download reuses the already-verified cached APK without hitting HTTP again.
            val second = dl.download(m, dir)
            assertEquals(first, second)
            assertEquals(1, apkHits)
        } finally {
            srv.stop()
        }
    }

    @Test fun downloader_deletes_corrupted_apk_on_sha_mismatch() {
        val apkBytes = "corrupted-payload".toByteArray()
        val srv = fakeHttp { path ->
            if (path == "/app/ocd-board.apk") 200 to apkBytes else 404 to ByteArray(0)
        }
        try {
            val dl = UpdateDownloader("http://127.0.0.1:${srv.port}", allowCleartextLoopbackForTests = true)
            val badManifest = UpdateManifest(17, "0.1.16", apkBytes.size.toLong(), "0".repeat(64), "/app/ocd-board.apk")
            val dir = tmp.newFolder("bad")
            try {
                dl.download(badManifest, dir)
                fail("expected sha mismatch error")
            } catch (e: UpdateError) {
                assertTrue(e.message!!.contains("does not match"))
            }
            assertTrue(dir.listFiles().orEmpty().isEmpty())
        } finally {
            srv.stop()
        }
    }

    private class FakeHttp(val port: Int, private val ss: ServerSocket, private val alive: AtomicBoolean) {
        fun stop() {
            alive.set(false)
            runCatching { ss.close() }
        }
    }

    private fun fakeHttp(route: (String) -> Pair<Int, ByteArray>): FakeHttp {
        val ss = ServerSocket(0, 16, InetAddress.getByName("127.0.0.1"))
        val alive = AtomicBoolean(true)
        Thread {
            while (alive.get()) {
                val sock = try {
                    ss.accept()
                } catch (_: Exception) {
                    break
                }
                try {
                    sock.use { s ->
                        val reader = BufferedReader(InputStreamReader(s.getInputStream()))
                        val reqLine = reader.readLine() ?: return@use
                        while (true) {
                            val h = reader.readLine()
                            if (h.isNullOrEmpty()) break
                        }
                        val path = reqLine.split(" ").getOrNull(1).orEmpty()
                        val (code, body) = route(path)
                        val out = s.getOutputStream()
                        out.write(
                            ("HTTP/1.1 $code OK\r\nContent-Length: ${body.size}\r\nConnection: close\r\n\r\n")
                                .toByteArray(Charsets.US_ASCII),
                        )
                        out.write(body)
                        out.flush()
                    }
                } catch (_: Exception) {
                    // client closed
                }
            }
        }.apply {
            isDaemon = true
            start()
        }
        return FakeHttp(ss.localPort, ss, alive)
    }
}
