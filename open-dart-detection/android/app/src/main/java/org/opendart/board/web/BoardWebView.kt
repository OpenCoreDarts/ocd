package org.opendart.board.web

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Bitmap
import android.net.Uri
import android.view.View
import android.view.ViewGroup
import android.webkit.JsResult
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import org.opendart.board.R

object BoardWebView {
    @SuppressLint("SetJavaScriptEnabled")
    fun create(
        ctx: Context,
        onMainFrameError: (url: String, code: Int) -> Unit,
        onRenderGone: (WebView) -> Unit,
        onFileChooser: (android.webkit.ValueCallback<Array<Uri>>) -> Boolean,
        onIntentUrl: (String) -> Boolean,
        onPageFinished: (url: String) -> Unit = {},
    ): WebView {
        val web = WebView(ctx)
        configure(web, onMainFrameError, onRenderGone, onFileChooser, onIntentUrl, onPageFinished)
        return web
    }

    /**
     * The app says who it is: ` OCDBoard/<version>` after the WebView's own user agent. The
     * trainer page reads it (the trainer hides its Fullscreen button on it), so a change
     * for the app can ship with the trainer instead of as a script patched into its page.
     */
    const val UA_TOKEN: String = "OCDBoard"

    fun userAgent(base: String?): String {
        val own = "$UA_TOKEN/${org.opendart.board.BuildConfig.VERSION_NAME}"
        val kept = base.orEmpty().split(' ').filter { it.isNotEmpty() && !it.startsWith("$UA_TOKEN/") }
        return (kept + own).joinToString(" ")
    }

    @SuppressLint("SetJavaScriptEnabled")
    fun configure(
        web: WebView,
        onMainFrameError: (url: String, code: Int) -> Unit,
        onRenderGone: (WebView) -> Unit,
        onFileChooser: (android.webkit.ValueCallback<Array<Uri>>) -> Boolean,
        onIntentUrl: (String) -> Boolean,
        onPageFinished: (url: String) -> Unit = {},
    ) {
        web.settings.javaScriptEnabled = true
        web.settings.domStorageEnabled = true
        web.settings.userAgentString = userAgent(web.settings.userAgentString)
        web.settings.setSupportZoom(false)
        web.settings.builtInZoomControls = false
        web.settings.displayZoomControls = false
        web.webViewClient = object : WebViewClient() {
            private var lastBoardUrl: String? = null

            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean =
                decide(request.url?.toString().orEmpty(), request.isForMainFrame)

            @Deprecated("Android < 24")
            override fun shouldOverrideUrlLoading(view: WebView, url: String): Boolean = decide(url, mainFrame = true)

            private fun decide(url: String, mainFrame: Boolean): Boolean {
                // The recap shim's download: the WebView routes it to the DownloadListener, and
                // Chromium never lets a page navigate the top frame to a data: URL.
                if (url.startsWith("data:")) return false
                if (url.startsWith("intent:")) {
                    onIntentUrl(url)
                    return true
                }
                if (mainFrame) {
                    if (!isBoardPage(url)) {
                        onIntentUrl(url)
                        return true
                    }
                    return false
                }
                if (!cleartextAllowed(url)) {
                    onIntentUrl(url)
                    return true
                }
                return false
            }

            override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
                if (request.isForMainFrame) onMainFrameError(request.url?.toString().orEmpty(), error.errorCode)
            }

            override fun onPageStarted(view: WebView, url: String?, favicon: Bitmap?) {
                val page = url.orEmpty()
                if (isBoardPage(page)) {
                    lastBoardUrl = page
                    return
                }
                // about:blank and data: are not a site the kiosk can be sent to.
                if (page.isEmpty() || page == "about:blank" || page.startsWith("data:")) return
                // A redirect or a navigation the override did not see must not stay on screen.
                view.stopLoading()
                val board = lastBoardUrl
                if (board != null) {
                    view.loadUrl(board)
                } else {
                    // No board page has started yet, so there is nothing to return to.
                    // The same path as a board that cannot be reached shows the mode card.
                    onMainFrameError(page, WebViewClient.ERROR_UNKNOWN)
                }
            }

            override fun onPageFinished(view: WebView, url: String) {
                onPageFinished(url)
            }

            override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
                (view.parent as? ViewGroup)?.removeView(view)
                onRenderGone(view)
                return true
            }
        }
        web.webChromeClient = object : WebChromeClient() {
            private var custom: View? = null
            private var customCallback: CustomViewCallback? = null

            override fun onShowCustomView(view: View, callback: CustomViewCallback) {
                custom = view
                customCallback = callback
                (web.parent as? FrameLayout)?.addView(
                    view,
                    FrameLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.MATCH_PARENT,
                    ),
                )
            }

            override fun onHideCustomView() {
                (custom?.parent as? ViewGroup)?.removeView(custom)
                customCallback?.onCustomViewHidden()
                custom = null
                customCallback = null
            }

            override fun onJsAlert(view: WebView, url: String, message: String, result: JsResult): Boolean {
                MaterialAlertDialogBuilder(view.context)
                    .setMessage(message)
                    .setPositiveButton(android.R.string.ok) { _, _ -> result.confirm() }
                    .setOnCancelListener { result.cancel() }
                    .show()
                return true
            }

            override fun onJsConfirm(view: WebView, url: String, message: String, result: JsResult): Boolean {
                MaterialAlertDialogBuilder(view.context)
                    .setMessage(message)
                    .setPositiveButton(android.R.string.ok) { _, _ -> result.confirm() }
                    .setNegativeButton(android.R.string.cancel) { _, _ -> result.cancel() }
                    .setOnCancelListener { result.cancel() }
                    .show()
                return true
            }

            override fun onShowFileChooser(
                webView: WebView,
                filePathCallback: android.webkit.ValueCallback<Array<Uri>>,
                fileChooserParams: FileChooserParams,
            ): Boolean {
                if (!isBoardPage(webView.url.orEmpty())) {
                    filePathCallback.onReceiveValue(null)
                    return true
                }
                return onFileChooser(filePathCallback)
            }

            // No page in this app gets the camera or the microphone: the board's own page
            // has no camera share. The app holds the camera only for its own native scanner,
            // never for a page. Said out loud rather than left to the WebView's default, so a
            // later change has to remove this on purpose.
            override fun onPermissionRequest(request: android.webkit.PermissionRequest) {
                request.deny()
            }
        }
    }

    /**
     * Trainer view only, and only for a board page. Installs the page-side shim and the
     * view's DownloadListener that receives the shim's `data:` URL — no JavaScript interface,
     * which Play Protect flags in an app that permits cleartext — plus [InAppPage.JS], which
     * hides the trainer's Fullscreen button. Returns true when the shim is installed at document start; otherwise the caller
     * evaluates [RecapShareShim.JS] in `onPageFinished`.
     */
    fun installRecapShim(web: WebView, pageUrl: String): Boolean {
        if (!isBoardPage(pageUrl)) {
            web.setDownloadListener(null)
            return false
        }
        val appCtx = web.context.applicationContext
        web.setDownloadListener { url, _, _, _, _ ->
            if (url != null && url.startsWith("data:")) RecapShareShim.saveDataUrl(appCtx, url)
        }
        if (!documentStartSupported()) return false
        val origin = originOf(pageUrl)
        if (web.getTag(R.id.tag_recap_shim) == origin) return true
        return try {
            // In-app page first: it is safe to run twice, so a failure on the second call (which
            // sends the caller to the onPageFinished fallback) cannot install the recap shim twice.
            WebViewCompat.addDocumentStartJavaScript(web, InAppPage.JS, setOf(origin))
            WebViewCompat.addDocumentStartJavaScript(web, RecapShareShim.JS, setOf(origin))
            web.setTag(R.id.tag_recap_shim, origin)
            true
        } catch (_: Throwable) {
            false
        }
    }

    fun recapShimOnPageFinished(web: WebView, pageUrl: String, documentStartInstalled: Boolean) {
        if (documentStartInstalled) return
        if (!isBoardPage(pageUrl)) return
        web.evaluateJavascript(InAppPage.JS, null)
        web.evaluateJavascript(RecapShareShim.JS, null)
    }

    private fun documentStartSupported(): Boolean = try {
        WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)
    } catch (_: Throwable) {
        false
    }

    private fun originOf(url: String): String {
        val uri = Uri.parse(url)
        val port = if (uri.port == -1) "" else ":${uri.port}"
        return "${uri.scheme}://${uri.host}$port"
    }
}
