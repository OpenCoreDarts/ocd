package org.opendart.board.web

import java.io.File

/**
 * Photos taken through the page's file input land in the app's cache (`cacheDir/camera`). A photo
 * taken to scan a Player ID code can show the 12 words, so none may stay on the tablet.
 * One exception: the photo most recently handed to the page —
 * the page reads it after the hand-over, so deleting it at once would break the scan.
 */
fun purgeCameraCache(dir: File, keep: File? = null): Int {
    val files = dir.listFiles() ?: return 0
    var n = 0
    for (f in files) {
        if (!f.isFile || f == keep) continue
        if (f.delete()) n++
    }
    return n
}

/** The camera folder's bookkeeping: what may be deleted when. No Android types, so it is testable. */
class CameraFiles(val dir: File) {
    private var lastDelivered: File? = null

    /** A fresh file for the next capture; everything older except the photo being read goes. */
    fun newCapture(): File {
        purgeCameraCache(dir, lastDelivered)
        if (!dir.exists()) dir.mkdirs()
        return File(dir, "${System.currentTimeMillis()}.jpg").apply { createNewFile() }
    }

    /** The page got this capture; keep it until the next capture or until the app leaves. */
    fun delivered(file: File) {
        lastDelivered = file
    }

    /** The page has had time to read [file]: delete it, unless a newer capture replaced it. */
    fun expire(file: File) {
        if (lastDelivered == file) lastDelivered = null
        file.delete()
    }

    /** The capture was cancelled, or the page got a gallery image instead: the empty file goes now. */
    fun discard(file: File) {
        file.delete()
    }

    /** App start, or leaving the app with no capture pending. */
    fun purgeAll(): Int {
        lastDelivered = null
        return purgeCameraCache(dir)
    }
}
