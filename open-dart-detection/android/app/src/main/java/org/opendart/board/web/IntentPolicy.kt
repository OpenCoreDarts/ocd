package org.opendart.board.web

import android.content.Intent
import android.net.Uri

/**
 * What a page link may launch outside the WebView. The trainer is plain HTTP on the LAN, so a
 * page link must never become an arbitrary Intent (component, package, selector, URI-grant flags
 * are all attacker-chosen in an `intent:` URL). Only two shapes leave the app:
 *  - `intent:` with action SEND → a fresh text/plain share sheet carrying SUBJECT and TEXT only;
 *  - http(s) off the LAN → ACTION_VIEW with CATEGORY_BROWSABLE (a browser).
 * Everything else returns null and is dropped.
 */
object IntentPolicy {
    fun safeIntent(url: String): Intent? {
        if (url.startsWith("intent:")) {
            val parsed = try {
                Intent.parseUri(url, Intent.URI_INTENT_SCHEME)
            } catch (_: Exception) {
                return null
            }
            if (parsed.action != Intent.ACTION_SEND) return null
            val send = Intent(Intent.ACTION_SEND).setType("text/plain")
            parsed.getStringExtra(Intent.EXTRA_SUBJECT)?.let { send.putExtra(Intent.EXTRA_SUBJECT, it) }
            parsed.getStringExtra(Intent.EXTRA_TEXT)?.let { send.putExtra(Intent.EXTRA_TEXT, it) }
            return Intent.createChooser(send, null)
        }
        val uri = Uri.parse(url)
        val scheme = uri.scheme?.lowercase() ?: return null
        if (scheme != "http" && scheme != "https") return null
        return Intent(Intent.ACTION_VIEW, uri).addCategory(Intent.CATEGORY_BROWSABLE)
    }
}
