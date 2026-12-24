package org.opendart.board.web

import java.net.URI
import org.opendart.board.net.isPrivateIp

/** The trainer view's top frame stays on a board page: plain HTTP to a private address. */
fun isBoardPage(url: String): Boolean {
    val parsed = try {
        URI(url)
    } catch (_: Exception) {
        return false
    }
    val scheme = parsed.scheme?.lowercase() ?: return false
    if (scheme != "http") return false
    val host = parsed.host ?: return false
    return try {
        isPrivateIp(host)
    } catch (_: Exception) {
        false
    }
}
