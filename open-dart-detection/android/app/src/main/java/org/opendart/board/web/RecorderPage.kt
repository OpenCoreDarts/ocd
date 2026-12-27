package org.opendart.board.web

import java.net.URI

/**
 * The board's own recorder for a player's callout: https on the address the board's page came from,
 * with the key the board gave that page. It is the only https page this app shows itself.
 */
fun isRecorderPage(url: String, boardUrl: String?): Boolean {
    if (boardUrl == null || !isBoardPage(boardUrl)) return false
    val page = try {
        URI(url)
    } catch (_: Exception) {
        return false
    }
    return page.scheme == "https" &&
        page.userInfo == null &&
        page.host == URI(boardUrl).host &&
        page.path == "/" &&
        Regex("(^|&)k=[^&]").containsMatchIn(page.rawQuery.orEmpty())
}
