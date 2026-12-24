package org.opendart.board.web

import android.app.Activity
import android.content.ContentUris
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Environment
import android.os.Looper
import android.provider.MediaStore
import android.util.Base64
import android.webkit.ValueCallback
import androidx.activity.result.ActivityResultLauncher
import androidx.activity.result.contract.ActivityResultContract
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.app.ActivityOptionsCompat
import androidx.test.core.app.ApplicationProvider
import java.io.ByteArrayOutputStream
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.mozilla.javascript.Context as RhinoContext
import org.opendart.board.BuildConfig
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowToast

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28])
class RecapShareShimTest {
    @Test fun the_shim_wraps_anchor_click_for_blob_downloads_only() {
        assertTrue(RecapShareShim.JS.contains("HTMLAnchorElement.prototype.click"))
        assertTrue(RecapShareShim.JS.contains("""startsWith("blob:")"""))
        assertFalse(RecapShareShim.JS.contains("createObjectURL ="))
        // No JavaScript bridge anywhere: Play Protect flags it in an app that permits cleartext.
        assertFalse(RecapShareShim.JS.contains("OcdBoard"))
    }

    @Test fun the_js_cap_matches_the_kotlin_cap() {
        assertTrue(RecapShareShim.JS.contains("var MAX = ${RecapShareShim.MAX_DATA_URL};"))
    }

    @Test fun no_main_source_registers_a_javascript_interface() {
        val root = java.io.File("src/main")
        assertTrue("run from the app module", root.isDirectory)
        val hits = root.walkTopDown()
            .filter { it.isFile && (it.extension == "kt" || it.extension == "java") }
            .filter { f -> f.readText().let { it.contains("addJavascriptInterface(") || it.contains("@JavascriptInterface") } }
            .map { it.path }
            .toList()
        assertEquals(emptyList<String>(), hits)
    }

    @Test fun the_shim_reclicks_a_detached_blob_anchor_as_a_named_data_url() {
        val cx = RhinoContext.enter()
        cx.optimizationLevel = -1
        try {
            val scope = cx.initStandardObjects()
            cx.evaluateString(scope, HARNESS + "\n" + RecapShareShim.JS, "shim", 1, null)
            cx.evaluateString(
                scope,
                """
                var a = new HTMLAnchorElement();
                a.download = "ocd-x01 game.png";
                a.href = "blob:http://192.0.2.10/recap";
                a.click();
                var b = new HTMLAnchorElement();
                b.download = "";
                b.href = "https://example.com/";
                b.click();
                """.trimIndent(),
                "click",
                1,
                null,
            )
            val n = cx.evaluateString(scope, "clicked.length", "n", 1, null) as Double
            assertEquals(2, n.toInt())
            val first = RhinoContext.toString(cx.evaluateString(scope, "clicked[0]", "u0", 1, null))
            val second = RhinoContext.toString(cx.evaluateString(scope, "clicked[1]", "u1", 1, null))
            // Order: the https link fires synchronously; the blob one after the (sync) harness reads.
            val urls = setOf(first, second)
            assertTrue(urls.contains("https://example.com/"))
            assertTrue(urls.contains("data:image/png;name=ocd-x01%20game.png;base64,UE5H"))
        } finally {
            RhinoContext.exit()
        }
    }

    @Test fun parse_data_url_reads_name_mime_and_bytes() {
        val payload = "hello-recap".toByteArray()
        val url = "data:image/png;name=ocd-x01%20game.png;base64," + Base64.encodeToString(payload, Base64.NO_WRAP)
        val p = RecapShareShim.parseDataUrl(url)!!
        assertEquals("ocd-x01 game.png", p.name)
        assertEquals("image/png", p.mime)
        assertArrayEquals(payload, p.bytes)
    }

    @Test fun parse_data_url_strips_paths_and_defaults_the_name() {
        val b64 = Base64.encodeToString(byteArrayOf(1, 2), Base64.NO_WRAP)
        assertEquals("evil.png", RecapShareShim.parseDataUrl("data:image/png;name=..%2F..%2Fevil.png;base64,$b64")!!.name)
        assertEquals("recap.jpg", RecapShareShim.parseDataUrl("data:image/jpeg;base64,$b64")!!.name)
        assertEquals(null, RecapShareShim.parseDataUrl("data:text/plain,hello"))
        assertEquals(null, RecapShareShim.parseDataUrl("blob:http://192.0.2.10/x"))
        assertEquals(null, RecapShareShim.parseDataUrl("https://example.com/x.png"))
    }

    // FileProvider caches its path roots per authority for the whole JVM; Robolectric gives every
    // test a new cache folder, so after the first test every capture path is "not configured".
    @org.junit.Before fun forgetFileProviderRoots() {
        val f = androidx.core.content.FileProvider::class.java.getDeclaredField("sCache")
        f.isAccessible = true
        (f.get(null) as MutableMap<*, *>).clear()
    }

    // ── identity review: the shim path itself (choose → deliver → purge) ──────────────
    private class Chooser(val activity: Activity) {
        var launched: Intent? = null
        var got: Array<Uri>? = null
        var answered = false
        val launcher = object : ActivityResultLauncher<Intent>() {
            override fun launch(input: Intent, options: ActivityOptionsCompat?) {
                launched = input
            }
            override fun unregister() = Unit
            override fun getContract(): ActivityResultContract<Intent, *> = ActivityResultContracts.StartActivityForResult()
        }
        fun open() {
            cameraChooser(
                activity,
                launcher,
                ValueCallback {
                    got = it
                    answered = true
                },
            )
        }
        fun captureUri(): Uri {
            @Suppress("DEPRECATION")
            val initial = launched!!.getParcelableArrayExtra(Intent.EXTRA_INITIAL_INTENTS)
            @Suppress("DEPRECATION")
            return (initial!![0] as Intent).getParcelableExtra(MediaStore.EXTRA_OUTPUT)!!
        }
        fun files(): List<java.io.File> = java.io.File(activity.cacheDir, "camera").listFiles()?.filter { it.isFile } ?: emptyList()
    }

    private fun chooser(): Chooser {
        val c = Chooser(Robolectric.buildActivity(Activity::class.java).setup().get())
        shadowOf(c.activity.application).grantPermissions(android.Manifest.permission.CAMERA)
        purgeCameraPhotos(c.activity)
        return c
    }

    @Test fun a_cancelled_capture_leaves_no_file() {
        val c = chooser()
        c.open()
        assertEquals(1, c.files().size)
        deliverCameraResult(Activity.RESULT_CANCELED, null)
        assertTrue(c.answered)
        assertEquals(0, c.files().size)
    }

    @Test fun a_gallery_pick_deletes_the_unused_capture_file() {
        val c = chooser()
        c.open()
        val gallery = Uri.parse("content://media/external/images/media/7")
        deliverCameraResult(Activity.RESULT_OK, Intent().setData(gallery))
        assertEquals(gallery, c.got!![0])
        assertEquals(0, c.files().size)
    }

    @Test fun a_camera_that_echoes_our_output_uri_keeps_the_photo() {
        val c = chooser()
        c.open()
        val ours = c.captureUri()
        deliverCameraResult(Activity.RESULT_OK, Intent().setData(ours))
        assertEquals(ours, c.got!![0])
        assertEquals(1, c.files().size)
    }

    @Test fun a_delivered_photo_is_gone_after_a_minute() {
        val c = chooser()
        c.open()
        deliverCameraResult(Activity.RESULT_OK, null)
        assertEquals(1, c.files().size)
        org.robolectric.Shadows.shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofSeconds(61))
        assertEquals(0, c.files().size)
    }

    @Test fun leaving_the_app_keeps_a_capture_that_is_still_pending() {
        val c = chooser()
        c.open()
        purgeCameraPhotos(c.activity) // the system camera put us in the background
        assertEquals(1, c.files().size)
        deliverCameraResult(Activity.RESULT_CANCELED, null)
    }

    @Test fun capture_is_offered_only_when_the_camera_permission_is_held() {
        assertTrue(offerCaptureIntent(true))
        assertFalse(offerCaptureIntent(false))
    }

    @Test fun camera_chooser_without_the_permission_opens_only_the_picker() {
        val activity = Robolectric.buildActivity(Activity::class.java).setup().get()
        var launched: Intent? = null
        val launcher = object : ActivityResultLauncher<Intent>() {
            override fun launch(input: Intent, options: ActivityOptionsCompat?) {
                launched = input
            }
            override fun unregister() = Unit
            override fun getContract(): ActivityResultContract<Intent, *> = ActivityResultContracts.StartActivityForResult()
        }
        cameraChooser(activity, launcher, ValueCallback { })
        assertEquals(Intent.ACTION_GET_CONTENT, launched!!.action)
        assertEquals("image/*", launched!!.type)
        @Suppress("DEPRECATION")
        assertEquals(null, launched!!.getParcelableArrayExtra(Intent.EXTRA_INITIAL_INTENTS))
    }

    @Test fun camera_chooser_hands_a_file_provider_uri_to_the_capture_intent() {
        val activity = Robolectric.buildActivity(Activity::class.java).setup().get()
        shadowOf(activity.application).grantPermissions(android.Manifest.permission.CAMERA)
        var launched: Intent? = null
        val launcher = object : ActivityResultLauncher<Intent>() {
            override fun launch(input: Intent, options: ActivityOptionsCompat?) {
                launched = input
            }
            override fun unregister() = Unit
            override fun getContract(): ActivityResultContract<Intent, *> = ActivityResultContracts.StartActivityForResult()
        }
        cameraChooser(activity, launcher, ValueCallback { })
        val chooser = launched
        assertNotNull(chooser)
        @Suppress("DEPRECATION")
        val initial = chooser!!.getParcelableArrayExtra(Intent.EXTRA_INITIAL_INTENTS)
        val capture = initial!![0] as Intent
        assertEquals(MediaStore.ACTION_IMAGE_CAPTURE, capture.action)
        @Suppress("DEPRECATION")
        val uri = capture.getParcelableExtra<Uri>(MediaStore.EXTRA_OUTPUT)
        // org.opendart.board(.dev).files: the dev build installs beside the release one
        assertEquals(BuildConfig.APPLICATION_ID + ".files", uri!!.authority)
        @Suppress("DEPRECATION")
        val pick = chooser.getParcelableExtra<Intent>(Intent.EXTRA_INTENT)
        assertEquals(Intent.ACTION_GET_CONTENT, pick!!.action)
        assertEquals("image/*", pick.type)
    }

    @Test
    @Config(sdk = [29])
    fun save_data_url_writes_the_decoded_bytes_under_downloads() {
        val ctx = ApplicationProvider.getApplicationContext<Context>()
        val payload = "hello-recap".toByteArray()
        val item = ContentUris.withAppendedId(MediaStore.Downloads.EXTERNAL_CONTENT_URI, 1)
        val sink = ByteArrayOutputStream()
        val shadow = shadowOf(ctx.contentResolver)
        // The shadow stores the id and then increments it on insert, so 0 yields .../downloads/1.
        shadow.setNextDatabaseIdForInserts(0)
        shadow.registerOutputStream(item, sink)
        val url = "data:image/png;name=recap.png;base64," + Base64.encodeToString(payload, Base64.NO_WRAP)
        assertTrue(RecapShareShim.saveDataUrl(ctx, url, java.util.GregorianCalendar(2026, 10, 9, 23, 45, 12).time))
        shadowOf(Looper.getMainLooper()).idle()
        val values = shadow.insertStatements.last().contentValues
        assertEquals("recap-20261109-234512.png", values.getAsString(MediaStore.MediaColumns.DISPLAY_NAME))
        assertEquals(Environment.DIRECTORY_DOWNLOADS, values.getAsString(MediaStore.MediaColumns.RELATIVE_PATH))
        assertEquals("image/png", values.getAsString(MediaStore.MediaColumns.MIME_TYPE))
        assertArrayEquals(payload, sink.toByteArray())
        assertEquals("Saved recap-20261109-234512.png", ShadowToast.getTextOfLatestToast())
    }

    @Test fun a_saved_recap_carries_its_save_time_once() {
        val at = java.util.GregorianCalendar(2026, 10, 9, 23, 45, 12).time
        assertEquals("ocd-x01-20261109-234512.png", RecapShareShim.stampedName("ocd-x01.png", at))
        assertEquals("ocd-around the clock-20261109-234512.jpg", RecapShareShim.stampedName("ocd-around the clock.jpg", at))
        assertEquals("recap-20261109-234512", RecapShareShim.stampedName("recap", at))
        // A name that already carries a date is the trainer's own stamp: leave it.
        assertEquals("ocd-x01-20261109-2345.png", RecapShareShim.stampedName("ocd-x01-20261109-2345.png", at))
    }
}

private const val HARNESS = """
if (typeof String.prototype.startsWith !== "function") {
  String.prototype.startsWith = function (needle) { return String(this).indexOf(needle) === 0; };
}
var clicked = [];
function HTMLAnchorElement() {}
HTMLAnchorElement.prototype.click = function () { clicked.push(String(this.href)); };
var document = { createElement: function (tag) { return new HTMLAnchorElement(); } };
function fetch(url) {
  return {
    then: function (onRes) {
      var response = {
        blob: function () {
          return { then: function (onBlob) { onBlob({ kind: "blob" }); return { then: function () {} }; } };
        }
      };
      onRes(response);
      return { then: function (onBlob) { onBlob({ kind: "blob" }); return { then: function () {} }; } };
    }
  };
}
function FileReader() {}
FileReader.prototype.readAsDataURL = function (blob) {
  this.result = "data:image/png;base64,UE5H";
  if (this.onloadend) this.onloadend();
};
"""
