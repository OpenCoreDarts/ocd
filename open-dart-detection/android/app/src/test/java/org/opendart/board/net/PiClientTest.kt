package org.opendart.board.net

import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.atomic.AtomicBoolean
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PiClientTest {
    @Test fun get_mode_parses_the_mode_switch_and_post_sends_json_content_type() {
        val srv = fakePi(mode = """{"mode":"autodarts","healthy":true,"detail":{}}""")
        try {
            val c = PiClient()
            assertEquals(ProbeResult.Mode("autodarts", true, false, null), c.mode("127.0.0.1", srv.port))
            c.postMode("127.0.0.1", "trainer", srv.port)
            assertEquals("application/json", srv.lastPostContentType)
            assertEquals("""{"mode":"trainer"}""", srv.lastPostBody)
        } finally {
            srv.stop()
        }
    }

    @Test fun power_posts_the_action_as_json_and_reads_the_boards_answer() {
        val ok = fakePi(mode = """{"power":"restart"}""")
        try {
            assertEquals(PowerPost.Accepted, PiClient().postPower("127.0.0.1", "restart", ok.port))
            assertEquals("application/json", ok.lastPostContentType)
            assertEquals("""{"action":"restart"}""", ok.lastPostBody)
        } finally {
            ok.stop()
        }
        for ((status, want) in listOf(404 to PowerPost.Unsupported, 409 to PowerPost.Busy)) {
            val srv = fakePi(postStatus = status, mode = "{}")
            try {
                assertEquals(want, PiClient().postPower("127.0.0.1", "shutdown", srv.port))
            } finally {
                srv.stop()
            }
        }
        assertTrue(PiClient().postPower("127.0.0.1", "shutdown", freePort()) is PowerPost.Failed)
        val pin = fakePi(
            postStatus = 403,
            mode = """{"error":"An admin approves this: enter your PIN.","code":"admin_pin"}""",
        )
        try {
            val got = PiClient().postPower("127.0.0.1", "shutdown", pin.port)
            assertTrue(got is PowerPost.NeedsAdmin)
            assertEquals(
                "An admin approves this: enter your PIN.",
                (got as PowerPost.NeedsAdmin).detail,
            )
        } finally {
            pin.stop()
        }
    }

    @Test
    fun `a pin goes with the power action and a wrong pin or a wait is said plainly`() {
        val ok = fakePi(mode = """{"power":"shutdown"}""")
        try {
            assertEquals(
                PowerPost.Accepted,
                PiClient().postPower("127.0.0.1", "shutdown", ok.port, null, "2580"),
            )
            assertEquals("""{"action":"shutdown","pin":"2580"}""", ok.lastPostBody)
            assertTrue(ok.lastRequestHead?.contains("2580") != true)
        } finally {
            ok.stop()
        }
        val wrong = fakePi(
            postStatus = 403,
            mode = """{"error":"Wrong PIN.","code":"wrong_pin","seconds":0}""",
        )
        try {
            assertEquals(
                PowerPost.WrongPin(PowerWords.WRONG),
                PiClient().postPower("127.0.0.1", "shutdown", wrong.port, null, "1357"),
            )
        } finally {
            wrong.stop()
        }
        val waiting = fakePi(
            postStatus = 403,
            mode = """{"error":"Wrong PIN. Try again in 45 seconds.","code":"wait","seconds":45}""",
        )
        try {
            assertEquals(
                PowerPost.Wait("Wrong PIN. Try again in 45 seconds.", 45),
                PiClient().postPower("127.0.0.1", "shutdown", waiting.port, null, "2580"),
            )
        } finally {
            waiting.stop()
        }
        val short = fakePi(mode = """{"power":"shutdown"}""")
        try {
            PiClient().postPower("127.0.0.1", "shutdown", short.port, null, "12")
            assertEquals("""{"action":"shutdown"}""", short.lastPostBody)
        } finally {
            short.stop()
        }
        assertEquals("Wrong PIN. Try again in 45 seconds.", PowerWords.wait(45))
        assertEquals("Wrong PIN. Try again in 1 minute.", PowerWords.wait(60))
        assertEquals("Wrong PIN. Try again in 5 minutes.", PowerWords.wait(300))
        assertEquals("Wrong PIN. Try again in 15 minutes.", PowerWords.wait(900))
        assertEquals("Wrong PIN. Try again in 60 minutes.", PowerWords.wait(3600))
    }

    @Test
    fun `a pin goes with the mode switch and a wrong pin or a wait is said plainly`() {
        val open = fakePi(mode = """{"mode":"trainer","healthy":false,"starting":true,"detail":{}}""")
        try {
            val got = PiClient().postMode("127.0.0.1", "trainer", open.port)
            assertTrue(got is ModePost.Ok)
            assertEquals("""{"mode":"trainer"}""", open.lastPostBody)
        } finally {
            open.stop()
        }
        val need = fakePi(
            postStatus = 403,
            mode = """{"error":"An admin approves this: enter your PIN.","code":"admin_pin"}""",
        )
        try {
            val got = PiClient().postMode("127.0.0.1", "off", need.port)
            assertTrue(got is ModePost.NeedsAdmin)
            assertEquals(
                "An admin approves this: enter your PIN.",
                (got as ModePost.NeedsAdmin).detail,
            )
            assertEquals("""{"mode":"off"}""", need.lastPostBody)
        } finally {
            need.stop()
        }
        val ok = fakePi(mode = """{"mode":"off","healthy":true,"detail":{}}""")
        try {
            val got = PiClient().postMode("127.0.0.1", "off", ok.port, null, "2580")
            assertTrue(got is ModePost.Ok)
            assertEquals("""{"mode":"off","pin":"2580"}""", ok.lastPostBody)
            assertTrue(ok.lastRequestHead?.contains("2580") != true)
        } finally {
            ok.stop()
        }
        val wrong = fakePi(
            postStatus = 403,
            mode = """{"error":"Wrong PIN.","code":"wrong_pin","seconds":0}""",
        )
        try {
            assertEquals(
                ModePost.WrongPin(PowerWords.WRONG),
                PiClient().postMode("127.0.0.1", "autodarts", wrong.port, null, "1357"),
            )
        } finally {
            wrong.stop()
        }
        val waiting = fakePi(
            postStatus = 403,
            mode = """{"error":"Wrong PIN. Try again in 45 seconds.","code":"wait","seconds":45}""",
        )
        try {
            assertEquals(
                ModePost.Wait("Wrong PIN. Try again in 45 seconds.", 45),
                PiClient().postMode("127.0.0.1", "trainer", waiting.port, null, "2580"),
            )
        } finally {
            waiting.stop()
        }
        val short = fakePi(mode = """{"mode":"trainer","healthy":false,"starting":true,"detail":{}}""")
        try {
            PiClient().postMode("127.0.0.1", "trainer", short.port, null, "12")
            assertEquals("""{"mode":"trainer"}""", short.lastPostBody)
        } finally {
            short.stop()
        }
    }

    @Test fun cameras_posts_the_state_as_json_and_reads_the_answer() {
        val ok = fakePi(mode = """{"camera_state":"asleep"}""")
        try {
            assertEquals(CamerasPost.Ok, PiClient().postCameras("127.0.0.1", "asleep", ok.port))
            assertEquals("application/json", ok.lastPostContentType)
            assertEquals("""{"state":"asleep"}""", ok.lastPostBody)
        } finally {
            ok.stop()
        }
        val refused = fakePi(postStatus = 409, mode = """{"detail":"a game is on","reason":"game"}""")
        try {
            assertEquals(CamerasPost.Refused("a game is on"), PiClient().postCameras("127.0.0.1", "asleep", refused.port))
        } finally {
            refused.stop()
        }
        val old = fakePi(postStatus = 404, mode = """{"error":"update the trainer to turn its cameras off"}""")
        try {
            assertEquals(CamerasPost.Unsupported, PiClient().postCameras("127.0.0.1", "on", old.port))
        } finally {
            old.stop()
        }
        assertTrue(PiClient().postCameras("127.0.0.1", "on", freePort()) is CamerasPost.Failed)
    }

    @Test fun a_409_is_busy_and_a_connection_refused_is_failed_within_the_timeout() {
        val srv = fakePi(postStatus = 409, mode = """{"mode":"switching","healthy":false,"detail":{}}""")
        try {
            assertTrue(PiClient().postMode("127.0.0.1", "trainer", srv.port) is ModePost.Busy)
        } finally {
            srv.stop()
        }
        val t0 = System.nanoTime()
        assertTrue(PiClient().postMode("127.0.0.1", "trainer", freePort()) is ModePost.Failed)
        assertTrue((System.nanoTime() - t0) / 1e6 < 1500)
    }
}

class DiscoveryTest {
    @Test fun scan_finds_a_mode_switch_pi_and_a_trainer_only_pi_and_reads_the_config_page_title() {
        val hostA = "10.1.0.1"
        val hostB = "10.1.0.2"
        val api = object : PiApi {
            override fun mode(host: String, port: Int) =
                if (host == hostA) ProbeResult.Mode("trainer", true, false, null) else ProbeResult.None
            override fun status(host: String, port: Int) = when (host) {
                hostA -> ProbeResult.Trainer("0.9.156")
                hostB -> ProbeResult.Trainer("0.9.140")
                else -> ProbeResult.None
            }
            override fun page(host: String, port: Int) = if (host == hostA) ProbeResult.Page("Dart Room") else ProbeResult.None
            override fun postMode(host: String, target: String, port: Int, adminToken: String?, pin: String?) = ModePost.Failed("not used")
        }
        val executor = java.util.concurrent.Executors.newFixedThreadPool(4)
        try {
            val found = scan(subnetOf(listOf(hostA, hostB)), api, parallelism = 32, executor = executor)
            assertEquals(2, found.size)
            assertEquals("Dart Room", found.first { it.host == hostA }.page?.title)
            assertNull(found.first { it.host == hostB }.mode)
        } finally {
            executor.shutdownNow()
        }
    }

    @Test fun a_dead_host_times_out_in_the_connect_budget() {
        val t0 = System.nanoTime()
        assertEquals(ProbeResult.None, PiClient(connectMs = 250).mode("10.255.255.1"))
        assertTrue((System.nanoTime() - t0) / 1e6 < 600)
    }

    @Test fun scan_runs_thirty_two_probes_at_a_time_over_both_passes() {
        val api = SleepingApi(100)
        val executor = java.util.concurrent.Executors.newFixedThreadPool(32)
        try {
            val t0 = System.nanoTime()
            assertTrue(scan(Subnet("10.0.0.1", 24), api, 32, executor).isEmpty())
            val secs = (System.nanoTime() - t0) / 1e9
            assertEquals(508, api.calls.get())
            assertTrue("took $secs s", secs in 1.4..3.0)
        } finally {
            executor.shutdownNow()
        }
    }
}

private class SleepingApi(private val sleepMs: Long) : PiApi {
    val calls = java.util.concurrent.atomic.AtomicInteger(0)
    private fun nap(): ProbeResult {
        calls.incrementAndGet()
        Thread.sleep(sleepMs)
        return ProbeResult.None
    }
    override fun mode(host: String, port: Int) = nap()
    override fun status(host: String, port: Int) = nap()
    override fun page(host: String, port: Int) = nap()
    override fun postMode(host: String, target: String, port: Int, adminToken: String?, pin: String?): ModePost {
        calls.incrementAndGet()
        return ModePost.Failed("no")
    }
}

private fun subnetOf(hosts: List<String>) = object : Subnet(hosts.first(), 32) {
    override fun hosts(): List<String> = hosts
}

private class FakePi(val mode: String, val postStatus: Int = 200) {
    var lastPostContentType: String? = null
    var lastPostBody: String? = null
    var lastRequestHead: String? = null
    private val open = AtomicBoolean(true)
    private val socket = ServerSocket(0, 50, InetAddress.getByName("127.0.0.1"))
    val port: Int = socket.localPort
    private val thread = Thread {
        while (open.get()) {
            val client = try {
                socket.accept()
            } catch (_: Exception) {
                break
            }
            try {
                serve(client)
            } catch (_: Exception) {
                client.close()
            }
        }
    }.also {
        it.isDaemon = true
        it.start()
    }

    private fun serve(client: Socket) {
        client.use { s ->
            val input = s.getInputStream()
            val headerBytes = ArrayList<Byte>()
            while (true) {
                val b = input.read()
                if (b < 0) return
                headerBytes += b.toByte()
                val n = headerBytes.size
                if (n >= 4 &&
                    headerBytes[n - 4] == '\r'.code.toByte() &&
                    headerBytes[n - 3] == '\n'.code.toByte() &&
                    headerBytes[n - 2] == '\r'.code.toByte() &&
                    headerBytes[n - 1] == '\n'.code.toByte()
                ) {
                    break
                }
            }
            val head = String(headerBytes.toByteArray(), Charsets.ISO_8859_1)
            lastRequestHead = head
            val method = head.substringBefore(' ')
            val length = head.lineSequence()
                .firstOrNull { it.startsWith("Content-Length:", ignoreCase = true) }
                ?.substringAfter(':')?.trim()?.toIntOrNull() ?: 0
            val contentType = head.lineSequence()
                .firstOrNull { it.startsWith("Content-Type:", ignoreCase = true) }
                ?.substringAfter(':')?.trim()
            val body = ByteArray(length)
            var read = 0
            while (read < length) {
                val n = input.read(body, read, length - read)
                if (n < 0) break
                read += n
            }
            val payload = mode.toByteArray()
            val status = if (method == "POST") postStatus else 200
            if (method == "POST") {
                lastPostContentType = contentType
                lastPostBody = String(body, Charsets.UTF_8)
            }
            val response = "HTTP/1.1 $status OK\r\nContent-Length: ${payload.size}\r\nConnection: close\r\n\r\n"
            val out = s.getOutputStream()
            out.write(response.toByteArray(Charsets.ISO_8859_1))
            out.write(payload)
            out.flush()
        }
    }

    fun stop() {
        open.set(false)
        socket.close()
    }
}

private fun fakePi(mode: String, postStatus: Int = 200) = FakePi(mode, postStatus)

private fun freePort(): Int = ServerSocket(0).use { it.localPort }
