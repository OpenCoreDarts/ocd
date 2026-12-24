package org.opendart.board.web

import java.net.URI
import org.opendart.board.net.isPrivateIp

/** Cleartext only for private ranges (including 100.64/10). HTTPS is always allowed. */
fun cleartextAllowed(url: String): Boolean {
    val parsed = try {
        URI(url)
    } catch (_: Exception) {
        return false
    }
    val scheme = parsed.scheme?.lowercase() ?: return false
    if (scheme == "https") return true
    if (scheme != "http") return false
    val host = parsed.host ?: return false
    return try {
        isPrivateIp(host)
    } catch (_: Exception) {
        false
    }
}
