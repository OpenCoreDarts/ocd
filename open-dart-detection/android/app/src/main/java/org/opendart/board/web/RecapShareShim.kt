package org.opendart.board.web

import android.Manifest
import android.app.Activity
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.provider.MediaStore
import android.util.Base64
import android.webkit.ValueCallback
import android.widget.Toast
import androidx.activity.result.ActivityResultLauncher
import androidx.core.content.FileProvider
import java.io.File

/**
 * The trainer's recap download is a detached `<a download href="blob:">` that is clicked and
 * revoked two seconds later. Wrapping `HTMLAnchorElement.prototype.click` is the only hook that
 * sees it. `URL.createObjectURL` stays untouched.
 *
 * There is NO JavaScript bridge (Play Protect flags `addJavascriptInterface` in an app
 * that permits cleartext). The shim reads the blob into a `data:` URL that
 * carries the file name as a media-type parameter and clicks the anchor again with it; the
 * WebView hands that URL to the trainer view's [android.webkit.DownloadListener], which calls
 * [saveDataUrl]. Chromium refuses URLs over 2 MiB, so an image whose data URL would exceed
 * [MAX_DATA_URL] is re-encoded as JPEG (scaled down if it still does not fit).
 */
object RecapShareShim {
    /** Chromium's URL length cap (url::kMaxURLChars) is 2 MiB; keep a margin under it. */
    const val MAX_DATA_URL: Int = 2 * 1024 * 1024 - 4096

    const val JS: String = """
        (function () {
          var MAX = 2093056;
          var original = HTMLAnchorElement.prototype.click;
          function readDataUrl(blob, done) {
            var reader = new FileReader();
            reader.onloadend = function () { done(String(reader.result || "")); };
            reader.readAsDataURL(blob);
          }
          function named(dataUrl, name) {
            var comma = dataUrl.indexOf(",");
            if (dataUrl.indexOf("data:") !== 0 || comma < 0) return "";
            var head = dataUrl.substring(5, comma).split(";");
            var mime = head[0] || "application/octet-stream";
            return "data:" + mime + ";name=" + encodeURIComponent(name) + ";base64," + dataUrl.substring(comma + 1);
          }
          function shrink(blob, name, done) {
            if (typeof createImageBitmap !== "function") { done(""); return; }
            createImageBitmap(blob).then(function (bmp) {
              var scale = 1;
              var jpgName = name.replace(/\.[^.]*$/, "") + ".jpg";
              for (var i = 0; i < 6; i++) {
                var c = document.createElement("canvas");
                c.width = Math.max(1, Math.round(bmp.width * scale));
                c.height = Math.max(1, Math.round(bmp.height * scale));
                var g = c.getContext("2d");
                g.fillStyle = "#000";
                g.fillRect(0, 0, c.width, c.height);
                g.drawImage(bmp, 0, 0, c.width, c.height);
                var url = named(c.toDataURL("image/jpeg", 0.88), jpgName);
                if (url && url.length <= MAX) { done(url); return; }
                scale = scale * 0.75;
              }
              done("");
            }, function () { done(""); });
          }
          HTMLAnchorElement.prototype.click = function () {
            var link = this;
            var href = String(link.href || "");
            if (link.download && href.startsWith("blob:")) {
              var name = String(link.download);
              fetch(href).then(function (response) {
                return response.blob();
              }).then(function (blob) {
                readDataUrl(blob, function (raw) {
                  var url = named(raw, name);
                  var fire = function (u) {
                    if (!u) return;
                    var a = document.createElement("a");
                    a.download = name;
                    a.href = u;
                    original.apply(a, []);
                  };
                  if (url && url.length <= MAX) fire(url);
                  else shrink(blob, name, fire);
                });
              });
              return;
            }
            return original.apply(link, arguments);
          };
        })();
    """

    /** A parsed `data:` URL: file name (from `;name=`), media type, decoded bytes. */
    data class Payload(val name: String, val mime: String, val bytes: ByteArray)

    /** Parse `data:<mime>[;name=<urlencoded>][;…];base64,<payload>`. Null for anything else. */
    fun parseDataUrl(url: String): Payload? {
        if (!url.startsWith("data:")) return null
        val comma = url.indexOf(',')
        if (comma < 0) return null
        val params = url.substring(5, comma).split(';')
        if (params.none { it.equals("base64", ignoreCase = true) }) return null
        val mime = params.first().ifBlank { "application/octet-stream" }
        val rawName = params.firstOrNull { it.startsWith("name=", ignoreCase = true) }?.substring(5)
        val decodedName = rawName?.let {
            try {
                java.net.URLDecoder.decode(it, "UTF-8")
            } catch (_: Exception) {
                null
            }
        }
        val bytes = try {
            Base64.decode(url.substring(comma + 1), Base64.DEFAULT)
        } catch (_: IllegalArgumentException) {
            return null
        }
        return Payload(cleanName(decodedName, mime), mime, bytes)
    }

    /** The trainer view's DownloadListener entry point. Ignores anything that is not a data URL. */
    fun saveDataUrl(context: Context, url: String, now: java.util.Date = java.util.Date()): Boolean {
        val p = parseDataUrl(url) ?: return false
        save(context, stampedName(p.name, now), p.mime, p.bytes)
        return true
    }

    /**
     * The trainer names every recap of a mode the same (`ocd-x01.png`), so two saves could not be
     * told apart and, below Android 10, the second replaced the first. The save time (tablet
     * clock, local) goes before the extension: `ocd-x01-20261109-234512.png`. A name that already
     * carries a date (eight digits in a row) is left alone, so a trainer that starts stamping its
     * own names is not stamped twice.
     */
    fun stampedName(name: String, at: java.util.Date): String {
        if (Regex("\\d{8}").containsMatchIn(name)) return name
        val stamp = java.text.SimpleDateFormat("yyyyMMdd-HHmmss", java.util.Locale.US).format(at)
        val dot = name.lastIndexOf('.')
        return if (dot > 0) name.substring(0, dot) + "-" + stamp + name.substring(dot) else "$name-$stamp"
    }

    fun save(context: Context, name: String, mime: String, bytes: ByteArray) {
        val ctx = context.applicationContext
        if (Build.VERSION.SDK_INT >= 29) {
            val values = ContentValues().apply {
                put(MediaStore.MediaColumns.DISPLAY_NAME, name)
                put(MediaStore.MediaColumns.MIME_TYPE, mime)
                put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS)
                put(MediaStore.MediaColumns.IS_PENDING, 1)
            }
            val uri = ctx.contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values) ?: return
            ctx.contentResolver.openOutputStream(uri)?.use { it.write(bytes) } ?: return
            values.clear()
            values.put(MediaStore.MediaColumns.IS_PENDING, 0)
            ctx.contentResolver.update(uri, values, null, null)
        } else {
            val dir = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS)
            if (!dir.exists()) dir.mkdirs()
            File(dir, name).writeBytes(bytes)
        }
        val show = Runnable {
            Toast.makeText(ctx, "Saved $name", Toast.LENGTH_LONG).show()
        }
        if (Looper.myLooper() == Looper.getMainLooper()) {
            show.run()
        } else {
            Handler(Looper.getMainLooper()).post(show)
        }
    }

    private fun cleanName(name: String?, mime: String): String {
        val base = name?.substringAfterLast('/')?.substringAfterLast('\\')?.trim().orEmpty()
        if (base.isNotEmpty() && base != "." && base != "..") return base
        return when (mime.lowercase()) {
            "image/jpeg" -> "recap.jpg"
            "image/webp" -> "recap.webp"
            else -> "recap.png"
        }
    }
}

private const val DELIVERED_PHOTO_TTL_MS = 60_000L

private var pendingCamera: ValueCallback<Array<Uri>>? = null
private var pendingCapture: Uri? = null
private var pendingCaptureFile: File? = null
private var cameraFiles: CameraFiles? = null

private fun cameraFilesFor(context: Context): CameraFiles {
    val dir = File(context.cacheDir, "camera")
    val cur = cameraFiles
    if (cur != null && cur.dir == dir) return cur
    return CameraFiles(dir).also { cameraFiles = it }
}

/** App start, and leaving the app while no capture is pending: no photo stays on the tablet. */
fun purgeCameraPhotos(context: Context) {
    if (pendingCamera != null) return
    cameraFilesFor(context).purgeAll()
}

/** Capture is offered only when this app already holds CAMERA. Asking is left to the scanner. */
fun offerCaptureIntent(cameraGranted: Boolean): Boolean = cameraGranted

/** Capture into the cache via FileProvider, or pick an existing image. [cb] gets one URI, or null. */
fun cameraChooser(activity: Context, launcher: ActivityResultLauncher<Intent>, cb: ValueCallback<Array<Uri>>) {
    pendingCamera?.onReceiveValue(null)
    pendingCaptureFile?.let { cameraFilesFor(activity).discard(it) }
    val pick = Intent(Intent.ACTION_GET_CONTENT).apply { type = "image/*" }
    val granted = activity.checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED
    pendingCamera = cb
    if (!offerCaptureIntent(granted)) {
        // The manifest declares CAMERA, and Android refuses ACTION_IMAGE_CAPTURE without the grant.
        pendingCapture = null
        pendingCaptureFile = null
        launcher.launch(pick)
        return
    }
    val file = cameraFilesFor(activity).newCapture()
    val uri = FileProvider.getUriForFile(activity, activity.packageName + ".files", file)
    val capture = Intent(MediaStore.ACTION_IMAGE_CAPTURE).apply {
        putExtra(MediaStore.EXTRA_OUTPUT, uri)
        addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
        clipData = android.content.ClipData.newRawUri("photo", uri)
    }
    val chooser = Intent.createChooser(pick, "Photo").apply {
        putExtra(Intent.EXTRA_INITIAL_INTENTS, arrayOf(capture))
    }
    pendingCapture = uri
    pendingCaptureFile = file
    launcher.launch(chooser)
}

fun deliverCameraResult(resultCode: Int, data: Intent?) {
    val cb = pendingCamera ?: return
    val capture = pendingCapture
    val captureFile = pendingCaptureFile
    pendingCamera = null
    pendingCapture = null
    pendingCaptureFile = null
    val files = cameraFiles
    if (resultCode != Activity.RESULT_OK) {
        captureFile?.let { files?.discard(it) }
        cb.onReceiveValue(null)
        return
    }
    // Some camera apps echo our own output URI in data.data: that is the capture, not a gallery pick.
    val gallery = data?.data?.takeIf { it != capture }
    if (gallery != null) {
        captureFile?.let { files?.discard(it) } // the page gets the gallery image, not ours
        cb.onReceiveValue(arrayOf(gallery))
        return
    }
    captureFile?.let { f ->
        files?.delivered(f)
        // The page reads the photo within a second or so. A wall tablet with the screen kept on may
        // not see onStop for days, and the photo can show the 12 words: delete it after a minute.
        Handler(Looper.getMainLooper()).postDelayed({ files?.expire(f) }, DELIVERED_PHOTO_TTL_MS)
    }
    if (capture != null) cb.onReceiveValue(arrayOf(capture)) else cb.onReceiveValue(null)
}
