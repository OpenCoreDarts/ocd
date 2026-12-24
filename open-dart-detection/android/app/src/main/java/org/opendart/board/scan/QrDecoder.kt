package org.opendart.board.scan

import com.google.zxing.BarcodeFormat
import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.PlanarYUVLuminanceSource
import com.google.zxing.ReaderException
import com.google.zxing.common.GlobalHistogramBinarizer
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader

/** Reads a QR code from a camera frame's luminance (Y) plane: ZXing core, offline, no Play services. */
object QrDecoder {
    private val HINTS = mapOf(
        DecodeHintType.POSSIBLE_FORMATS to listOf(BarcodeFormat.QR_CODE),
        DecodeHintType.TRY_HARDER to true,
        DecodeHintType.CHARACTER_SET to "UTF-8",
    )

    /** The code's text, or null (no code in the frame, or a frame too short to be one). */
    fun decode(y: ByteArray, width: Int, height: Int, rowStride: Int): String? {
        if (width <= 0 || height <= 0 || rowStride < width) return null
        if (y.size < rowStride * (height - 1) + width) return null
        val source = try {
            PlanarYUVLuminanceSource(y, rowStride, height, 0, 0, width, height, false)
        } catch (_: IllegalArgumentException) {
            return null
        }
        for (bitmap in listOf(BinaryBitmap(HybridBinarizer(source)), BinaryBitmap(GlobalHistogramBinarizer(source)))) {
            try {
                return QRCodeReader().decode(bitmap, HINTS).text
            } catch (_: ReaderException) {
            }
        }
        return null
    }
}
