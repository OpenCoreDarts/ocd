package org.opendart.board.web

import android.net.Uri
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

internal fun originOf(url: String): String {
    val uri = Uri.parse(url)
    val port = if (uri.port == -1) "" else ":${uri.port}"
    return "${uri.scheme}://${uri.host}$port"
}
