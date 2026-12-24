package org.opendart.board.update

import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import org.json.JSONObject

/**
 * In-app updater for OCD Board.
 *
 * Official signed builds check `<UPDATE_BASE_URL>/app/ocd-board-version.json` (written by CI
 * beside `/app/ocd-board.apk` and only for a signed release). Source / DIY builds leave
 * `UPDATE_BASE_URL` blank so the updater stays dormant.
 *
 * Everything fails closed: a malformed manifest offers nothing, and a download whose size,
 * SHA-256, package name or signing key differs from what was announced is deleted.
 */
data class UpdateManifest(val versionCode: Long, val versionName: String, val size: Long, val sha256: String, val path: String)

object UpdateManifests {
    const val PATH = "/app/ocd-board-version.json"
    private val HEX64 = Regex("^[0-9a-f]{64}$")
    private val SAFE_PATH = Regex("^/app/[A-Za-z0-9._-]+\\.apk$")

    /** The version file, or null when any field is missing or fails validation. */
    fun parse(json: String): UpdateManifest? = try {
        val o = JSONObject(json)
        val code = o.getLong("versionCode")
        val name = o.getString("versionName").trim()
        val size = o.getLong("size")
        val sha = o.getString("sha256").trim().lowercase()
        val path = o.getString("path").trim()
        if (code <= 0 ||
            name.isEmpty() ||
            size <= 0 ||
            !HEX64.matches(sha) ||
            !SAFE_PATH.matches(path) ||
            ".." in path
        ) {
            null
        } else {
            UpdateManifest(code, name, size, sha, path)
        }
    } catch (_: Exception) {
        null
    }

    /** True when [m] is a newer build than the one installed. */
    fun isNewer(m: UpdateManifest?, installedCode: Long): Boolean = m != null && m.versionCode > installedCode
}

class UpdateError(message: String) : Exception(message)

/** Downloads the version manifest and APK from [baseUrl]. Blank [baseUrl] disables all network calls. */
open class UpdateDownloader(
    private val baseUrl: String,
    private val connectTimeoutMs: Int = 5_000,
    private val readTimeoutMs: Int = 15_000,
    private val allowCleartextLoopbackForTests: Boolean = false,
) {
    private val cleanBase: String = baseUrl.trim().trimEnd('/')

    private val schemeAllowed: Boolean
        get() = cleanBase.startsWith("https://", ignoreCase = true) ||
            (allowCleartextLoopbackForTests && cleanBase.startsWith("http://127.0.0.1:"))

    open val enabled: Boolean get() = cleanBase.isNotEmpty() && schemeAllowed

    /** The published version file, or null (disabled, offline, missing, malformed). */
    open fun fetchManifest(): UpdateManifest? {
        if (!enabled) return null
        return try {
            val conn = open(cleanBase + UpdateManifests.PATH)
            try {
                if (conn.responseCode != HttpURLConnection.HTTP_OK) return null
                val raw = conn.inputStream.use { input ->
                    val buf = ByteArray(MAX_MANIFEST_BYTES + 1)
                    var total = 0
                    while (total < buf.size) {
                        val n = input.read(buf, total, buf.size - total)
                        if (n < 0) break
                        total += n
                    }
                    if (total > MAX_MANIFEST_BYTES) return null
                    String(buf, 0, total, Charsets.UTF_8)
                }
                UpdateManifests.parse(raw)
            } finally {
                conn.disconnect()
            }
        } catch (_: Exception) {
            null
        }
    }

    /**
     * Downloads [m]'s APK into [dir] and returns the verified file. Reuses an already-downloaded
     * file if its size and SHA-256 still match [m]. Throws [UpdateError] on any failure or mismatch
     * and deletes the partial file.
     */
    open fun download(m: UpdateManifest, dir: File, progress: (Long, Long) -> Unit = { _, _ -> }): File {
        if (!enabled) throw UpdateError("updates are not configured for this build")
        dir.mkdirs()
        val dest = File(dir, "ocd-board-${m.versionCode}.apk")
        val part = File(dir, dest.name + ".part")
        part.delete()
        if (dest.isFile && dest.length() == m.size && sha256(dest) == m.sha256) {
            progress(m.size, m.size)
            return dest
        }
        dir.listFiles()?.filter { it != dest && it.name.startsWith("ocd-board-") }?.forEach { it.delete() }
        val digest = MessageDigest.getInstance("SHA-256")
        var got = 0L
        try {
            val conn = open(cleanBase + m.path)
            try {
                if (conn.responseCode != HttpURLConnection.HTTP_OK) {
                    throw UpdateError("the download failed (${conn.responseCode})")
                }
                conn.inputStream.use { input ->
                    part.outputStream().use { out ->
                        val buf = ByteArray(64 * 1024)
                        while (true) {
                            val n = input.read(buf)
                            if (n < 0) break
                            got += n
                            if (got > m.size) throw UpdateError("the download is larger than announced")
                            digest.update(buf, 0, n)
                            out.write(buf, 0, n)
                            progress(got, m.size)
                        }
                    }
                }
            } finally {
                conn.disconnect()
            }
        } catch (e: UpdateError) {
            part.delete()
            throw e
        } catch (_: Exception) {
            part.delete()
            throw UpdateError("the download stopped — check the connection and try again")
        }
        if (got != m.size) {
            part.delete()
            throw UpdateError("the download is incomplete")
        }
        val sha = digest.digest().joinToString("") { "%02x".format(it) }
        if (sha != m.sha256) {
            part.delete()
            throw UpdateError("the download does not match the published app")
        }
        dest.delete()
        if (!part.renameTo(dest)) {
            part.delete()
            throw UpdateError("the download could not be saved")
        }
        return dest
    }

    private fun open(url: String): HttpURLConnection {
        val conn = URL(url).openConnection() as HttpURLConnection
        conn.requestMethod = "GET"
        conn.connectTimeout = connectTimeoutMs
        conn.readTimeout = readTimeoutMs
        conn.instanceFollowRedirects = false
        conn.useCaches = false
        return conn
    }

    private fun sha256(f: File): String {
        val d = MessageDigest.getInstance("SHA-256")
        f.inputStream().use { input ->
            val buf = ByteArray(64 * 1024)
            while (true) {
                val n = input.read(buf)
                if (n < 0) break
                d.update(buf, 0, n)
            }
        }
        return d.digest().joinToString("") { "%02x".format(it) }
    }

    companion object {
        private const val MAX_MANIFEST_BYTES = 16 * 1024
    }
}

/**
 * The signing key decides whether Android accepts an update. A file signed with another key would
 * only fail with "App not installed", so it is refused before the installer opens.
 */
object Signers {
    fun fingerprints(certs: List<ByteArray>): Set<String> =
        certs.map { c -> MessageDigest.getInstance("SHA-256").digest(c).joinToString("") { "%02x".format(it) } }.toSet()

    /** True only when both sides have keys and they are identical. */
    fun same(installed: Set<String>, archive: Set<String>): Boolean = installed.isNotEmpty() && installed == archive
}
