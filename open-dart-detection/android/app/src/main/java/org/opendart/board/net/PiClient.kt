package org.opendart.board.net

import java.net.HttpURLConnection
import java.net.URL

interface PiApi {
    fun mode(host: String, port: Int = 8090): ProbeResult
    fun status(host: String, port: Int = 8788): ProbeResult
    fun page(host: String, port: Int = 8080): ProbeResult

    /** `adminToken` is sent as `X-OCD-Admin` when the board has a PIN and this app has one.
     *  `pin` is the other way: 4 to 6 digits, sent in the body, never logged. */
    fun postMode(host: String, target: String, port: Int = 8090, adminToken: String? = null, pin: String? = null): ModePost

    /** `action`: "shutdown" or "restart" (mode switch 0.5.3 or newer, `POST /api/power`).
     *  `adminToken` is sent as `X-OCD-Admin` when the board has a PIN and this app has one.
     *  `pin` is the other way: 4 to 6 digits, sent in the body, never logged. */
    fun postPower(host: String, action: String, port: Int = 8090, adminToken: String? = null, pin: String? = null): PowerPost =
        PowerPost.Unsupported

    /** `state`: "asleep" or "on" (mode switch 0.5.5 or newer, `POST /api/cameras`, camera standby). */
    fun postCameras(host: String, state: String, port: Int = 8090): CamerasPost = CamerasPost.Unsupported
}

sealed class CamerasPost {
    /** The trainer took it; `/api/mode` shows the new camera state on the next poll. */
    object Ok : CamerasPost()

    /** The trainer said not now (409): a game is on, or a calibration is running. */
    data class Refused(val detail: String) : CamerasPost()

    /** The mode service or the trainer is too old to have the command (404). */
    object Unsupported : CamerasPost()
    data class Failed(val detail: String) : CamerasPost()
}

sealed class PowerPost {
    /** The board took it; it goes down about a second later. */
    object Accepted : PowerPost()

    /** A mode switch is in progress — ask again when it is done. */
    object Busy : PowerPost()

    /** This board's mode service is too old to have the command (404). */
    object Unsupported : PowerPost()

    /** The board has an admin PIN. Say so in the board's own words; do not treat it as "busy". */
    data class NeedsAdmin(val detail: String) : PowerPost()

    /** The PIN was wrong. [detail] is the sentence to show; the field stays for another try. */
    data class WrongPin(val detail: String) : PowerPost()

    /** Too many wrong PINs. [detail] is the sentence; [seconds] is how long the board said to wait. */
    data class Wait(val detail: String, val seconds: Int) : PowerPost()
    data class Failed(val detail: String) : PowerPost()
}

/** The words a PIN board says when it is asked to turn off or restart. */
object PowerWords {
    const val TURN_OFF = "This board has a PIN. Enter it to turn the board off."
    const val RESTART = "This board has a PIN. Enter it to restart the board."
    const val SWITCH = "This board has a PIN. Enter it to switch modes."
    const val WRONG = "Wrong PIN. Try again."
    const val FORM = "A PIN is 4 to 6 digits."

    fun wait(seconds: Int): String = when {
        seconds > 60 -> "Wrong PIN. Try again in ${(seconds + 59) / 60} minutes."
        seconds == 60 -> "Wrong PIN. Try again in 1 minute."
        else -> "Wrong PIN. Try again in ${seconds.coerceAtLeast(1)} seconds."
    }
}

sealed class ModePost {
    data class Ok(val mode: ProbeResult.Mode) : ModePost()
    data class Busy(val mode: ProbeResult.Mode) : ModePost()

    /** The board has an admin PIN. Say so in the board's own words; do not treat it as "busy". */
    data class NeedsAdmin(val detail: String) : ModePost()

    /** The PIN was wrong. [detail] is the sentence to show; the field stays for another try. */
    data class WrongPin(val detail: String) : ModePost()

    /** Too many wrong PINs. [detail] is the sentence; [seconds] is how long the board said to wait. */
    data class Wait(val detail: String, val seconds: Int) : ModePost()
    data class Failed(val detail: String) : ModePost()
}

class PiClient(private val connectMs: Int = 250, private val readMs: Int = 2500, private val postMs: Int = 60_000) : PiApi {
    override fun mode(host: String, port: Int): ProbeResult =
        get(host, port, "/api/mode", readMs)?.let { classifyModeJson(it) } ?: ProbeResult.None

    override fun status(host: String, port: Int): ProbeResult =
        get(host, port, "/status", readMs)?.let { classifyStatusJson(it) } ?: ProbeResult.None

    override fun page(host: String, port: Int): ProbeResult = get(host, port, "/", readMs)?.let { titleOf(it) } ?: ProbeResult.None

    override fun postMode(host: String, target: String, port: Int, adminToken: String?, pin: String?): ModePost = try {
        val conn = open(host, port, "/api/mode", postMs)
        conn.requestMethod = "POST"
        conn.doOutput = true
        conn.setRequestProperty("Content-Type", "application/json")
        conn.setRequestProperty("Accept", "application/json")
        if (!adminToken.isNullOrBlank()) conn.setRequestProperty("X-OCD-Admin", adminToken)
        val digits = pin?.takeIf { it.matches(Regex("^[0-9]{4,6}$")) }
        val body = if (digits == null) """{"mode":"$target"}""" else """{"mode":"$target","pin":"$digits"}"""
        conn.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }
        val code = conn.responseCode
        val text = readBody(conn, code)
        conn.disconnect()
        val mode = classifyModeJson(text) as? ProbeResult.Mode
        when {
            code == 409 -> ModePost.Busy(mode ?: ProbeResult.Mode("switching", false, false, null))
            code in 200..299 && mode != null -> ModePost.Ok(mode)
            code == 403 -> when (jsonCode(text)) {
                "admin_pin" -> ModePost.NeedsAdmin(detailOf(text) ?: PowerWords.SWITCH)
                "wrong_pin" -> ModePost.WrongPin(PowerWords.WRONG)
                "wait", "pin_wait" -> {
                    val seconds = jsonSeconds(text)
                    val said = if (seconds > 0) seconds else 1
                    ModePost.Wait(detailOf(text) ?: PowerWords.wait(said), seconds)
                }
                else -> ModePost.Failed(detailOf(text) ?: text.ifBlank { "http $code" })
            }
            else -> ModePost.Failed(mode?.reason ?: text.ifBlank { "http $code" })
        }
    } catch (e: Exception) {
        ModePost.Failed(e.message ?: e.javaClass.simpleName)
    }

    override fun postPower(host: String, action: String, port: Int, adminToken: String?, pin: String?): PowerPost = try {
        val conn = open(host, port, "/api/power", readMs)
        conn.requestMethod = "POST"
        conn.doOutput = true
        conn.setRequestProperty("Content-Type", "application/json")
        conn.setRequestProperty("Accept", "application/json")
        if (!adminToken.isNullOrBlank()) conn.setRequestProperty("X-OCD-Admin", adminToken)
        val digits = pin?.takeIf { it.matches(Regex("^[0-9]{4,6}$")) }
        val payload = if (digits == null) """{"action":"$action"}""" else """{"action":"$action","pin":"$digits"}"""
        conn.outputStream.use { it.write(payload.toByteArray(Charsets.UTF_8)) }
        val code = conn.responseCode
        val text = readBody(conn, code)
        conn.disconnect()
        when (code) {
            in 200..299 -> PowerPost.Accepted
            404 -> PowerPost.Unsupported
            409 -> PowerPost.Busy
            403 -> when (jsonCode(text)) {
                "admin_pin" -> PowerPost.NeedsAdmin(detailOf(text) ?: PowerWords.TURN_OFF)
                "wrong_pin" -> PowerPost.WrongPin(PowerWords.WRONG)
                "wait", "pin_wait" -> {
                    val seconds = jsonSeconds(text)
                    val said = if (seconds > 0) seconds else 1
                    PowerPost.Wait(detailOf(text) ?: PowerWords.wait(said), seconds)
                }
                else -> PowerPost.Failed(detailOf(text) ?: text.ifBlank { "http $code" })
            }
            else -> PowerPost.Failed(detailOf(text) ?: text.ifBlank { "http $code" })
        }
    } catch (e: Exception) {
        PowerPost.Failed(e.message ?: e.javaClass.simpleName)
    }

    override fun postCameras(host: String, state: String, port: Int): CamerasPost = try {
        val conn = open(host, port, "/api/cameras", postMs)
        conn.requestMethod = "POST"
        conn.doOutput = true
        conn.setRequestProperty("Content-Type", "application/json")
        conn.setRequestProperty("Accept", "application/json")
        conn.outputStream.use { it.write("""{"state":"$state"}""".toByteArray(Charsets.UTF_8)) }
        val code = conn.responseCode
        val text = readBody(conn, code)
        conn.disconnect()
        when (code) {
            in 200..299 -> CamerasPost.Ok
            404 -> CamerasPost.Unsupported
            409 -> CamerasPost.Refused(detailOf(text) ?: "not now")
            else -> CamerasPost.Failed(detailOf(text) ?: text.ifBlank { "http $code" })
        }
    } catch (e: Exception) {
        CamerasPost.Failed(e.message ?: e.javaClass.simpleName)
    }

    private fun jsonCode(text: String): String? = try {
        org.json.JSONObject(text).optString("code").takeIf { it.isNotBlank() }
    } catch (_: Exception) {
        null
    }

    private fun jsonSeconds(text: String): Int = try {
        val j = org.json.JSONObject(text)
        if (j.has("seconds")) j.optInt("seconds") else j.optInt("wait_s")
    } catch (_: Exception) {
        0
    }

    /** The `detail` (trainer) or `error` (mode switch) of a JSON answer, if it has one. */
    private fun detailOf(text: String): String? = try {
        val j = org.json.JSONObject(text)
        listOf("detail", "error").firstNotNullOfOrNull { k -> j.optString(k).takeIf { it.isNotBlank() } }
    } catch (_: Exception) {
        null
    }

    private fun get(host: String, port: Int, path: String, read: Int): String? = try {
        val conn = open(host, port, path, read)
        conn.requestMethod = "GET"
        conn.setRequestProperty("Accept", "application/json")
        val code = conn.responseCode
        val text = if (code in 200..299) readBody(conn, code) else null
        conn.disconnect()
        text
    } catch (_: Exception) {
        null
    }

    private fun open(host: String, port: Int, path: String, read: Int): HttpURLConnection {
        val conn = URL("http://$host:$port$path").openConnection() as HttpURLConnection
        conn.connectTimeout = connectMs
        conn.readTimeout = read
        conn.instanceFollowRedirects = false
        return conn
    }

    private fun readBody(conn: HttpURLConnection, code: Int): String {
        val stream = if (code >= 400) conn.errorStream else conn.inputStream
        return stream?.bufferedReader()?.use { it.readText() }.orEmpty()
    }
}
