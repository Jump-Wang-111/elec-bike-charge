package com.jumpwang.evcharge

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.net.Uri
import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import java.io.InputStream

/** 从相册图片中识别充电桩二维码，返回16位设备号 */
object QrDecode {

    /** 尝试多种方式解码（原图/缩放/旋转/二值化），返回二维码原始文本 */
    fun decodeRaw(uri: Uri, resolver: (Uri) -> InputStream?): String? {
        val bmp = decodeScaled(uri, resolver) ?: return null
        val candidates = mutableListOf<Bitmap>(bmp)
        // 旋转90/180/270的副本
        for (deg in listOf(90, 180, 270)) {
            val m = Matrix().apply { postRotate(deg.toFloat()) }
            candidates.add(Bitmap.createBitmap(bmp, 0, 0, bmp.width, bmp.height, m, true))
        }
        for (c in candidates) {
            readQr(c)?.let { return it }
        }
        return null
    }

    /** 解码并提取16位设备号 */
    fun decodeDeviceNo(uri: Uri, resolver: (Uri) -> InputStream?): String? =
        decodeRaw(uri, resolver)?.let { extractDeviceNo(it) }

    /** 从令牌二维码内容(EVTOKEN:{json})解析出 (openId, authorization) */
    fun extractToken(content: String): Pair<String, String>? = try {
        val json = content.trim().removePrefix("EVTOKEN:")
        val o = org.json.JSONObject(json)
        val oid = o.optString("openId")
        val auth = o.optString("authorization")
        if (oid.isNotEmpty() && auth.isNotEmpty()) oid to auth else null
    } catch (e: Exception) {
        null
    }

    private fun decodeScaled(
        uri: Uri,
        resolver: (Uri) -> InputStream?,
        maxDim: Int = 2000,
    ): Bitmap? = try {
        val ins = resolver(uri) ?: return null
        val opts = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeStream(ins, null, opts)
        ins.close()
        var sample = 1
        while (opts.outWidth / sample > maxDim || opts.outHeight / sample > maxDim) sample *= 2
        val ins2 = resolver(uri) ?: return null
        val o2 = BitmapFactory.Options().apply { inSampleSize = sample }
        val b = BitmapFactory.decodeStream(ins2, null, o2)
        ins2.close()
        b
    } catch (e: Exception) {
        null
    }

    private fun readQr(bmp: Bitmap): String? {
        return try {
            val pixels = IntArray(bmp.width * bmp.height)
            bmp.getPixels(pixels, 0, bmp.width, 0, 0, bmp.width, bmp.height)
            val src = RGBLuminanceSource(bmp.width, bmp.height, pixels)
            val reader = QRCodeReader()
            val hints = mapOf(DecodeHintType.TRY_HARDER to true)
            val tries = listOf(
                BinaryBitmap(HybridBinarizer(src)),
                BinaryBitmap(HybridBinarizer(src.invert())),
            )
            var result: String? = null
            for (t in tries) {
                try {
                    result = reader.decode(t, hints).text
                    break
                } catch (_: Exception) {
                }
            }
            result
        } catch (e: Exception) {
            null
        }
    }

    /** 从二维码内容提取设备号；支持完整URL或纯16位数字 */
    fun extractDeviceNo(content: String): String? {
        val t = content.trim()
        if (t.matches(Regex("^0?4\\d{14,15}$"))) return t
        if (!t.contains("wb.do")) return null
        val m = Regex("[?&]q=(\\d{12,20})").find(t) ?: return null
        return m.groupValues[1]
    }
}
