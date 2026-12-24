package org.opendart.board.web

import android.annotation.SuppressLint
import android.webkit.WebView
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import java.net.URI
import org.json.JSONObject
import org.opendart.board.R

/**
 * The live QR scanner's bridge: ONE method on the board's own page.
 *
 * The board page is plain http, so its browser gets no live camera and a code had to be
 * photographed. The page now asks the app:
 *
 *   window.OCDBoard.scanQr(requestId)                 the app opens [org.opendart.board.scan.ScanActivity]
 *   window.ocdBoardScanResult(requestId, result)      the app answers once:
 *       {ok: true, text} | {ok: false, reason: "cancel" | "denied" | "error"}
 *
 * Carried by a WebMessageListener (`window.OCDBoardScan`) whose allowed-origin rule is the board's
 * origin — the page the app loaded — so the platform never puts it on any other page; a message is
 * also taken only from that origin's main frame, and only in the one request shape. The app still
 * registers no JavaScript interface object (Play Protect flags that in an app that permits
 * cleartext; RecapShareShimTest holds that).
 * The page side is `trainer/ui/src/lib/live_scan.ts`.
 */
object ScanBridge {
    /** The message channel's name on the page. */
    const val CHANNEL = "OCDBoardScan"

    /** The page's function the answer is handed to (live_scan.ts RESULT_HOOK). */
    const val RESULT_HOOK = "ocdBoardScanResult"

    private val ID = Regex("^[A-Za-z0-9_-]{1,64}$")

    /**
     * Document-start page script, for the board's origin only: puts `window.OCDBoard.scanQr` on the
     * page where the channel exists (nowhere else), and hands the channel's answers to the page.
     */
    val JS: String = """
        (function () {
          var ch = window.$CHANNEL;
          if (!ch || (window.OCDBoard && window.OCDBoard.scanQr)) return;
          ch.onmessage = function (e) {
            var m;
            try { m = JSON.parse(e.data); } catch (err) { return; }
            if (m && typeof window.$RESULT_HOOK === 'function') window.$RESULT_HOOK(m.id, m.result);
          };
          window.OCDBoard = Object.freeze({
            scanQr: function (id) { ch.postMessage(JSON.stringify({ scanQr: String(id) })); }
          });
        })();
    """.trimIndent()

    sealed class Outcome {
        data class Text(val text: String) : Outcome()

        object Cancel : Outcome()

        object Denied : Outcome()

        object Error : Outcome()
    }

    /** The origin the bridge may be offered to: the board's page, plain HTTP to a private address. */
    fun boardOrigin(pageUrl: String): String? {
        if (!isBoardPage(pageUrl)) return null
        val u = try {
            URI(pageUrl)
        } catch (_: Exception) {
            return null
        }
        val scheme = u.scheme?.lowercase() ?: return null
        val host = u.host ?: return null
        val port = if (u.port == -1) "" else ":${u.port}"
        return "$scheme://$host$port"
    }

    /** A message counts only from the board's own origin and its main frame. */
    fun allowed(sourceOrigin: String?, isMainFrame: Boolean, boardOrigin: String?): Boolean =
        isMainFrame && boardOrigin != null && sourceOrigin != null && sourceOrigin == boardOrigin

    /** The request id of a `{"scanQr": "<id>"}` message, or null for anything else. */
    fun requestId(message: String?): String? {
        if (message == null || message.length > 256) return null
        val o = try {
            JSONObject(message)
        } catch (_: Exception) {
            return null
        }
        if (o.length() != 1 || !o.has("scanQr")) return null
        val id = o.opt("scanQr") as? String ?: return null
        return if (ID.matches(id)) id else null
    }

    /** The answer, as the JSON the page script reads. */
    fun resultMessage(id: String, outcome: Outcome): String {
        val result = JSONObject()
        when (outcome) {
            is Outcome.Text -> result.put("ok", true).put("text", outcome.text)
            Outcome.Cancel -> result.put("ok", false).put("reason", "cancel")
            Outcome.Denied -> result.put("ok", false).put("reason", "denied")
            Outcome.Error -> result.put("ok", false).put("reason", "error")
        }
        return JSONObject().put("id", id).put("result", result).toString()
    }

    /**
     * Put the bridge on the trainer view for [pageUrl]'s origin. Returns false (no bridge: the page
     * keeps its photo path) on a host that is not the board's, or on a WebView without message
     * listeners or document-start scripts. Installed once per origin.
     */
    @SuppressLint("RequiresFeature")
    fun install(web: WebView, pageUrl: String, onScan: (id: String, reply: (String) -> Unit) -> Unit): Boolean {
        val origin = boardOrigin(pageUrl) ?: return uninstall(web)
        if (!supported()) return false
        if (web.getTag(R.id.tag_scan_bridge) == origin) return true
        uninstall(web)
        return try {
            WebViewCompat.addWebMessageListener(web, CHANNEL, setOf(origin)) { _, message, sourceOrigin, isMainFrame, reply ->
                if (!allowed(sourceOrigin.toString().trimEnd('/'), isMainFrame, origin)) return@addWebMessageListener
                val id = requestId(message.data) ?: return@addWebMessageListener
                onScan(id) { answer -> reply.postMessage(answer) }
            }
            WebViewCompat.addDocumentStartJavaScript(web, JS, setOf(origin))
            web.setTag(R.id.tag_scan_bridge, origin)
            true
        } catch (_: Throwable) {
            false
        }
    }

    @SuppressLint("RequiresFeature")
    private fun uninstall(web: WebView): Boolean {
        if (web.getTag(R.id.tag_scan_bridge) != null) {
            try {
                WebViewCompat.removeWebMessageListener(web, CHANNEL)
            } catch (_: Throwable) {
            }
            web.setTag(R.id.tag_scan_bridge, null)
        }
        return false
    }

    private fun supported(): Boolean = try {
        WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER) &&
            WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)
    } catch (_: Throwable) {
        false
    }
}

/** The one scan in flight: its answer goes once, to the request that asked; a new one cancels it. */
class ScanRequests {
    private var pending: Pair<String, (String) -> Unit>? = null

    fun start(id: String, reply: (String) -> Unit) {
        pending?.let { (old, r) -> r(ScanBridge.resultMessage(old, ScanBridge.Outcome.Cancel)) }
        pending = id to reply
    }

    fun finish(outcome: ScanBridge.Outcome) {
        val (id, reply) = pending ?: return
        pending = null
        reply(ScanBridge.resultMessage(id, outcome))
    }
}
