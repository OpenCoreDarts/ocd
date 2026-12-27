package org.opendart.board.record

import android.Manifest
import android.annotation.SuppressLint
import android.content.pm.PackageManager
import android.net.http.SslError
import android.os.Bundle
import android.webkit.PermissionRequest
import android.webkit.RenderProcessGoneDetail
import android.webkit.SslErrorHandler
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import org.opendart.board.ui.fullScreen
import org.opendart.board.web.BoardWebView
import org.opendart.board.web.originOf

/**
 * A player records their own callout: the board's recorder page ([org.opendart.board.web.isRecorderPage])
 * on a screen of its own, over the board's page.
 *
 * It is apart from the board's page so that two things hold here and nowhere else in the app. This
 * page gets the microphone. And a certificate nobody vouches for is taken from this one address: the
 * board makes its own, because on a home network nobody else could, and a page needs https to be
 * given a microphone at all.
 */
class RecordActivity : AppCompatActivity() {
    companion object {
        const val EXTRA_URL = "org.opendart.board.record.URL"
        private val MICROPHONE = arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE)
    }

    internal lateinit var web: WebView
    private var asking: PermissionRequest? = null

    private val askMicrophone = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        val request = asking
        asking = null
        if (granted) request?.grant(MICROPHONE) else request?.deny()
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val url = intent.getStringExtra(EXTRA_URL).orEmpty()
        val origin = originOf(url)
        web = WebView(this)
        web.settings.javaScriptEnabled = true
        web.settings.userAgentString = BoardWebView.userAgent(web.settings.userAgentString)
        web.webViewClient = client(origin)
        web.webChromeClient = object : WebChromeClient() {
            override fun onPermissionRequest(request: PermissionRequest) = answer(request, origin)

            override fun onPermissionRequestCanceled(request: PermissionRequest) {
                asking = null
            }

            override fun onCloseWindow(window: WebView) = finish()
        }
        setContentView(web)
        fullScreen()
        web.loadUrl(url)
    }

    // Behind another app nothing may listen. Android's own question about the microphone is a pause.
    override fun onStop() {
        super.onStop()
        if (asking == null) finish()
    }

    override fun onDestroy() {
        web.destroy()
        super.onDestroy()
    }

    private fun answer(request: PermissionRequest, origin: String) {
        if (originOf(request.origin.toString()) != origin || MICROPHONE[0] !in request.resources) {
            request.deny()
        } else if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            request.grant(MICROPHONE)
        } else {
            asking = request
            askMicrophone.launch(Manifest.permission.RECORD_AUDIO)
        }
    }

    private fun client(origin: String) = object : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean = true

        @Deprecated("Android < 24")
        override fun shouldOverrideUrlLoading(view: WebView, url: String): Boolean = true

        @SuppressLint("WebViewClientOnReceivedSslError")
        override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, error: SslError) {
            if (originOf(error.url) == origin) handler.proceed() else handler.cancel()
        }

        // The board is away or its recorder is shut: the board's page underneath says what to do.
        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (request.isForMainFrame) finish()
        }

        override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
            finish()
            return true
        }
    }
}
