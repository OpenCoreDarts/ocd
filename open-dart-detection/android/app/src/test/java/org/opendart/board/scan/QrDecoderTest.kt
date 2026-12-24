package org.opendart.board.scan

import com.google.zxing.BarcodeFormat
import com.google.zxing.EncodeHintType
import com.google.zxing.qrcode.QRCodeWriter
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** The scanner reads the board's codes from a camera frame's luminance (Y) plane, offline. */
class QrDecoderTest {
    /** A camera frame: a QR drawn into a grey frame whose rows are padded (rowStride > width). */
    private fun frame(text: String, size: Int = 480, stride: Int = 512, frameH: Int = 640): ByteArray {
        val m = QRCodeWriter().encode(text, BarcodeFormat.QR_CODE, size, size, mapOf(EncodeHintType.MARGIN to 4))
        val y = ByteArray(stride * frameH) { 0x80.toByte() }
        val top = (frameH - size) / 2
        for (r in 0 until size) {
            for (c in 0 until size) {
                y[(top + r) * stride + c] = if (m.get(c, r)) 20 else 235.toByte()
            }
        }
        return y
    }

    @Test fun a_reply_code_with_escaped_letters_reads_back_exactly() {
        // the app writes a non-ASCII letter as a backslash-u escape: plain ASCII on the wire
        val esc = "\\" + "u00f6"
        val reply = """{"pubkey":"${"a".repeat(
            64,
        )}","created_at":1790000000,"exp":1790010800,"name":"S${esc}ren","sig":"${"b".repeat(128)}"}"""
        assertEquals(reply, QrDecoder.decode(frame(reply), width = 480, height = 640, rowStride = 512))
    }

    @Test fun a_utf8_code_reads_back_too() {
        val text = "Zoë Ångström"
        val m = QRCodeWriter().encode(
            text,
            BarcodeFormat.QR_CODE,
            480,
            480,
            mapOf(EncodeHintType.MARGIN to 4, EncodeHintType.CHARACTER_SET to "UTF-8"),
        )
        val y = ByteArray(512 * 640) { 0x80.toByte() }
        for (r in 0 until 480) {
            for (c in 0 until 480) y[(80 + r) * 512 + c] = if (m.get(c, r)) 20 else 235.toByte()
        }
        assertEquals(text, QrDecoder.decode(y, width = 480, height = 640, rowStride = 512))
    }

    @Test fun twelve_words_read_back() {
        val words = (List(11) { "abandon" } + "about").joinToString(" ")
        assertEquals(words, QrDecoder.decode(frame(words), width = 480, height = 640, rowStride = 512))
    }

    @Test fun a_frame_without_a_code_is_null() {
        assertNull(QrDecoder.decode(ByteArray(512 * 640) { 0x80.toByte() }, width = 480, height = 640, rowStride = 512))
    }

    @Test fun a_short_buffer_is_null_not_a_crash() {
        assertNull(QrDecoder.decode(ByteArray(10), width = 480, height = 640, rowStride = 512))
    }
}
