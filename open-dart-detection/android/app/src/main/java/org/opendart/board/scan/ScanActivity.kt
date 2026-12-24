package org.opendart.board.scan

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.widget.Button
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.core.content.ContextCompat
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import org.opendart.board.R

/**
 * The live QR scanner: the board's page asks for it through
 * [org.opendart.board.web.ScanBridge]; this screen reads one code and hands its text back.
 *
 * The camera permission is asked here, when a scan starts, and nowhere else. It opens on the
 * front camera when there is one — a wall-mounted tablet's rear camera faces the wall —
 * and "Switch camera" takes the other. The text is never logged or stored: it can be
 * someone's 12 words.
 */
class ScanActivity : AppCompatActivity() {
    companion object {
        const val EXTRA_TEXT = "org.opendart.board.scan.TEXT"

        /** The camera permission was refused. */
        const val RESULT_DENIED = Activity.RESULT_FIRST_USER + 1

        /** The camera could not start. */
        const val RESULT_ERROR = Activity.RESULT_FIRST_USER + 2
    }

    private lateinit var preview: PreviewView
    private lateinit var analysis: ExecutorService
    private val done = AtomicBoolean(false)
    private var front = true
    private var provider: ProcessCameraProvider? = null

    private val askCamera = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) startCamera() else finishWith(RESULT_DENIED, null)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_scan)
        preview = findViewById(R.id.scan_preview)
        analysis = Executors.newSingleThreadExecutor()
        findViewById<Button>(R.id.scan_cancel).setOnClickListener { finishWith(Activity.RESULT_CANCELED, null) }
        findViewById<Button>(R.id.scan_switch).setOnClickListener {
            front = !front
            bind()
        }
        findViewById<TextView>(R.id.scan_hint).setText(R.string.scan_hint)
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
            startCamera()
        } else {
            askCamera.launch(Manifest.permission.CAMERA)
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        analysis.shutdown()
    }

    private fun startCamera() {
        val future = ProcessCameraProvider.getInstance(this)
        future.addListener({
            provider = try {
                future.get()
            } catch (_: Exception) {
                finishWith(RESULT_ERROR, null)
                return@addListener
            }
            bind()
        }, ContextCompat.getMainExecutor(this))
    }

    private fun bind() {
        val p = provider ?: return
        val wanted = if (front) CameraSelector.DEFAULT_FRONT_CAMERA else CameraSelector.DEFAULT_BACK_CAMERA
        val other = if (front) CameraSelector.DEFAULT_BACK_CAMERA else CameraSelector.DEFAULT_FRONT_CAMERA
        val selector = when {
            hasCamera(p, wanted) -> wanted
            hasCamera(p, other) -> other.also { front = !front }
            else -> return finishWith(RESULT_ERROR, null)
        }
        findViewById<Button>(R.id.scan_switch).isEnabled = hasCamera(p, wanted) && hasCamera(p, other)
        val shown = Preview.Builder().build().also { it.surfaceProvider = preview.surfaceProvider }
        val reader = ImageAnalysis.Builder()
            .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
            .build()
            .also { it.setAnalyzer(analysis, ::read) }
        try {
            p.unbindAll()
            p.bindToLifecycle(this, selector, shown, reader)
        } catch (_: Exception) {
            finishWith(RESULT_ERROR, null)
        }
    }

    private fun hasCamera(p: ProcessCameraProvider, s: CameraSelector): Boolean = try {
        p.hasCamera(s)
    } catch (_: Exception) {
        false
    }

    private fun read(image: ImageProxy) {
        try {
            if (done.get()) return
            val plane = image.planes[0]
            val buf = plane.buffer
            val y = ByteArray(buf.remaining())
            buf.get(y)
            val text = QrDecoder.decode(y, image.width, image.height, plane.rowStride) ?: return
            runOnUiThread { finishWith(Activity.RESULT_OK, text) }
        } finally {
            image.close()
        }
    }

    private fun finishWith(code: Int, text: String?) {
        if (!done.compareAndSet(false, true)) return
        provider?.unbindAll()
        setResult(code, if (text != null) Intent().putExtra(EXTRA_TEXT, text) else null)
        finish()
    }
}
