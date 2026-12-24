package org.opendart.board.state

import android.content.Context
import org.opendart.board.net.isPrivateIp

data class RememberedPi(val host: String, val savedAt: Long, val hasSwitch: Boolean, val hasTrainer: Boolean, val pageTitle: String?)

interface RememberedStore {
    fun load(): RememberedPi?
    fun save(p: RememberedPi)
    fun clear()
}

class MemoryRememberedStore : RememberedStore {
    private var value: RememberedPi? = null
    override fun load(): RememberedPi? = value
    override fun save(p: RememberedPi) {
        value = p
    }
    override fun clear() {
        value = null
    }
}

class PrefsRememberedStore(context: Context) : RememberedStore {
    private val prefs = context.getSharedPreferences("ocd_board", Context.MODE_PRIVATE)

    override fun load(): RememberedPi? {
        val host = prefs.getString(KEY_HOST, null) ?: return null
        return RememberedPi(
            host = host,
            savedAt = prefs.getLong(KEY_SAVED_AT, 0),
            hasSwitch = prefs.getBoolean(KEY_SWITCH, false),
            hasTrainer = prefs.getBoolean(KEY_TRAINER, false),
            pageTitle = prefs.getString(KEY_TITLE, null),
        )
    }

    override fun save(p: RememberedPi) {
        prefs.edit()
            .putString(KEY_HOST, p.host)
            .putLong(KEY_SAVED_AT, p.savedAt)
            .putBoolean(KEY_SWITCH, p.hasSwitch)
            .putBoolean(KEY_TRAINER, p.hasTrainer)
            .putString(KEY_TITLE, p.pageTitle)
            .commit()
    }

    override fun clear() {
        prefs.edit().clear().commit()
    }

    private companion object {
        const val KEY_HOST = "host"
        const val KEY_SAVED_AT = "savedAt"
        const val KEY_SWITCH = "hasSwitch"
        const val KEY_TRAINER = "hasTrainer"
        const val KEY_TITLE = "pageTitle"
    }
}

/** A typed address wins. Otherwise the remembered host. Neither means scan. */
fun nextCandidate(remembered: RememberedPi?, typed: String?): String? {
    val typedHost = typed?.trim()?.takeIf { it.isNotEmpty() }
    if (typedHost != null) return typedHost
    return remembered?.host
}

/**
 * Trims, accepts a dotted IPv4 (or `host:port`, keeping the host) inside a private range.
 * Anything else is null.
 */
fun acceptTypedAddress(text: String): String? {
    val trimmed = text.trim()
    if (trimmed.isEmpty()) return null
    val host = trimmed.substringBefore(':').trim()
    if (!IPV4.matches(host)) return null
    val privateHost = try {
        isPrivateIp(host)
    } catch (_: Exception) {
        return null
    }
    if (!privateHost) return null
    return host
}

private val IPV4 = Regex("""\d{1,3}(?:\.\d{1,3}){3}""")
