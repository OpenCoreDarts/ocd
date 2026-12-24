package org.opendart.board.net

import org.json.JSONObject

sealed class ProbeResult {
    /** `cameras`: the trainer's camera standby state from `detail.camera_state` (on, asleep, waking,
     *  failed); null when the board is not in trainer mode or its trainer predates camera standby. */
    data class Mode(val mode: String, val healthy: Boolean, val starting: Boolean, val reason: String?, val cameras: String? = null) :
        ProbeResult()

    data class Trainer(val version: String) : ProbeResult()
    data class Page(val title: String) : ProbeResult()
    object None : ProbeResult()
}

/** The mode switch's `GET /api/mode`. A missing `starting` key is false — only trainer bodies carry it. */
fun classifyModeJson(body: String): ProbeResult {
    val json = try {
        JSONObject(body)
    } catch (_: Exception) {
        return ProbeResult.None
    }
    if (!json.has("mode") || json.isNull("mode")) return ProbeResult.None
    val mode = json.optString("mode")
    if (mode.isEmpty()) return ProbeResult.None
    val healthy = json.optBoolean("healthy", false)
    val starting = json.has("starting") && !json.isNull("starting") && json.optBoolean("starting", false)
    val detail = json.optJSONObject("detail")
    val reason = if (detail != null && detail.has("reason") && !detail.isNull("reason")) {
        detail.optString("reason").takeIf { it.isNotEmpty() }
    } else {
        null
    }
    val cameras = if (detail != null && detail.has("camera_state") && !detail.isNull("camera_state")) {
        detail.optString("camera_state").takeIf { it.isNotEmpty() }
    } else {
        null
    }
    return ProbeResult.Mode(mode, healthy, starting, reason, cameras)
}

/** Trainer `GET /status`. `version` is the deb; `mode` here is the game and is ignored. */
fun classifyStatusJson(body: String): ProbeResult {
    val json = try {
        JSONObject(body)
    } catch (_: Exception) {
        return ProbeResult.None
    }
    if (!json.has("version") || json.isNull("version")) return ProbeResult.None
    val version = json.optString("version")
    if (version.isEmpty()) return ProbeResult.None
    return ProbeResult.Trainer(version)
}

fun titleOf(html: String): ProbeResult {
    val match = TITLE.find(html) ?: return ProbeResult.None
    val title = match.groupValues[1].trim()
    if (title.isEmpty()) return ProbeResult.None
    return ProbeResult.Page(title)
}

private val TITLE = Regex("(?is)<title>(.*?)</title>")
